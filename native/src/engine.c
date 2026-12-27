/* The engine: the public API (easempe.h), the command queue, the engine thread (evdev and the
 * commands), the outputs (sink, monitor ring, JACK ring) and the drawing state (a seqlock).
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define _GNU_SOURCE
#include <errno.h>
#include <linux/input.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/eventfd.h>
#include <time.h>
#include <unistd.h>

#include "easempe.h"
#include "evdev.h"
#include "jack_out.h"
#include "model.h"
#include "remote_grid.h"
#include "ring.h"

#ifndef EASEMPE_VERSION_STRING
#define EASEMPE_VERSION_STRING "0.0.0"
#endif

#define QUEUE_SIZE 1024
#define MONITOR_SIZE 1024
#define RETRY_US 1000000u
#define DEFAULT_RT_PRIORITY 60
#define MAX_IGNORED 64
#define JACK_RETRY_MS 5000

enum {
    CMD_TOUCH, CMD_EVENT, CMD_DEVINFO, CMD_TABLE, CMD_TRANSFORM, CMD_ENABLE, CMD_CONFIG, CMD_RELEASE,
    CMD_RESET, CMD_DEVICE_INPUT, CMD_GRID, CMD_GRID_RELEASE, CMD_GRID_POST,
};

typedef struct command {
    int type;
    uint64_t time_us;
    union {
        struct { int kind; int32_t id; double x, y; int32_t pressure, size, minor; } touch;
        easempe_input_event event;
        easempe_device_info *devinfo;
        model_table *table;
        easempe_transform transform;
        int enabled;
        struct { easempe_surface *surface; easempe_remote_grid cfg; } grid;
        easempe_surface_event post;
    } u;
} command;

struct easempe {
    easempe_config cfg;
    char device[256];
    char suffix[64];

    /* The command queue: posters and the processor take qlock briefly */
    pthread_mutex_t qlock;
    pthread_cond_t qcond;
    command *queue;
    uint32_t qhead, qtail;      /* free running, masked by QUEUE_SIZE */
    uint64_t posted, done;
    int wakefd;

    /* One processor at a time: the engine thread, or easempe_sync's caller without it */
    pthread_mutex_t proc_lock;
    pthread_t thread;
    _Atomic int running;
    _Atomic int stopping;
    int realtime;
    int rt_error;

    /* Engine-thread state (under proc_lock) */
    model m;
    model_table *table;
    easempe_transform tf;
    easempe_device_info dev;
    int have_dev;
    mt_parser parser;
    int fd;
    uint64_t retry_at;
    int enabled;
    int device_input;           /* the device's touches play (easempe_set_device_input) */
    int32_t ignored[MAX_IGNORED];
    int nignored;
    uint64_t now_us;
    remote_grid grid;           /* the remote grid's key events (easempe_set_remote_grid) */

    /* Outputs */
    spsc_ring monitor;
    spsc_ring samples;          /* the debug view's touch samples (easempe_read_samples) */
    _Atomic int sampling;
    _Atomic uint64_t samples_dropped;
    jack_out *jack;             /* written under jack_lock and proc_lock (emit reads it under
                                   proc_lock, the stats and connect under jack_lock) */
    jack_out_stats jstats;
    _Atomic int32_t jack_error; /* the last open's error (0: none), easempe_stats.jack_error */
    _Atomic uint32_t jack_status;

    /* The JACK watcher (config.jack): reopens the client while it is missing */
    pthread_mutex_t jack_lock;
    pthread_mutex_t wlock;
    pthread_cond_t wcond;
    pthread_t watcher;
    int watching, wstop;        /* under wlock */

    /* Stats */
    _Atomic uint64_t events_read, midi_sent;
    _Atomic int device_open;

    /* The drawing state: a seqlock, written only by the processor */
    _Atomic uint64_t seqlock;
    easempe_state state;
};

static uint64_t now_us(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u;
}

uint32_t easempe_abi_version(void) { return EASEMPE_ABI_VERSION; }
const char *easempe_version(void) { return EASEMPE_VERSION_STRING; }

size_t easempe_sizeof(const char *name)
{
    static const struct { const char *name; size_t size; } sizes[] = {
        {"settings", sizeof(easempe_settings)}, {"cell", sizeof(easempe_cell)},
        {"pad", sizeof(easempe_pad)}, {"pad_settings", sizeof(easempe_pad_settings)},
        {"table", sizeof(easempe_table)}, {"transform", sizeof(easempe_transform)},
        {"device_info", sizeof(easempe_device_info)}, {"device_entry", sizeof(easempe_device_entry)},
        {"input_event", sizeof(easempe_input_event)}, {"config", sizeof(easempe_config)},
        {"touch_state", sizeof(easempe_touch_state)}, {"state", sizeof(easempe_state)},
        {"stats", sizeof(easempe_stats)}, {"midi_message", sizeof(easempe_midi_message)},
        {"mapping", sizeof(easempe_mapping)}, {"expression", sizeof(easempe_expression)},
        {"touch_input", sizeof(easempe_touch_input)}, {"sample", sizeof(easempe_sample)},
        {"pad_extra", sizeof(easempe_pad_extra)}, {"glide", sizeof(easempe_glide)},
        {"remote_grid", sizeof(easempe_remote_grid)},
    };
    for (size_t i = 0; name != NULL && i < sizeof sizes / sizeof sizes[0]; i++)
        if (strcmp(name, sizes[i].name) == 0)
            return sizes[i].size;
    return 0;
}

