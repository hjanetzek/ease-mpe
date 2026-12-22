/* The JACK MIDI output (jack_out.h).
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "jack_out.h"

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

int jack_place(uint32_t frame, uint32_t cycle_start, uint32_t nframes, uint32_t min_offset,
               uint32_t *offset, int *late, int *clock)
{
    /* Frame times wrap: the signed distance from the cycle's start */
    int64_t d = (int32_t)(frame - cycle_start);
    int64_t off;
    *late = *clock = 0;
    if (d >= 0) {
        /* During this cycle's period (or later): wait for the next cycle, unless it is so far
         * ahead that the timestamp can't be on the JACK clock */
        if (d < 2 * (int64_t)nframes)
            return 0;
        off = (int64_t)nframes - 1;
        *clock = 1;
    } else if (d < -(int64_t)nframes) {
        off = 0;
        *late = 1;
    } else {
        off = d + nframes;
    }
    if (off < (int64_t)min_offset)
        off = min_offset;
    if (off > (int64_t)nframes - 1)
        off = (int64_t)nframes - 1;
    *offset = (uint32_t)off;
    return 1;
}

int jack_clock_add(jack_clock_filter *f, uint64_t mono_us, int64_t offset_us, uint32_t window_ns)
{
    if (window_ns == 0)
        window_ns = 1;  /* 0 means "none" */
    if (f->best_ns == 0) {
        f->start_us = mono_us;
        f->best_ns = UINT32_MAX;
    }
    if (window_ns < f->best_ns) {
        f->best_us = offset_us;
        f->best_ns = window_ns;
    }
    int first = f->window_ns == 0;
    if (!first && mono_us - f->start_us < JACK_CLOCK_WINDOW_US)
        return 0;
    int changed = first || f->offset_us != f->best_us || f->window_ns != f->best_ns;
    f->offset_us = f->best_us;
    f->window_ns = f->best_ns;
    if (!first)
        f->best_ns = 0;  /* the next window starts with the next sample */
    return changed;
}

int jack_open_unique(const jack_open_ops *ops, const char *base, void **client, char *name, uint32_t *status)
{
    int probed = 0;
    *client = NULL;
    *status = 0;
    for (int n = 1; n <= JACK_NAME_TRIES; n++) {
        if (n == 1)
            snprintf(name, 80, "%s", base);
        else
            snprintf(name, 80, "%s-%d", base, n);
        uint32_t st = 0;
        void *c = ops->open(ops->ctx, name, 1, &st);
        if (c != NULL) {
            *client = c;
            *status = 0;
            return 0;
        }
        *status = st;
        if (st & JACK_ST_SERVER_FAILED)
            return -ENODEV;
        if (st & JACK_ST_NAME_NOT_UNIQUE)
            continue;
        if (!probed) {
            /* jack2: a taken name and a broken server look the same; the server renames a
             * probe without the exact name ("<name>-01") if it works */
            uint32_t pst = 0;
            void *probe = ops->open(ops->ctx, name, 0, &pst);
            if (probe == NULL) {
                *status = st | pst;
                return pst & JACK_ST_SERVER_FAILED ? -ENODEV : -EIO;
            }
            ops->close(ops->ctx, probe);
            probed = 1;
        }
    }
    *status |= JACK_ST_NAME_NOT_UNIQUE;
    return -EBUSY;
}

size_t jack_error_text(int32_t error, uint32_t status, char *buf, size_t size)
{
    static const char *const bits[] = {
        "failure", "invalid option", "name not unique", "server started", "server failed", "server error",
        "no such client", "load failure", "init failure", "shm failure", "version error", "backend error",
        "client zombie",
    };
    const char *what;
    char other[64];
    switch (error) {
    case 0:
        what = "";
        break;
    case -ENODEV:
        what = "server not running";
        break;
    case -EBUSY:
        what = "every client name taken (the base and -2 ... -9)";
        break;
    case -EIO:
        what = status ? "the server refused the client" : "the port or the activation failed";
        break;
    case -ESHUTDOWN:
        what = "the server shut down";
        break;
    case -ENOTSUP:
        what = "libeasempe built without JACK";
        break;
    default:
        snprintf(other, sizeof other, "%s", strerror(-error));
        what = other;
        break;
    }
    size_t n = (size_t)snprintf(buf, size, "%s", what);
    if (error != 0 && status != 0) {
        const char *sep = " (status: ";
        for (size_t i = 0; i < sizeof bits / sizeof bits[0]; i++) {
            if (!(status & (1u << i)))
                continue;
            n += (size_t)snprintf(buf + (n < size ? n : size), n < size ? size - n : 0, "%s%s", sep, bits[i]);
            sep = ", ";
        }
        n += (size_t)snprintf(buf + (n < size ? n : size), n < size ? size - n : 0, ")");
    }
    return n;
}

