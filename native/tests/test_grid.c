/* The engine's remote grid (easempe_set_remote_grid): a device's touch frames as key events in
 * the surface memory, the held block, the hand-over (the engine lets go: EV_RESET, then it doesn't
 * write), the checks of the arguments, and the latency from a fed touch frame to a client asleep
 * in easempe_surface_wait (printed; the engine thread running).
 *
 * The event rules themselves are checked against Python's GridHost, event for event, by
 * tests/test_grid_native.py.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define _GNU_SOURCE
#include <errno.h>
#include <linux/input.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include "easempe.h"
#include "easempe_surface.h"

static int checks, failures;

#define CHECK(cond) do { checks++; if (!(cond)) { failures++; \
    fprintf(stderr, "%s:%d: %s: CHECK(%s) failed\n", __FILE__, __LINE__, __func__, #cond); } } while (0)
#define CHECK_EQ(a, b) do { long long _a = (long long)(a), _b = (long long)(b); checks++; if (_a != _b) { \
    failures++; fprintf(stderr, "%s:%d: %s: %s == %lld, expected %lld\n", __FILE__, __LINE__, __func__, \
    #a, _a, _b); } } while (0)

/* A client's surface in shared anonymous memory: ready, alive */
static easempe_surface *client(void)
{
    void *m = mmap(NULL, sizeof(easempe_surface), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (m == MAP_FAILED) {
        perror("mmap");
        exit(1);
    }
    easempe_surface *s = m;
    easempe_surface_init(s, "test", 0, 7, (uint32_t)getpid(), EASEMPE_SURFACE_F_GRID);
    easempe_surface_heartbeat(&s->header.client_heartbeat_ms);
    easempe_surface_store(&s->header.client_state, EASEMPE_SURFACE_READY);
    return s;
}

/* An engine without a device thread: a 1600 x 800 replay device over the whole grid rect */
static easempe *engine(void)
{
    easempe_config cfg;
    easempe_config_init(&cfg);
    cfg.rt_priority = 0;
    easempe *e = easempe_create(&cfg);
    easempe_device_info info;
    memset(&info, 0, sizeof info);
    info.x_max = 1600;
    info.y_max = 800;
    info.slots = 10;
    easempe_set_device_info(e, &info);
    easempe_transform t;
    easempe_transform_init(&t);
    easempe_set_transform(e, &t);
    return e;
}

static size_t ev(easempe_input_event *out, size_t n, uint64_t time_us, uint16_t type, uint16_t code, int32_t value)
{
    out[n].sec = (int64_t)(time_us / 1000000u);
    out[n].usec = (int64_t)(time_us % 1000000u);
    out[n].type = type;
    out[n].code = code;
    out[n].value = value;
    return n + 1;
}

/* A frame of slot 0: a landing (tid >= 0 new), a move (tid -2: keep), a lift (tid -1) */
static void frame(easempe *e, uint64_t time_us, int32_t tid, int32_t x, int32_t y)
{
    easempe_input_event evs[6];
    size_t n = ev(evs, 0, time_us, EV_ABS, ABS_MT_SLOT, 0);
    if (tid != -2)
        n = ev(evs, n, time_us, EV_ABS, ABS_MT_TRACKING_ID, tid);
    if (tid != -1) {
        n = ev(evs, n, time_us, EV_ABS, ABS_MT_POSITION_X, x);
        n = ev(evs, n, time_us, EV_ABS, ABS_MT_POSITION_Y, y);
    }
    n = ev(evs, n, time_us, EV_SYN, SYN_REPORT, 0);
    easempe_feed_events(e, evs, n);
}

static int pop(easempe_surface *s, easempe_surface_event *out, int max)
{
    int n = 0;
    while (n < max && easempe_surface_pop(s, &out[n]))
        n++;
    return n;
}

static void test_device_keys(void)
{
    easempe_surface *s = client();
    easempe *e = engine();
    easempe_remote_grid g;
    easempe_remote_grid_init(&g);
    CHECK_EQ(g.cols, 16);
    CHECK_EQ(g.rows, 8);
    CHECK_EQ(g.slide, 1);
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, &g), 0);
    /* key (1, 0) of 16 x 8 (100 x 100 device units a key), a slide to (2, 0), the lift */
    frame(e, 10000000, 5, 150, 50);
    frame(e, 10020000, -2, 250, 50);
    easempe_sync(e);
    CHECK_EQ(s->held.key[0], 1u << 2);
    frame(e, 10040000, -1, 0, 0);
    easempe_sync(e);
    easempe_surface_event evs[16];
    int n = pop(s, evs, 16);
    CHECK_EQ(n, 4);
    int want[4][3] = {{1, 0, 1}, {1, 0, 0}, {2, 0, 1}, {2, 0, 0}};
    for (int i = 0; i < n && i < 4; i++) {
        CHECK_EQ(evs[i].kind, EASEMPE_EV_KEY);
        CHECK_EQ(evs[i].x, want[i][0]);
        CHECK_EQ(evs[i].y, want[i][1]);
        CHECK_EQ(evs[i].value, want[i][2]);
        CHECK_EQ(evs[i].touch, 0);
        CHECK_EQ(evs[i].flags, 0);  /* no POS, MOVE wanted */
    }
    CHECK_EQ(evs[0].time_ns, 10000000000ull);
    CHECK_EQ(evs[1].time_ns, 10020000000ull);
    CHECK_EQ(s->held.key[0], 0);
    CHECK_EQ(s->held.h.seq, 8);  /* four changes of the held block: (1, 0), none, (2, 0), none */

    /* No MIDI: nothing plays, also when enabled */
    easempe_enable(e, 1);
    frame(e, 11000000, 6, 50, 750);
    easempe_sync(e);
    easempe_state st;
    easempe_get_state(e, &st);
    CHECK_EQ(st.touch_count, 0);
    easempe_midi_message msgs[8];
    CHECK_EQ(easempe_read_monitor(e, msgs, 8), 0);
    CHECK_EQ(pop(s, evs, 16), 1);
    CHECK_EQ(s->held.key[7], 1);

    /* The hand-over: the engine lets go (the key up as EV_RESET), then writes nothing */
    CHECK_EQ(easempe_set_remote_grid(e, NULL, 0, NULL), 0);
    easempe_sync(e);
    n = pop(s, evs, 16);
    CHECK_EQ(n, 1);
    CHECK_EQ(evs[0].kind, EASEMPE_EV_RESET);
    CHECK_EQ(s->held.key[7], 0);
    uint32_t head = s->ring.head;
    frame(e, 11020000, -2, 450, 450);
    frame(e, 11040000, -1, 0, 0);
    frame(e, 11060000, 7, 450, 450);
    easempe_sync(e);
    CHECK_EQ(s->ring.head, head);
    easempe_destroy(e);
    munmap(s, sizeof *s);
}