void easempe_config_init(easempe_config *c)
{
    memset(c, 0, sizeof *c);
    c->size = sizeof *c;
    c->rt_priority = DEFAULT_RT_PRIORITY;
}

/* ---- The drawing state ------------------------------------------------------------------- */

static void publish(easempe *e)
{
    uint64_t s = atomic_load_explicit(&e->seqlock, memory_order_relaxed);
    atomic_store_explicit(&e->seqlock, s + 1, memory_order_relaxed);
    atomic_thread_fence(memory_order_release);
    easempe_state *st = &e->state;
    st->seq = (s + 2) / 2;
    st->enabled = e->enabled;
    st->playable = model_playable(&e->m);
    st->device_open = e->fd >= 0;
    st->device_input = e->device_input;
    st->touch_count = e->m.ntouches;
    for (int i = 0; i < e->m.ntouches; i++) {
        const model_touch *t = &e->m.touches[i];
        easempe_touch_state *o = &st->touches[i];
        o->id = t->id;
        o->pad = t->pad;
        o->distance = t->distance;
        o->distance0 = t->distance0;
        o->angle = t->angle;
        o->col = t->col;
        o->row = t->row;
        o->channel = t->channel;
        o->note = t->note;
        o->velocity = t->velocity;
        o->bend = t->bend;
        o->timbre = t->timbre;
        o->pressure = t->pressure;
        o->stolen = t->stolen;
        o->from_device = t->from_device;
        o->raw_pressure = t->raw_pressure;
        o->raw_major = t->raw_major;
        o->raw_minor = t->raw_minor;
        o->z = t->z;
        o->extra = t->extra;
        o->pitch = t->pitch;
        o->x = t->x;
        o->y = t->y;
        o->x0 = t->x0;
        o->y0 = t->y0;
        o->down_time_us = t->down_time_us;
    }
    atomic_store_explicit(&e->seqlock, s + 2, memory_order_release);
}

uint64_t easempe_state_seq(easempe *e)
{
    return atomic_load_explicit(&e->seqlock, memory_order_acquire) / 2;
}

int easempe_get_state(easempe *e, easempe_state *out)
{
    for (;;) {
        uint64_t s1 = atomic_load_explicit(&e->seqlock, memory_order_acquire);
        if (s1 & 1) {
            sched_yield();
            continue;
        }
        memcpy(out, &e->state, sizeof *out);
        atomic_thread_fence(memory_order_acquire);
        if (atomic_load_explicit(&e->seqlock, memory_order_relaxed) == s1)
            return 0;
    }
}

/* ---- Output -------------------------------------------------------------------------------- */

static void emit(void *user, const uint8_t *data, uint32_t len)
{
    easempe *e = user;
    easempe_midi_message msg;
    memset(&msg, 0, sizeof msg);
    msg.time_us = e->now_us;
    msg.len = len;
    memcpy(msg.data, data, len);
    atomic_fetch_add_explicit(&e->midi_sent, 1, memory_order_relaxed);
    if (e->cfg.sink != NULL)
        e->cfg.sink(e->cfg.sink_user, msg.time_us, msg.data, len);
    spsc_push(&e->monitor, &msg);  /* full: the monitor misses it */
#ifdef EASEMPE_HAVE_JACK
    if (e->jack != NULL && !jack_out_push(e->jack, &msg))
        atomic_fetch_add_explicit(&e->jstats.dropped, 1, memory_order_relaxed);
#endif
}

/* ---- Touch samples (the debug view) --------------------------------------------------------- */

/* A sample of a touch event: the raw values (slot NULL: injected, raw the contact), the model's
 * touch after it. Only while sampling; never waits (a full ring drops it). */
static void record(easempe *e, int kind, int32_t id, int slot_index, const mt_slot *slot, const model_raw *raw,
                   int has_pos, double x, double y, int grid)
{
    if (!atomic_load_explicit(&e->sampling, memory_order_relaxed))
        return;
    easempe_sample smp;
    memset(&smp, 0, sizeof smp);
    smp.time_us = e->now_us;
    smp.kind = kind;
    smp.id = id;
    smp.slot = -1;
    smp.z = smp.extra = -1;
    smp.z_level = -1;
    smp.pad = smp.col = smp.row = -1;
    uint32_t f = 0;
    if (slot != NULL) {
        f |= EASEMPE_SAMPLE_DEVICE;
        smp.slot = slot_index;
        smp.raw_x = slot->x;
        smp.raw_y = slot->y;
        smp.width_major = slot->wmajor;
        smp.width_minor = slot->wminor;
        smp.orientation = slot->orientation;
        if (slot->wmajor >= 0)
            f |= EASEMPE_SAMPLE_WIDTH_MAJOR;
        if (slot->wminor >= 0)
            f |= EASEMPE_SAMPLE_WIDTH_MINOR;
        if (slot->orientation != MT_UNKNOWN)
            f |= EASEMPE_SAMPLE_ORIENTATION;
    }
    smp.pressure = raw->pressure;
    smp.touch_major = raw->major;
    smp.touch_minor = raw->minor;
    if (raw->pressure >= 0)
        f |= EASEMPE_SAMPLE_PRESSURE;
    if (raw->major >= 0)
        f |= EASEMPE_SAMPLE_MAJOR;
    if (raw->minor >= 0)
        f |= EASEMPE_SAMPLE_MINOR;
    if (has_pos) {
        f |= EASEMPE_SAMPLE_POSITION;
        smp.x = x;
        smp.y = y;
    }
    if (kind != EASEMPE_UP && kind != EASEMPE_CANCEL) {
        for (int i = 0; i < e->m.ntouches; i++) {
            const model_touch *t = &e->m.touches[i];
            if (t->id != id || t->from_device != (slot != NULL))
                continue;
            f |= EASEMPE_SAMPLE_PLAYING;
            smp.pad = t->pad;
            smp.col = t->col;
            smp.row = t->row;
            smp.channel = t->channel;
            smp.note = t->note;
            smp.velocity = t->velocity;
            smp.bend = t->bend;
            smp.timbre = t->timbre;
            smp.channel_pressure = t->pressure;
            smp.z = t->z;
            smp.extra = t->extra;
            smp.distance = t->distance;
            smp.expression = t->expression;
            smp.z_level = t->z_level;
            break;
        }
    }
    if (grid)
        f |= EASEMPE_SAMPLE_GRID;
    smp.flags = f;
    if (!spsc_push(&e->samples, &smp))
        atomic_fetch_add_explicit(&e->samples_dropped, 1, memory_order_relaxed);
}