#ifdef EASEMPE_HAVE_JACK

#include <jack/jack.h>
#include <jack/metadata.h>
#include <jack/midiport.h>
#include <jack/uuid.h>

#include "ring.h"

#define RING_SIZE 4096
#define PRETTY_NAME_KEY "http://jackaudio.org/metadata/pretty-name"

_Static_assert(JACK_ST_FAILURE == (unsigned)JackFailure && JACK_ST_NAME_NOT_UNIQUE == (unsigned)JackNameNotUnique &&
               JACK_ST_SERVER_FAILED == (unsigned)JackServerFailed &&
               JACK_ST_SERVER_ERROR == (unsigned)JackServerError &&
               JACK_ST_INIT_FAILURE == (unsigned)JackInitFailure &&
               JACK_ST_CLIENT_ZOMBIE == (unsigned)JackClientZombie, "jack_status_t's bits");

struct jack_out {
    jack_client_t *client;
    jack_port_t *port;
    spsc_ring ring;
    jack_out_stats *stats;
    _Atomic int active;
    jack_clock_filter clock;    /* the process callback's own */
};

static uint64_t ts_ns(const struct timespec *ts)
{
    return (uint64_t)ts->tv_sec * 1000000000u + (uint64_t)ts->tv_nsec;
}

/* One sample of jack_get_time() - CLOCK_MONOTONIC: clock_gettime is the vDSO's (no syscall, no
 * lock), jack_get_time() reads a clock the same way (jack2: CLOCK_MONOTONIC_RAW) */
static void clock_sample(jack_out *j)
{
    struct timespec a, b;
    clock_gettime(CLOCK_MONOTONIC, &a);
    jack_time_t jt = jack_get_time();
    clock_gettime(CLOCK_MONOTONIC, &b);
    uint64_t na = ts_ns(&a), nb = ts_ns(&b);
    uint64_t width = nb - na;
    uint64_t mid_us = (na + width / 2) / 1000u;
    if (jack_clock_add(&j->clock, na / 1000u, (int64_t)(jt - mid_us), width > UINT32_MAX ? UINT32_MAX : (uint32_t)width)) {
        atomic_store_explicit(&j->stats->clock_offset_us, j->clock.offset_us, memory_order_relaxed);
        atomic_store_explicit(&j->stats->clock_window_ns, j->clock.window_ns, memory_order_relaxed);
    }
}

/* The process callback runs on JACK's thread: wait-free (no locks, no allocation, no syscalls,
 * no logging): the SPSC ring's atomics, JACK's buffer calls, the vDSO's clocks and relaxed
 * counters only. A message's CLOCK_MONOTONIC time goes to JACK's clock with the measured offset
 * (jack2's clock is CLOCK_MONOTONIC_RAW: minutes apart after days of uptime), then to a frame. */
static int process(jack_nframes_t nframes, void *arg)
{
    jack_out *j = arg;
    void *buf = jack_port_get_buffer(j->port, nframes);
    jack_midi_clear_buffer(buf);
    clock_sample(j);
    jack_nframes_t start = jack_last_frame_time(j->client);
    int64_t offset = j->clock.offset_us;
    uint32_t prev = 0;
    const easempe_midi_message *m;
    while ((m = spsc_peek(&j->ring)) != NULL) {
        jack_nframes_t frame = jack_time_to_frames(j->client, (jack_time_t)((int64_t)m->time_us + offset));
        uint32_t off;
        int late, clock;
        if (!jack_place(frame, start, nframes, prev, &off, &late, &clock))
            break;
        if (jack_midi_event_write(buf, off, m->data, m->len) != 0) {
            if (jack_midi_get_event_count(buf) > 0)
                break;  /* the buffer is full: the rest in the next cycle */
            atomic_fetch_add_explicit(&j->stats->dropped, 1, memory_order_relaxed);
        } else {
            if (late)
                atomic_fetch_add_explicit(&j->stats->late, 1, memory_order_relaxed);
            if (clock)
                atomic_fetch_add_explicit(&j->stats->clock, 1, memory_order_relaxed);
            prev = off;
        }
        spsc_drop(&j->ring);
    }
    return 0;
}

