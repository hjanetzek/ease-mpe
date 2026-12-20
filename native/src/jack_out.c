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

#ifdef EASEMPE_HAVE_JACK

#include <jack/jack.h>
#include <jack/metadata.h>
#include <jack/midiport.h>
#include <jack/uuid.h>

#include "ring.h"

#define RING_SIZE 4096
#define PRETTY_NAME_KEY "http://jackaudio.org/metadata/pretty-name"

struct jack_out {
    jack_client_t *client;
    jack_port_t *port;
    spsc_ring ring;
    jack_out_stats *stats;
    _Atomic int active;
};

/* The process callback runs on JACK's thread: wait-free (no locks, no allocation, no syscalls,
 * no logging): the SPSC ring's atomics, JACK's buffer calls and relaxed counters only. */
static int process(jack_nframes_t nframes, void *arg)
{
    jack_out *j = arg;
    void *buf = jack_port_get_buffer(j->port, nframes);
    jack_midi_clear_buffer(buf);
    jack_nframes_t start = jack_last_frame_time(j->client);
    uint32_t prev = 0;
    const easempe_midi_message *m;
    while ((m = spsc_peek(&j->ring)) != NULL) {
        jack_nframes_t frame = jack_time_to_frames(j->client, (jack_time_t)m->time_us);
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

int jack_out_open(jack_out **out, const char *suffix, jack_out_stats *stats)
{
    char base[64], name[80];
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
    int err = -EBUSY;
    for (int n = 1; n <= 16 && j->client == NULL; n++) {
        if (n == 1)
            snprintf(name, sizeof name, "%s", base);
        else
            snprintf(name, sizeof name, "%s-%d", base, n);
        jack_status_t status = 0;
        j->client = jack_client_open(name, JackNoStartServer | JackUseExactName, &status);
        if (j->client == NULL && (status & JackServerFailed)) {
            err = -ENODEV;
            break;
        }
        if (j->client == NULL && !(status & JackNameNotUnique)) {
            err = -EIO;
            break;
        }
    }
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