/* ---- Device touches ------------------------------------------------------------------------ */

static int ignored_index(easempe *e, int32_t id)
{
    for (int i = 0; i < e->nignored; i++)
        if (e->ignored[i] == id)
            return i;
    return -1;
}

static void ignore(easempe *e, int32_t id)
{
    if (ignored_index(e, id) < 0 && e->nignored < MAX_IGNORED)
        e->ignored[e->nignored++] = id;
}

static void on_mt(void *user, int kind, int32_t id, const mt_slot *slot, uint64_t time_us)
{
    easempe *e = user;
    e->now_us = time_us;
    model_raw raw = {slot->pressure, slot->major, slot->minor};
    int slot_index = (int)(slot - e->parser.slots);
    double x = 0, y = 0;
    int has_pos = easempe_map_point(&e->tf, &e->dev, slot->x, slot->y, &x, &y) == 0;
    int i = ignored_index(e, id);
    if (e->grid.s != NULL) {
        /* The remote grid takes the device's touches (nothing plays) */
        if (kind == EASEMPE_UP && i >= 0)
            e->ignored[i] = e->ignored[--e->nignored];
        int grid = 0;
        if (e->device_input) {
            /* the sample is the grid's if the grid has the touch (an UP: had it); one that
             * landed outside the grid rect isn't: the host's other parts take it */
            int had = rg_has(&e->grid, id, 1);
            rg_input(&e->grid, kind, id, 1, has_pos, x, y, &raw, time_us);
            grid = kind == EASEMPE_UP || kind == EASEMPE_CANCEL ? had : rg_has(&e->grid, id, 1);
        }
        record(e, kind, id, slot_index, slot, &raw, has_pos, x, y, grid);
        return;
    }
    if (kind == EASEMPE_UP) {
        if (i >= 0)
            e->ignored[i] = e->ignored[--e->nignored];
        else if (model_input_ex(&e->m, EASEMPE_UP, id, 0, 0, 1, time_us, &raw))
            publish(e);
        record(e, kind, id, slot_index, slot, &raw, has_pos, x, y, 0);
        return;
    }
    int plays = i < 0;
    if (plays && (!e->enabled || !e->device_input)) {
        if (kind == EASEMPE_DOWN)
            ignore(e, id);  /* down while disabled: ignored until it lifts */
        plays = 0;
    }
    if (plays && has_pos && model_input_ex(&e->m, kind, id, x, y, 1, time_us, &raw))
        publish(e);
    record(e, kind, id, slot_index, slot, &raw, has_pos, x, y, 0);
}

static void set_device(easempe *e, const easempe_device_info *info, int fd)
{
    e->dev = *info;
    e->have_dev = 1;
    mt_init(&e->parser, info->slots > 0 ? info->slots : MT_MAX_SLOTS, fd, on_mt, e);
    e->parser.has_pressure = info->has_pressure;
    e->parser.has_major = info->has_major;
    e->parser.has_minor = info->has_minor;
    e->parser.has_wmajor = info->has_width_major;
    e->parser.has_wminor = info->has_width_minor;
    e->parser.has_orientation = info->has_orientation;
    e->nignored = 0;
}

/* The device's touches end (unplugged, replaced): UPs for them. */
static void drop_device_touches(easempe *e)
{
    /* The grid's: UPs, also as samples (the host follows the grid's touches by them) */
    model_raw none = {-1, -1, -1};
    mt_slot gone = {.tid = -1, .pressure = -1, .major = -1, .minor = -1, .wmajor = -1, .wminor = -1,
                    .orientation = MT_UNKNOWN, .reported = -1};
    for (int i = e->grid.ntouches - 1; i >= 0; i--)
        if (e->grid.touches[i].from_device) {
            int32_t id = e->grid.touches[i].id;
            rg_input(&e->grid, EASEMPE_UP, id, 1, 0, 0, 0, &none, e->now_us);
            record(e, EASEMPE_UP, id, -1, &gone, &none, 0, 0, 0, 1);
        }
    rg_wake(&e->grid);
    int changed = 0;
    for (int i = e->m.ntouches - 1; i >= 0; i--)
        if (e->m.touches[i].from_device)
            changed |= model_input(&e->m, EASEMPE_UP, e->m.touches[i].id, 0, 0, 1, e->now_us, -1, -1);
    e->nignored = 0;
    if (changed)
        publish(e);
}