static void on_shutdown(void *arg)
{
    jack_out *j = arg;
    atomic_store(&j->active, 0);
}

static void *open_client(void *ctx, const char *name, int exact, uint32_t *status)
{
    (void)ctx;
    jack_status_t st = 0;
    jack_client_t *c = jack_client_open(name, JackNoStartServer | (exact ? JackUseExactName : 0), &st);
    *status = (uint32_t)st;
    return c;
}

static void close_client(void *ctx, void *client)
{
    (void)ctx;
    jack_client_close(client);
}

int jack_out_open(jack_out **out, const char *suffix, jack_out_stats *stats, uint32_t *status)
{
    char base[64], name[80];
    *status = 0;
    if (suffix != NULL && suffix[0] != 0)
        snprintf(base, sizeof base, "%s-%s", EASEMPE_JACK_CLIENT, suffix);
    else
        snprintf(base, sizeof base, "%s", EASEMPE_JACK_CLIENT);
    jack_out *j = calloc(1, sizeof *j);
    if (j == NULL)
        return -ENOMEM;
    if (spsc_init(&j->ring, RING_SIZE, sizeof(easempe_midi_message)) != 0) {
        free(j);
        return -ENOMEM;
    }
    j->stats = stats;
    atomic_store(&stats->clock_window_ns, 0);  /* this client's clock: not measured yet */
    atomic_store(&stats->clock_offset_us, 0);
    const jack_open_ops ops = {open_client, close_client, NULL};
    void *client;
    int err = jack_open_unique(&ops, base, &client, name, status);
    j->client = client;
    if (j->client == NULL)
        goto fail;
    err = -EIO;
    j->port = jack_port_register(j->client, EASEMPE_JACK_PORT, JACK_DEFAULT_MIDI_TYPE, JackPortIsOutput, 0);
    if (j->port == NULL)
        goto fail;
    jack_uuid_t uuid = jack_port_uuid(j->port);
    if (!jack_uuid_empty(uuid))
        jack_set_property(j->client, uuid, PRETTY_NAME_KEY, EASEMPE_JACK_PRETTY_NAME, NULL);  /* failures don't matter */
    jack_set_process_callback(j->client, process, j);
    jack_on_shutdown(j->client, on_shutdown, j);
    if (jack_activate(j->client) != 0)
        goto fail;
    atomic_store(&j->active, 1);
    *out = j;
    return 0;
fail:
    if (j->client != NULL)
        jack_client_close(j->client);
    spsc_free(&j->ring);
    free(j);
    return err;
}

void jack_out_close(jack_out *j)
{
    if (j == NULL)
        return;
    if (atomic_load(&j->active))
        jack_deactivate(j->client);
    jack_client_close(j->client);
    spsc_free(&j->ring);
    free(j);
}

int jack_out_push(jack_out *j, const easempe_midi_message *msg)
{
    if (!atomic_load_explicit(&j->active, memory_order_relaxed))
        return 1;  /* the server went away: nothing to queue for */
    return spsc_push(&j->ring, msg);
}

void jack_out_drain(jack_out *j, int timeout_ms)
{
    struct timespec ts = {0, 2000000};
    for (int waited = 0; waited < timeout_ms && atomic_load(&j->active) && spsc_count(&j->ring) > 0; waited += 2)
        nanosleep(&ts, NULL);
}

int jack_out_active(jack_out *j)
{
    return j != NULL && atomic_load(&j->active);
}

void jack_out_realtime(jack_out *j, int *server_rt, int *policy, int *priority)
{
    *server_rt = jack_is_realtime(j->client);
    *policy = -1;
    *priority = 0;
    struct sched_param sp;
    int pol;
    if (pthread_getschedparam(jack_client_thread_id(j->client), &pol, &sp) == 0) {
        *policy = pol;
        *priority = sp.sched_priority;
    }
}

const char *jack_out_name(jack_out *j)
{
    return jack_get_client_name(j->client);
}

int jack_out_connect(jack_out *j, const char *destination)
{
    int r = jack_connect(j->client, jack_port_name(j->port), destination);
    return r == 0 || r == EEXIST ? 0 : -EIO;
}

#endif