static void test_arguments(void)
{
    easempe_surface *s = client();
    easempe *e = engine();
    easempe_remote_grid g;
    easempe_remote_grid_init(&g);
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s - 1, &g), -EPROTO);
    s->header.version_major = 99;
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, &g), -EPROTO);
    s->header.version_major = EASEMPE_SURFACE_VERSION_MAJOR;
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, NULL), -EINVAL);
    g.cols = 33;
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, &g), -EINVAL);
    easempe_remote_grid_init(&g);
    g.z.source = EASEMPE_SOURCE_PRESSURE;
    g.z.in_max = g.z.in_min;
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, &g), -EINVAL);
    g.z.in_max = 100;
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, &g), 0);
    g.size = 0;
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, &g), -EINVAL);
    CHECK_EQ(easempe_sizeof("remote_grid"), sizeof(easempe_remote_grid));
    /* A client that stopped: its keys aren't pressed */
    easempe_surface_store(&s->header.client_state, EASEMPE_SURFACE_STOPPED);
    frame(e, 1000000, 1, 50, 50);
    easempe_sync(e);
    CHECK_EQ(s->ring.head, 0);
    easempe_destroy(e);
    munmap(s, sizeof *s);
}

/* ---- The latency: a fed frame to the client's wake --------------------------------------- */

#define ROUNDS 400

typedef struct {
    easempe_surface *s;
    uint64_t woke[ROUNDS];
    int n;
} waiter;

static void *wait_loop(void *arg)
{
    waiter *w = arg;
    while (w->n < ROUNDS) {
        int r = easempe_surface_wait(w->s, 2000);
        uint64_t now = easempe_surface_now_ns();
        if (r <= 0)
            break;
        easempe_surface_event evs[8];
        int got = pop(w->s, evs, 8);
        for (int i = 0; i < got && w->n < ROUNDS; i++)
            w->woke[w->n++] = now - evs[i].time_ns;  /* from the frame's (evdev) time */
    }
    return NULL;
}