static void close_device(easempe *e)
{
    if (e->fd >= 0) {
        close(e->fd);
        e->fd = -1;
    }
    e->now_us = now_us();
    drop_device_touches(e);
    mt_init(&e->parser, MT_MAX_SLOTS, -1, on_mt, e);
    atomic_store(&e->device_open, 0);
    e->retry_at = now_us() + RETRY_US;
    publish(e);
}

static void try_open_device(easempe *e)
{
    char path[256];
    if (strcmp(e->device, "auto") == 0) {
        if (easempe_find_device(path, sizeof path) != 0) {
            e->retry_at = now_us() + RETRY_US;
            return;
        }
    } else {
        snprintf(path, sizeof path, "%s", e->device);
    }
    easempe_device_info info;
    int fd = evdev_open(path, &info);
    if (fd < 0) {
        e->retry_at = now_us() + RETRY_US;
        return;
    }
    e->fd = fd;
    set_device(e, &info, fd);
    /* Fingers already down: take their state now, and ignore them until they lift */
    if (mt_resync(&e->parser) == 0)
        for (int i = 0; i < e->parser.nslots; i++)
            if (e->parser.slots[i].tid != -1) {
                e->parser.slots[i].reported = e->parser.slots[i].tid;
                ignore(e, e->parser.slots[i].tid);
            }
    atomic_store(&e->device_open, 1);
    publish(e);
}

static void read_device(easempe *e)
{
    struct input_event evs[64];
    for (;;) {
        ssize_t n = read(e->fd, evs, sizeof evs);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            if (errno != EAGAIN)
                close_device(e);  /* ENODEV: unplugged; retried */
            return;
        }
        if (n == 0) {
            close_device(e);
            return;
        }
        size_t count = (size_t)n / sizeof evs[0];
        atomic_fetch_add_explicit(&e->events_read, count, memory_order_relaxed);
        for (size_t i = 0; i < count; i++) {
            easempe_input_event ev = {evs[i].input_event_sec, evs[i].input_event_usec, evs[i].type,
                                      evs[i].code, evs[i].value};
            mt_feed(&e->parser, &ev);
            if (ev.type == EV_SYN && ev.code == SYN_REPORT)
                rg_wake(&e->grid);  /* one wake per touch frame */
        }
        if (count < sizeof evs / sizeof evs[0])
            return;
    }
}

/* ---- Commands ------------------------------------------------------------------------------ */

static void execute(easempe *e, command *c)
{
    e->now_us = c->time_us;
    switch (c->type) {
    case CMD_TOUCH: {
        model_raw raw = {c->u.touch.pressure, c->u.touch.size, c->u.touch.minor};
        int grid = 0;
        if (e->grid.s != NULL) {
            int had = rg_has(&e->grid, c->u.touch.id, 0);
            rg_input(&e->grid, c->u.touch.kind, c->u.touch.id, 0, 1, c->u.touch.x, c->u.touch.y, &raw, c->time_us);
            grid = c->u.touch.kind == EASEMPE_UP || c->u.touch.kind == EASEMPE_CANCEL ? had
                                                                                       : rg_has(&e->grid, c->u.touch.id, 0);
        } else if (e->enabled && model_input_ex(&e->m, c->u.touch.kind, c->u.touch.id, c->u.touch.x, c->u.touch.y,
                                              0, c->time_us, &raw))
            publish(e);
        record(e, c->u.touch.kind, c->u.touch.id, -1, NULL, &raw, 1, c->u.touch.x, c->u.touch.y, grid);
        break;
    }
    case CMD_EVENT:
        if (e->have_dev && e->fd < 0) {
            atomic_fetch_add_explicit(&e->events_read, 1, memory_order_relaxed);
            mt_feed(&e->parser, &c->u.event);
            if (c->u.event.type == EV_SYN && c->u.event.code == SYN_REPORT)
                rg_wake(&e->grid);  /* one wake per touch frame */
        }
        break;
    case CMD_DEVINFO:
        if (e->fd < 0) {
            drop_device_touches(e);
            set_device(e, c->u.devinfo, -1);
        }
        free(c->u.devinfo);
        break;
    case CMD_TABLE: {
        model_table *old = e->table;
        model_set_table(&e->m, c->u.table);
        e->table = c->u.table;
        free(old);
        publish(e);
        break;
    }
    case CMD_TRANSFORM:
        e->tf = c->u.transform;
        break;
    case CMD_ENABLE:
        if (c->u.enabled && !e->enabled) {
            /* Fingers down now were meant for another screen: ignored until they lift */
            for (int i = 0; i < e->parser.nslots; i++)
                if (e->parser.slots[i].reported != -1)
                    ignore(e, e->parser.slots[i].reported);
        } else if (!c->u.enabled && e->enabled) {
            model_release_all(&e->m);
        }
        e->enabled = c->u.enabled != 0;
        publish(e);
        break;
    case CMD_DEVICE_INPUT:
        if (c->u.enabled && !e->device_input) {
            /* As enabling: the fingers down now are ignored until they lift */
            for (int i = 0; i < e->parser.nslots; i++)
                if (e->parser.slots[i].reported != -1)
                    ignore(e, e->parser.slots[i].reported);
        } else if (!c->u.enabled && e->device_input) {
            drop_device_touches(e);
            for (int i = 0; i < e->parser.nslots; i++)
                if (e->parser.slots[i].reported != -1)
                    ignore(e, e->parser.slots[i].reported);
        }
        e->device_input = c->u.enabled != 0;
        publish(e);
        break;
    case CMD_CONFIG:
        model_start(&e->m);
        break;
    case CMD_RELEASE:
        model_release_all(&e->m);
        publish(e);
        break;
    case CMD_RESET:
        model_reset(&e->m);
        publish(e);
        break;
    case CMD_GRID:
        if (c->u.grid.surface != NULL && e->grid.s == NULL) {
            model_release_all(&e->m);  /* the touches go to the grid from now: nothing plays */
            publish(e);
        }
        rg_set(&e->grid, c->u.grid.surface, &c->u.grid.cfg);
        break;
    case CMD_GRID_RELEASE:
        rg_release(&e->grid);
        break;
    case CMD_GRID_POST:
        rg_post(&e->grid, &c->u.post);  /* woken with the batch (drain) */
        break;
    }
}

static void drain(easempe *e)
{
    pthread_mutex_lock(&e->qlock);
    while (e->qtail != e->qhead) {
        command c = e->queue[e->qtail % QUEUE_SIZE];
        e->qtail++;
        pthread_mutex_unlock(&e->qlock);
        execute(e, &c);
        pthread_mutex_lock(&e->qlock);
        e->done++;
        pthread_cond_broadcast(&e->qcond);
    }
    pthread_mutex_unlock(&e->qlock);
    rg_wake(&e->grid);  /* the batch's injected touches, a release */
}

static void drain_here(easempe *e)
{
    pthread_mutex_lock(&e->proc_lock);
    drain(e);
    pthread_mutex_unlock(&e->proc_lock);
}

static int post(easempe *e, command *c)
{
    if (c->time_us == 0)
        c->time_us = now_us();
    pthread_mutex_lock(&e->qlock);
    while (e->qhead - e->qtail >= QUEUE_SIZE) {
        if (!atomic_load(&e->running)) {
            pthread_mutex_unlock(&e->qlock);
            drain_here(e);  /* no engine thread: make room ourselves */
            pthread_mutex_lock(&e->qlock);
        } else {
            pthread_cond_wait(&e->qcond, &e->qlock);
        }
    }
    e->queue[e->qhead % QUEUE_SIZE] = *c;
    e->qhead++;
    e->posted++;
    pthread_mutex_unlock(&e->qlock);
    if (atomic_load(&e->running)) {
        uint64_t one = 1;
        ssize_t r = write(e->wakefd, &one, sizeof one);
        (void)r;
    }
    return 0;
}

int easempe_sync(easempe *e)
{
    if (!atomic_load(&e->running)) {
        drain_here(e);
        return 0;
    }
    pthread_mutex_lock(&e->qlock);
    uint64_t ticket = e->posted;
    while (e->done < ticket && atomic_load(&e->running))
        pthread_cond_wait(&e->qcond, &e->qlock);
    pthread_mutex_unlock(&e->qlock);
    if (!atomic_load(&e->running))
        drain_here(e);  /* stopped meanwhile */
    return 0;
}

/* ---- The engine thread --------------------------------------------------------------------- */

static void *engine_thread(void *arg)
{
    easempe *e = arg;
    while (!atomic_load(&e->stopping)) {
        if (e->device[0] && e->fd < 0 && now_us() >= e->retry_at) {
            pthread_mutex_lock(&e->proc_lock);
            try_open_device(e);
            pthread_mutex_unlock(&e->proc_lock);
        }
        struct pollfd fds[2] = {{e->wakefd, POLLIN, 0}, {e->fd, POLLIN, 0}};
        int nfds = e->fd >= 0 ? 2 : 1;
        int timeout = e->device[0] && e->fd < 0 ? (int)(RETRY_US / 1000) : -1;
        int r = poll(fds, (nfds_t)nfds, timeout);
        if (r < 0 && errno != EINTR)
            break;
        if (r <= 0)
            continue;
        pthread_mutex_lock(&e->proc_lock);
        if (fds[0].revents & POLLIN) {
            uint64_t v;
            ssize_t n = read(e->wakefd, &v, sizeof v);
            (void)n;
        }
        drain(e);
        if (nfds == 2 && fds[1].revents) {
            if (fds[1].revents & (POLLERR | POLLHUP | POLLNVAL))
                close_device(e);
            else
                read_device(e);
        }
        pthread_mutex_unlock(&e->proc_lock);
    }
    return NULL;
}

/* ---- The JACK watcher -------------------------------------------------------------------- */

#ifdef EASEMPE_HAVE_JACK
/* Replaces the client (both locks: emit uses it under proc_lock, the stats and connect under
 * jack_lock) and closes the old one */
static void jack_replace(easempe *e, jack_out *j)
{
    pthread_mutex_lock(&e->jack_lock);
    jack_out *old = e->jack;
    pthread_mutex_lock(&e->proc_lock);
    e->jack = j;
    pthread_mutex_unlock(&e->proc_lock);
    jack_out_close(old);
    pthread_mutex_unlock(&e->jack_lock);
}

/* Opens the client if there is none (the server or a free name was missing); one the server
 * shut down is closed first (jack2 can't open a client while a dead one is still open). */