static int cmp_u64(const void *a, const void *b)
{
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return x < y ? -1 : x > y;
}

static void test_latency(void)
{
    easempe_surface *s = client();
    easempe *e = engine();
    easempe_remote_grid g;
    easempe_remote_grid_init(&g);
    easempe_set_remote_grid(e, s, sizeof *s, &g);
    CHECK_EQ(easempe_start(e), 0);
    static waiter w;
    w.s = s;
    w.n = 0;
    pthread_t th;
    pthread_create(&th, NULL, wait_loop, &w);
    for (int i = 0; i < ROUNDS; i++) {
        /* the client asleep before the frame comes */
        for (int spin = 0; spin < 2000 && !easempe_surface_load(&s->ring.waiting); spin++)
            usleep(50);
        usleep(200);
        easempe_surface_heartbeat(&s->header.client_heartbeat_ms);
        uint64_t t = easempe_surface_now_ns() / 1000u;
        if (i % 2 == 0)
            frame(e, t, 100 + i, 50 + (i % 16) * 100, 50);
        else
            frame(e, t, -1, 0, 0);
    }
    pthread_join(th, NULL);
    CHECK_EQ(w.n, ROUNDS);
    easempe_stats stats;
    easempe_get_stats(e, &stats);
    qsort(w.woke, (size_t)w.n, sizeof w.woke[0], cmp_u64);
    if (w.n > 0)
        printf("remote grid latency (a fed frame to the client's wake, %d frames, engine thread %s): "
               "median %.1f us, p90 %.1f us, p99 %.1f us, max %.1f us\n",
               w.n, stats.realtime ? "SCHED_FIFO" : "SCHED_OTHER", w.woke[w.n / 2] / 1000.0,
               w.woke[w.n * 9 / 10] / 1000.0, w.woke[w.n * 99 / 100] / 1000.0, w.woke[w.n - 1] / 1000.0);
    if (w.n > 0)
        CHECK(w.woke[w.n / 2] < 1000000u);  /* the median well under 1 ms */
    easempe_stop(e);
    easempe_destroy(e);
    munmap(s, sizeof *s);
}

static easempe_surface_event post_event(int kind, int x, int32_t value, uint16_t flags, uint64_t time_ns)
{
    easempe_surface_event ev;
    memset(&ev, 0, sizeof ev);
    ev.kind = (uint8_t)kind;
    ev.touch = 3;
    ev.x = (uint8_t)x;
    ev.value = value;
    ev.flags = flags;
    ev.time_ns = time_ns;
    return ev;
}

/* The host's events for the other parts (buttons, knobs, rings) posted to the engine: in order
 * with the touches, the held buttons and ring keys written before, released with the grid; the
 * device's touches outside the grid rect come as samples without the GRID flag */