static void jack_watch_tick(easempe *e)
{
    jack_out *cur = e->jack;  /* only this thread writes it while the watcher runs */
    if (cur != NULL) {
        if (jack_out_active(cur))
            return;
        jack_replace(e, NULL);
        atomic_store(&e->jack_error, -ESHUTDOWN);
        atomic_store(&e->jack_status, 0);
    }
    jack_out *j = NULL;
    uint32_t status;
    int err = jack_out_open(&j, e->suffix, &e->jstats, &status);
    atomic_store(&e->jack_error, err);
    atomic_store(&e->jack_status, status);
    if (err == 0)
        jack_replace(e, j);
}

static void *jack_watch(void *arg)
{
    easempe *e = arg;
    int interval = e->cfg.jack_retry_ms > 0 ? e->cfg.jack_retry_ms : JACK_RETRY_MS;
    pthread_mutex_lock(&e->wlock);
    while (!e->wstop) {
        struct timespec at;
        clock_gettime(CLOCK_MONOTONIC, &at);
        at.tv_sec += interval / 1000;
        at.tv_nsec += (long)(interval % 1000) * 1000000L;
        if (at.tv_nsec >= 1000000000L) {
            at.tv_sec++;
            at.tv_nsec -= 1000000000L;
        }
        while (!e->wstop && pthread_cond_timedwait(&e->wcond, &e->wlock, &at) != ETIMEDOUT)
            ;
        if (e->wstop)
            break;
        pthread_mutex_unlock(&e->wlock);
        jack_watch_tick(e);
        pthread_mutex_lock(&e->wlock);
    }
    pthread_mutex_unlock(&e->wlock);
    return NULL;
}
#endif

static void stop_watcher(easempe *e)
{
    pthread_mutex_lock(&e->wlock);
    int watching = e->watching;
    e->wstop = 1;
    e->watching = 0;
    pthread_cond_broadcast(&e->wcond);
    pthread_mutex_unlock(&e->wlock);
    if (watching)
        pthread_join(e->watcher, NULL);
}

/* ---- Lifecycle ---------------------------------------------------------------------------- */

static void init_mutex(pthread_mutex_t *m)
{
    pthread_mutexattr_t a;
    pthread_mutexattr_init(&a);
    pthread_mutexattr_setprotocol(&a, PTHREAD_PRIO_INHERIT);
    pthread_mutex_init(m, &a);
    pthread_mutexattr_destroy(&a);
}

easempe *easempe_create(const easempe_config *config)
{
    if (config == NULL || config->size != sizeof(easempe_config))
        return NULL;
    easempe *e = calloc(1, sizeof *e);
    if (e == NULL)
        return NULL;
    e->cfg = *config;
    if (config->device != NULL)
        snprintf(e->device, sizeof e->device, "%s", config->device);
    if (config->jack_suffix != NULL)
        snprintf(e->suffix, sizeof e->suffix, "%s", config->jack_suffix);
    e->cfg.device = NULL;
    e->cfg.jack_suffix = NULL;
    e->device_input = 1;
    e->queue = calloc(QUEUE_SIZE, sizeof(command));
    e->wakefd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
    if (e->queue == NULL || e->wakefd < 0 || spsc_init(&e->monitor, MONITOR_SIZE, sizeof(easempe_midi_message)) != 0 ||
        spsc_init(&e->samples, EASEMPE_SAMPLE_RING, sizeof(easempe_sample)) != 0) {
        if (e->wakefd >= 0)
            close(e->wakefd);
        spsc_free(&e->monitor);
        free(e->queue);
        free(e);
        return NULL;
    }
    init_mutex(&e->qlock);
    init_mutex(&e->proc_lock);
    pthread_cond_init(&e->qcond, NULL);
    pthread_mutex_init(&e->jack_lock, NULL);
    pthread_mutex_init(&e->wlock, NULL);
    pthread_condattr_t ca;
    pthread_condattr_init(&ca);
    pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
    pthread_cond_init(&e->wcond, &ca);
    pthread_condattr_destroy(&ca);
    e->fd = -1;
    model_init(&e->m, emit, e);
    easempe_transform_init(&e->tf);
    mt_init(&e->parser, MT_MAX_SLOTS, -1, on_mt, e);
    rg_init(&e->grid);
    publish(e);
    return e;
}

int easempe_start(easempe *e)
{
    if (atomic_load(&e->running))
        return 0;
    drain_here(e);  /* what was posted before runs first, in order */
    atomic_store(&e->jack_error, 0);
    atomic_store(&e->jack_status, 0);
#ifdef EASEMPE_HAVE_JACK
    if (e->cfg.jack && e->jack == NULL) {
        /* No server or no free name: the engine runs without JACK, the watcher tries again */
        jack_out *j = NULL;
        uint32_t status;
        int jerr = jack_out_open(&j, e->suffix, &e->jstats, &status);
        atomic_store(&e->jack_error, jerr);
        atomic_store(&e->jack_status, status);
        pthread_mutex_lock(&e->jack_lock);
        e->jack = j;
        pthread_mutex_unlock(&e->jack_lock);
    }
#else
    if (e->cfg.jack)
        atomic_store(&e->jack_error, -ENOTSUP);
#endif
    atomic_store(&e->stopping, 0);
    e->retry_at = 0;
    atomic_store(&e->running, 1);
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    int err = -1;
    if (e->cfg.rt_priority > 0) {
        struct sched_param sp = {.sched_priority = e->cfg.rt_priority};
        pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
        pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
        pthread_attr_setschedparam(&attr, &sp);
        err = pthread_create(&e->thread, &attr, engine_thread, e);
        e->realtime = err == 0;
        e->rt_error = err;
    } else {
        e->rt_error = 0;
    }
    if (err != 0)  /* no SCHED_FIFO allowed (or asked): a normal thread */
        err = pthread_create(&e->thread, NULL, engine_thread, e);
    pthread_attr_destroy(&attr);
    if (err != 0) {
        atomic_store(&e->running, 0);
        e->realtime = 0;
        return -err;
    }
    pthread_setname_np(e->thread, "easempe");
#ifdef EASEMPE_HAVE_JACK
    if (e->cfg.jack && e->cfg.jack_retry_ms >= 0) {
        pthread_mutex_lock(&e->wlock);
        e->wstop = 0;
        e->watching = pthread_create(&e->watcher, NULL, jack_watch, e) == 0;
        pthread_mutex_unlock(&e->wlock);
        if (e->watching)
            pthread_setname_np(e->watcher, "easempe-jack");
    }
#endif
    return 0;
}