static void test_post(void)
{
    easempe_surface *s = client();
    easempe *e = engine();
    easempe_transform t;  /* the grid: the right half of a 1600 x 800 screen */
    easempe_transform_init(&t);
    t.screen_width = 1600;
    t.screen_height = 800;
    t.grid_x = 800;
    t.grid_width = 800;
    t.grid_height = 800;
    easempe_set_transform(e, &t);
    easempe_set_device_input(e, 1);
    easempe_set_sampling(e, 1);
    easempe_remote_grid g;
    easempe_remote_grid_init(&g);
    g.cols = g.rows = 8;
    easempe_surface_event p = post_event(EASEMPE_EV_BUTTON, 0, 1, 0, 1);
    CHECK_EQ(easempe_remote_grid_post(e, &p), 0);  /* no grid yet: dropped */
    easempe_sync(e);
    CHECK_EQ(s->ring.head, 0);
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, &g), 0);

    frame(e, 20000000, 9, 850, 50);  /* key (0, 0) */
    p = post_event(EASEMPE_EV_BUTTON, 0, 1, 0, 111);
    CHECK_EQ(easempe_remote_grid_post(e, &p), 0);
    p = post_event(EASEMPE_EV_ENC_KEY, 1, 1, 0, 222);
    CHECK_EQ(easempe_remote_grid_post(e, &p), 0);
    p = post_event(EASEMPE_EV_KNOB, 2, -3, EASEMPE_EV_F_FINE, 333);
    CHECK_EQ(easempe_remote_grid_post(e, &p), 0);
    p = post_event(EASEMPE_EV_ENC, 3, 40, 0, 444);
    CHECK_EQ(easempe_remote_grid_post(e, &p), 0);
    p = post_event(EASEMPE_EV_BUTTON, 2, 1, 0, 555);
    CHECK_EQ(easempe_remote_grid_post(e, &p), 0);
    frame(e, 20100000, -1, 0, 0);
    easempe_sync(e);
    CHECK_EQ(easempe_surface_buttons_held_mask(s), 5);
    CHECK_EQ(s->held.ring_keys, 2);
    easempe_surface_event evs[16];
    int n = pop(s, evs, 16);
    CHECK_EQ(n, 7);
    int want[7][3] = {{EASEMPE_EV_KEY, 0, 1}, {EASEMPE_EV_BUTTON, 0, 1}, {EASEMPE_EV_ENC_KEY, 1, 1},
                      {EASEMPE_EV_KNOB, 2, -3}, {EASEMPE_EV_ENC, 3, 40}, {EASEMPE_EV_BUTTON, 2, 1},
                      {EASEMPE_EV_KEY, 0, 0}};
    for (int i = 0; i < n && i < 7; i++) {
        CHECK_EQ(evs[i].kind, want[i][0]);
        CHECK_EQ(evs[i].x, want[i][1]);
        CHECK_EQ(evs[i].value, want[i][2]);
    }
    CHECK_EQ(evs[1].time_ns, 111);
    CHECK_EQ(evs[1].touch, 3);
    CHECK_EQ(evs[3].flags, EASEMPE_EV_F_FINE);

    /* the button up: its mask bit first */
    p = post_event(EASEMPE_EV_BUTTON, 0, 0, 0, 666);
    easempe_remote_grid_post(e, &p);
    easempe_sync(e);
    CHECK_EQ(easempe_surface_buttons_held_mask(s), 4);
    CHECK_EQ(pop(s, evs, 16), 1);

    /* a touch on the left half (outside the grid rect): a sample without GRID, no key */
    easempe_sample smp[16];
    easempe_read_samples(e, smp, 16);  /* the ones before */
    frame(e, 21000000, 10, 400, 400);
    frame(e, 21010000, -2, 420, 400);
    frame(e, 21020000, -1, 0, 0);
    frame(e, 21100000, 11, 1200, 400);  /* and one on the grid */
    frame(e, 21110000, -1, 0, 0);
    easempe_sync(e);
    size_t ns = easempe_read_samples(e, smp, 16);
    CHECK_EQ(ns, 5);
    for (size_t i = 0; i < ns; i++) {
        int on_grid = smp[i].id == 11;
        CHECK_EQ((smp[i].flags & EASEMPE_SAMPLE_GRID) != 0, on_grid);
        CHECK((smp[i].flags & EASEMPE_SAMPLE_POSITION) || smp[i].kind == EASEMPE_UP);
    }
    CHECK(smp[0].x < 0);
    CHECK_EQ(pop(s, evs, 16), 2);  /* the grid touch's key down and up only */

    /* the release: the ring key and the button count (EV_RESET), their held words cleared */
    easempe_remote_grid_release(e);
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 1);
    CHECK_EQ(evs[0].kind, EASEMPE_EV_RESET);
    CHECK_EQ(easempe_surface_buttons_held_mask(s), 0);
    CHECK_EQ(s->held.ring_keys, 0);
    easempe_remote_grid_release(e);  /* nothing held: no RESET */
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 0);

    /* the arguments */
    CHECK_EQ(easempe_remote_grid_post(e, NULL), -EINVAL);
    int bad[][3] = {{EASEMPE_EV_KEY, 32, 1}, {EASEMPE_EV_KEY, 0, 2}, {EASEMPE_EV_KEY_MOVE, 0, 0}, {EASEMPE_EV_RESET, 0, 0},
                    {EASEMPE_EV_NONE, 0, 0}, {EASEMPE_EV_BUTTON, 8, 1}, {EASEMPE_EV_BUTTON, 0, 2},
                    {EASEMPE_EV_KNOB, 8, 1}, {EASEMPE_EV_ENC, 4, 1}, {EASEMPE_EV_ENC_KEY, 4, 1},
                    {EASEMPE_EV_ENC_KEY, 0, -1}, {99, 0, 0}};
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        p = post_event(bad[i][0], bad[i][1], bad[i][2], 0, 1);
        CHECK_EQ(easempe_remote_grid_post(e, &p), -EINVAL);
    }

    /* the grid's end releases the posted ones too */
    p = post_event(EASEMPE_EV_BUTTON, 1, 1, 0, 777);
    easempe_remote_grid_post(e, &p);
    easempe_set_remote_grid(e, NULL, 0, NULL);
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 2);
    CHECK_EQ(evs[1].kind, EASEMPE_EV_RESET);
    CHECK_EQ(easempe_surface_buttons_held_mask(s), 0);
    easempe_destroy(e);
    munmap(s, sizeof *s);
}

/* (2.3) Keys posted without a finger: one more holder of the key besides the fingers (down for
 * the first holder, up for the last, EV_NO_TOUCH), the held block before each event, a post
 * twice once, released with the grid */
static void test_post_key(void)
{
    easempe_surface *s = client();
    easempe *e = engine();  /* the grid rect is the whole 1600 x 800 screen */
    easempe_remote_grid g;
    easempe_remote_grid_init(&g);  /* 16 x 8: a key is 100 x 100 */
    CHECK_EQ(easempe_set_remote_grid(e, s, sizeof *s, &g), 0);
    easempe_surface_event p = post_event(EASEMPE_EV_KEY, 2, 1, 0, 1000);
    p.y = 3;
    p.touch = EASEMPE_EV_NO_TOUCH;
    CHECK_EQ(easempe_remote_grid_post(e, &p), 0);
    CHECK_EQ(easempe_remote_grid_post(e, &p), 0);  /* held by the post already: nothing */
    easempe_sync(e);
    easempe_surface_event evs[16];
    CHECK_EQ(pop(s, evs, 16), 1);
    CHECK_EQ(evs[0].kind, EASEMPE_EV_KEY);
    CHECK_EQ(evs[0].x, 2);
    CHECK_EQ(evs[0].y, 3);
    CHECK_EQ(evs[0].value, 1);
    CHECK_EQ(evs[0].touch, EASEMPE_EV_NO_TOUCH);
    CHECK_EQ(evs[0].flags, 0);
    CHECK_EQ(evs[0].time_ns, 1000);
    CHECK_EQ(s->held.key[3], 1u << 2);

    /* a finger on the same key: no event; the post lets go: the finger still holds it */
    frame(e, 30000000, 20, 250, 350);
    p.value = 0;
    p.time_ns = 2000;
    easempe_remote_grid_post(e, &p);
    easempe_remote_grid_post(e, &p);  /* not held by a post: nothing */
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 0);
    CHECK_EQ(s->held.key[3], 1u << 2);
    /* the post again, the finger lifts: still held; the post lets go: up */
    p.value = 1;
    easempe_remote_grid_post(e, &p);
    frame(e, 30010000, -1, 0, 0);
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 0);
    CHECK_EQ(s->held.key[3], 1u << 2);
    p.value = 0;
    p.time_ns = 3000;
    easempe_remote_grid_post(e, &p);
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 1);
    CHECK_EQ(evs[0].value, 0);
    CHECK_EQ(evs[0].touch, EASEMPE_EV_NO_TOUCH);
    CHECK_EQ(evs[0].time_ns, 3000);
    CHECK_EQ(s->held.key[3], 0);

    /* outside the grid shown (16 x 8): dropped */
    p = post_event(EASEMPE_EV_KEY, 20, 1, 0, 4000);
    easempe_remote_grid_post(e, &p);
    p.x = 1;
    p.y = 9;
    easempe_remote_grid_post(e, &p);
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 0);

    /* the release forgets the posted key: a post up after it changes nothing */
    p = post_event(EASEMPE_EV_KEY, 0, 1, 0, 5000);
    easempe_remote_grid_post(e, &p);
    easempe_remote_grid_release(e);
    p.value = 0;
    easempe_remote_grid_post(e, &p);
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 2);
    CHECK_EQ(evs[1].kind, EASEMPE_EV_RESET);
    CHECK_EQ(s->held.key[0], 0);

    /* the grid's end too */
    p.value = 1;
    easempe_remote_grid_post(e, &p);
    easempe_set_remote_grid(e, NULL, 0, NULL);
    easempe_sync(e);
    CHECK_EQ(pop(s, evs, 16), 2);
    CHECK_EQ(evs[1].kind, EASEMPE_EV_RESET);
    CHECK_EQ(s->held.key[0], 0);
    easempe_destroy(e);
    munmap(s, sizeof *s);
}

int main(void)
{
    test_device_keys();
    test_post();
    test_post_key();
    test_arguments();
    test_latency();
    printf("%d checks, %d failures\n", checks, failures);
    return failures ? 1 : 0;
}