void easempe_stop(easempe *e)
{
    if (!atomic_load(&e->running))
        return;
    stop_watcher(e);  /* the JACK client stays as it is from here */
    /* The held notes end while the outputs still run */
    easempe_release_all(e);
    easempe_sync(e);
#ifdef EASEMPE_HAVE_JACK
    if (e->jack != NULL)
        jack_out_drain(e->jack, 200);
#endif
    atomic_store(&e->stopping, 1);
    uint64_t one = 1;
    ssize_t r = write(e->wakefd, &one, sizeof one);
    (void)r;
    pthread_join(e->thread, NULL);
    pthread_mutex_lock(&e->qlock);
    atomic_store(&e->running, 0);
    pthread_cond_broadcast(&e->qcond);
    pthread_mutex_unlock(&e->qlock);
    e->realtime = 0;
    pthread_mutex_lock(&e->proc_lock);
    if (e->fd >= 0)
        close_device(e);
    pthread_mutex_unlock(&e->proc_lock);
#ifdef EASEMPE_HAVE_JACK
    pthread_mutex_lock(&e->jack_lock);
    jack_out_close(e->jack);
    e->jack = NULL;
    pthread_mutex_unlock(&e->jack_lock);
#endif
}

void easempe_destroy(easempe *e)
{
    if (e == NULL)
        return;
    easempe_stop(e);
    easempe_release_all(e);
    easempe_sync(e);
    model_set_table(&e->m, NULL);
    free(e->table);
    /* Commands nobody ran (none after the sync) */
    close(e->wakefd);
    spsc_free(&e->monitor);
    spsc_free(&e->samples);
    pthread_cond_destroy(&e->qcond);
    pthread_mutex_destroy(&e->qlock);
    pthread_mutex_destroy(&e->proc_lock);
    pthread_mutex_destroy(&e->jack_lock);
    pthread_mutex_destroy(&e->wlock);
    pthread_cond_destroy(&e->wcond);
    free(e->queue);
    free(e);
}

/* ---- Control ----------------------------------------------------------------------------- */

int easempe_set_table(easempe *e, const easempe_table *table)
{
    int err;
    command c = {.type = CMD_TABLE};
    c.u.table = model_table_copy(table, &err);
    if (c.u.table == NULL)
        return err;
    return post(e, &c);
}

int easempe_set_transform(easempe *e, const easempe_transform *t)
{
    if (t == NULL || t->size != sizeof(easempe_transform) ||
        (t->rotation != 0 && t->rotation != 90 && t->rotation != 180 && t->rotation != 270))
        return -EINVAL;
    command c = {.type = CMD_TRANSFORM};
    c.u.transform = *t;
    return post(e, &c);
}

int easempe_enable(easempe *e, int enabled)
{
    command c = {.type = CMD_ENABLE};
    c.u.enabled = enabled != 0;
    return post(e, &c);
}

int easempe_set_device_input(easempe *e, int on)
{
    command c = {.type = CMD_DEVICE_INPUT};
    c.u.enabled = on != 0;
    return post(e, &c);
}

int easempe_send_config(easempe *e)
{
    command c = {.type = CMD_CONFIG};
    return post(e, &c);
}

int easempe_release_all(easempe *e)
{
    command c = {.type = CMD_RELEASE};
    return post(e, &c);
}

int easempe_reset(easempe *e)
{
    command c = {.type = CMD_RESET};
    return post(e, &c);
}

int easempe_touch(easempe *e, int kind, int32_t id, double x, double y, int32_t pressure, int32_t size)
{
    easempe_touch_input t = {.size = sizeof t, .kind = kind, .id = id, .pressure = pressure, .major = size,
                             .minor = -1, .x = x, .y = y};
    return easempe_touch_ex(e, &t);
}

int easempe_touch_ex(easempe *e, const easempe_touch_input *t)
{
    if (t == NULL || t->size != sizeof *t || t->kind < EASEMPE_DOWN || t->kind > EASEMPE_CANCEL)
        return -EINVAL;
    command c = {.type = CMD_TOUCH};
    c.time_us = t->time_us;
    c.u.touch.kind = t->kind;
    c.u.touch.id = t->id;
    c.u.touch.x = t->x;
    c.u.touch.y = t->y;
    c.u.touch.pressure = t->pressure < 0 ? -1 : t->pressure;
    c.u.touch.size = t->major < 0 ? -1 : t->major;
    c.u.touch.minor = t->minor < 0 ? -1 : t->minor;
    return post(e, &c);
}

int easempe_set_remote_grid(easempe *e, void *surface, size_t length, const easempe_remote_grid *grid)
{
    command c = {.type = CMD_GRID};
    if (surface != NULL) {
        if (!easempe_surface_valid((const easempe_surface *)surface, length))
            return -EPROTO;
        int err = rg_check(grid);
        if (err != 0)
            return err;
        c.u.grid.cfg = *grid;
    } else {
        easempe_remote_grid_init(&c.u.grid.cfg);
    }
    c.u.grid.surface = surface;
    return post(e, &c);
}

int easempe_remote_grid_release(easempe *e)
{
    command c = {.type = CMD_GRID_RELEASE};
    return post(e, &c);
}

int easempe_remote_grid_post(easempe *e, const easempe_surface_event *event)
{
    int err = rg_post_check(event);
    if (err != 0)
        return err;
    command c = {.type = CMD_GRID_POST};
    c.u.post = *event;
    return post(e, &c);
}

int easempe_set_sampling(easempe *e, int on)
{
    atomic_store_explicit(&e->sampling, on != 0, memory_order_relaxed);
    return 0;
}

size_t easempe_read_samples(easempe *e, easempe_sample *out, size_t max)
{
    size_t n = 0;
    while (n < max && spsc_pop(&e->samples, &out[n]))
        n++;
    return n;
}

uint64_t easempe_samples_dropped(easempe *e)
{
    return atomic_load_explicit(&e->samples_dropped, memory_order_relaxed);
}

int easempe_set_device_info(easempe *e, const easempe_device_info *info)
{
    if (info == NULL || info->x_max <= info->x_min || info->y_max <= info->y_min)
        return -EINVAL;
    command c = {.type = CMD_DEVINFO};
    c.u.devinfo = malloc(sizeof *info);
    if (c.u.devinfo == NULL)
        return -ENOMEM;
    *c.u.devinfo = *info;
    return post(e, &c);
}

int easempe_feed_events(easempe *e, const easempe_input_event *events, size_t count)
{
    for (size_t i = 0; i < count; i++) {
        command c = {.type = CMD_EVENT};
        c.u.event = events[i];
        post(e, &c);
    }
    return 0;
}

size_t easempe_read_monitor(easempe *e, easempe_midi_message *out, size_t max)
{
    size_t n = 0;
    while (n < max && spsc_pop(&e->monitor, &out[n]))
        n++;
    return n;
}

int easempe_get_stats(easempe *e, easempe_stats *s)
{
    memset(s, 0, sizeof *s);
    s->running = atomic_load(&e->running);
    s->realtime = e->realtime;
    s->rt_error = e->rt_error;
    s->sched_policy = -1;
    s->jack_sched_policy = -1;
    if (s->running) {
        int policy;
        struct sched_param sp;
        if (pthread_getschedparam(e->thread, &policy, &sp) == 0) {
            s->sched_policy = policy == SCHED_FIFO ? 1 : policy == SCHED_RR ? 2 : 0;
            s->sched_priority = sp.sched_priority;
        }
    }
    s->device_open = atomic_load(&e->device_open);
    s->events_read = atomic_load(&e->events_read);
    s->syn_dropped = e->parser.syn_dropped;
    s->midi_sent = atomic_load(&e->midi_sent);
    s->jack_dropped = atomic_load(&e->jstats.dropped);
    s->jack_late = atomic_load(&e->jstats.late);
    s->jack_clock = atomic_load(&e->jstats.clock);
    s->jack_clock_offset_us = atomic_load(&e->jstats.clock_offset_us);
    s->jack_clock_window_ns = atomic_load(&e->jstats.clock_window_ns);
    s->jack_error = atomic_load(&e->jack_error);
    s->jack_status = atomic_load(&e->jack_status);
#ifdef EASEMPE_HAVE_JACK
    pthread_mutex_lock(&e->jack_lock);
    s->jack_active = jack_out_active(e->jack);
    if (e->jack != NULL)
        snprintf(s->jack_client, sizeof s->jack_client, "%s", jack_out_name(e->jack));
    if (s->jack_active) {
        int server_rt, policy, priority;
        jack_out_realtime(e->jack, &server_rt, &policy, &priority);
        s->jack_server_realtime = server_rt;
        s->jack_sched_policy = policy < 0 ? -1 : policy == SCHED_FIFO ? 1 : policy == SCHED_RR ? 2 : 0;
        s->jack_sched_priority = priority;
    } else if (e->jack != NULL && s->jack_error == 0) {
        s->jack_error = -ESHUTDOWN;  /* the server went away; the watcher's next try says more */
    }
    pthread_mutex_unlock(&e->jack_lock);
#endif
    return 0;
}

int easempe_get_device_info(easempe *e, easempe_device_info *info)
{
    int err = -ENODEV;
    pthread_mutex_lock(&e->proc_lock);
    if (e->fd >= 0) {
        *info = e->dev;
        err = 0;
    }
    pthread_mutex_unlock(&e->proc_lock);
    return err;
}

int easempe_connect(easempe *e, const char *destination)
{
#ifdef EASEMPE_HAVE_JACK
    int err = -ENOTCONN;
    pthread_mutex_lock(&e->jack_lock);
    if (jack_out_active(e->jack))
        err = jack_out_connect(e->jack, destination);
    pthread_mutex_unlock(&e->jack_lock);
    return err;
#else
    (void)e;
    (void)destination;
    return -ENOTCONN;
#endif
}

size_t easempe_jack_error_text(int32_t error, uint32_t status, char *buf, size_t size)
{
    return jack_error_text(error, status, buf, size);
}
