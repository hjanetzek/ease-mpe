/* The JACK test: runs only if a JACK server is reachable (exit 77, "skipped", otherwise; it
 * never starts one). An engine with its own client name plays a replay in real time into a
 * reader client; the events must all arrive, in order, at frames that follow their evdev
 * timestamps (CLOCK_MONOTONIC; JACK's clock is jack2's CLOCK_MONOTONIC_RAW: the engine's measured
 * offset must match the test's own) with a constant latency of one period. Before that, without a server (a
 * JACK_DEFAULT_SERVER / PIPEWIRE_REMOTE nobody runs), the engine must say why it has no client; with one, two
 * engines of one base name get "<base>" and "<base>-2", and with every name taken the engine
 * says so and its watcher takes the first name that comes free.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define _GNU_SOURCE
#include <jack/jack.h>
#include <jack/metadata.h>
#include <jack/midiport.h>
#include <linux/input.h>
#include <errno.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "easempe.h"

#define MAX_EVENTS 4096
#define STEPS 60
#define CONFIG 23

typedef struct got {
    jack_nframes_t frame;
    uint8_t data[3];
    uint32_t len;
} got;

static jack_client_t *reader;
static jack_port_t *in_port;
static got events[MAX_EVENTS];
static _Atomic int nevents;
static _Atomic jack_nframes_t period;
static _Atomic int xruns;

static int on_xrun(void *arg)
{
    (void)arg;
    atomic_fetch_add(&xruns, 1);
    return 0;
}

static int process(jack_nframes_t nframes, void *arg)
{
    (void)arg;
    atomic_store(&period, nframes);
    void *buf = jack_port_get_buffer(in_port, nframes);
    jack_nframes_t start = jack_last_frame_time(reader);
    uint32_t n = jack_midi_get_event_count(buf);
    for (uint32_t i = 0; i < n; i++) {
        jack_midi_event_t ev;
        int k = atomic_load(&nevents);
        if (jack_midi_event_get(&ev, buf, i) != 0 || k >= MAX_EVENTS)
            continue;
        events[k].frame = start + ev.time;
        events[k].len = ev.size > 3 ? 3 : (uint32_t)ev.size;
        memcpy(events[k].data, ev.buffer, events[k].len);
        atomic_store(&nevents, k + 1);
    }
    return 0;
}

static uint64_t now_us(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u;
}

static uint64_t ts_ns(const struct timespec *ts)
{
    return (uint64_t)ts->tv_sec * 1000000000u + (uint64_t)ts->tv_nsec;
}

/* jack_get_time() - CLOCK_MONOTONIC (jack2's clock is CLOCK_MONOTONIC_RAW): the narrowest of
 * many back-to-back reads; *window_ns its read window */
static int64_t jack_offset_us(uint32_t *window_ns)
{
    int64_t best = 0;
    uint64_t best_w = UINT64_MAX;
    for (int i = 0; i < 2000; i++) {
        struct timespec a, b;
        clock_gettime(CLOCK_MONOTONIC, &a);
        jack_time_t jt = jack_get_time();
        clock_gettime(CLOCK_MONOTONIC, &b);
        uint64_t na = ts_ns(&a), w = ts_ns(&b) - na;
        if (w < best_w) {
            best_w = w;
            best = (int64_t)(jt - (na + w / 2) / 1000u);
        }
    }
    *window_ns = (uint32_t)best_w;
    return best;
}

/* CLOCK_MONOTONIC_RAW - CLOCK_MONOTONIC, for the report */
static int64_t raw_offset_us(void)
{
    struct timespec a, r, b;
    clock_gettime(CLOCK_MONOTONIC, &a);
    clock_gettime(CLOCK_MONOTONIC_RAW, &r);
    clock_gettime(CLOCK_MONOTONIC, &b);
    return (int64_t)(ts_ns(&r) / 1000u) - (int64_t)((ts_ns(&a) + (ts_ns(&b) - ts_ns(&a)) / 2) / 1000u);
}

static int failures;
#define CHECK(cond) do { if (!(cond)) { failures++; fprintf(stderr, "%s:%d: CHECK(%s) failed\n", __FILE__, \
    __LINE__, #cond); } } while (0)

static void feed_frame(easempe *e, uint64_t t, int32_t x)
{
    easempe_input_event ev[2] = {
        {(int64_t)(t / 1000000), (int64_t)(t % 1000000), EV_ABS, ABS_MT_POSITION_X, x},
        {(int64_t)(t / 1000000), (int64_t)(t % 1000000), EV_SYN, SYN_REPORT, 0},
    };
    easempe_feed_events(e, ev, 2);
}

static void wait_active(easempe *e, easempe_stats *st, int ms)
{
    for (int waited = 0; waited < ms; waited += 20) {
        easempe_get_stats(e, st);
        if (st->jack_active)
            return;
        usleep(20000);
    }
}

/* Without a server: no client, the reason in the stats, the engine runs on */
static void test_no_server(void)
{
    char server[64], text[160];
    snprintf(server, sizeof server, "ease-mpe-test-none-%d", (int)getpid());
    setenv("JACK_DEFAULT_SERVER", server, 1);  /* jack2 */
    setenv("PIPEWIRE_REMOTE", server, 1);      /* PipeWire's JACK ignores JACK_DEFAULT_SERVER */
    easempe_config c;
    easempe_config_init(&c);
    c.jack = 1;
    c.jack_retry_ms = 100;
    easempe *e = easempe_create(&c);
    CHECK(easempe_start(e) == 0);
    easempe_stats st;
    easempe_get_stats(e, &st);
    easempe_jack_error_text(st.jack_error, st.jack_status, text, sizeof text);
    printf("without a server: active %d, error %d (%s)\n", st.jack_active, st.jack_error, text);
    CHECK(!st.jack_active && st.jack_error != 0 && text[0] != 0);
    usleep(300000);  /* the watcher tries again, in vain */
    easempe_get_stats(e, &st);
    CHECK(st.running && !st.jack_active && st.jack_error != 0);
    easempe_touch(e, EASEMPE_DOWN, 1, 0.1, 0.1, -1, -1);
    easempe_sync(e);
    easempe_destroy(e);
    unsetenv("JACK_DEFAULT_SERVER");
    unsetenv("PIPEWIRE_REMOTE");
}

/* Every name taken: -EBUSY, then the watcher takes the first name that comes free */
static void test_names_taken(void)
{
    char suffix[48], base[64], name[80], text[160];
    jack_client_t *holders[9];
    snprintf(suffix, sizeof suffix, "test-taken-%d", (int)getpid());
    snprintf(base, sizeof base, "ease-mpe-%s", suffix);
    for (int n = 1; n <= 9; n++) {
        if (n == 1)
            snprintf(name, sizeof name, "%s", base);
        else
            snprintf(name, sizeof name, "%s-%d", base, n);
        jack_status_t status;
        holders[n - 1] = jack_client_open(name, JackNoStartServer | JackUseExactName, &status);
        CHECK(holders[n - 1] != NULL);
    }
    easempe_config c;
    easempe_config_init(&c);
    c.jack = 1;
    c.jack_suffix = suffix;
    c.jack_retry_ms = 100;
    easempe *e = easempe_create(&c);
    CHECK(easempe_start(e) == 0);
    easempe_stats st;
    easempe_get_stats(e, &st);
    easempe_jack_error_text(st.jack_error, st.jack_status, text, sizeof text);
    printf("every name taken: active %d, error %d (%s)\n", st.jack_active, st.jack_error, text);
    CHECK(!st.jack_active && st.jack_error == -EBUSY);
    if (holders[4] != NULL)
        jack_client_close(holders[4]);
    holders[4] = NULL;
    wait_active(e, &st, 3000);
    snprintf(name, sizeof name, "%s-5", base);
    printf("after %s came free: active %d, client %s, error %d\n", name, st.jack_active, st.jack_client, st.jack_error);
    CHECK(st.jack_active && strcmp(st.jack_client, name) == 0 && st.jack_error == 0);
    easempe_destroy(e);
    for (int i = 0; i < 9; i++)
        if (holders[i] != NULL)
            jack_client_close(holders[i]);
}

int main(void)
{
    test_no_server();
    char name[64], suffix[48];
    snprintf(name, sizeof name, "ease-mpe-test-reader-%d", (int)getpid());
    snprintf(suffix, sizeof suffix, "test-%d", (int)getpid());
    jack_status_t status;
    reader = jack_client_open(name, JackNoStartServer | JackUseExactName, &status);
    if (reader == NULL) {
        printf("no JACK server reachable: skipped\n");
        return 77;
    }
    in_port = jack_port_register(reader, "in", JACK_DEFAULT_MIDI_TYPE, JackPortIsInput, 0);
    jack_set_process_callback(reader, process, NULL);
    jack_set_xrun_callback(reader, on_xrun, NULL);
    jack_activate(reader);
    test_names_taken();

    /* The engine: a 12 x 6 chromatic grid, linear glide (in_tune 0), two members */
    static easempe_cell cells[72];
    static double notes[6 * 41];
    easempe_table t;
    memset(&t, 0, sizeof t);
    t.size = sizeof t;
    t.columns = 12;
    t.rows = 6;
    t.key_min = -14;
    t.key_count = 41;
    t.period_keys = 1;
    t.period = 1;
    for (int r = 0; r < 6; r++) {
        for (int i = 0; i < 41; i++)
            notes[r * 41 + i] = 48 + t.key_min + i + 5 * r;
        for (int c = 0; c < 12; c++)
            cells[r * 12 + c] = (easempe_cell){48 + c + 5 * r, 1, 0};
    }
    t.cells = cells;
    t.row_notes = notes;
    easempe_settings *s = &t.settings;
    s->size = sizeof *s;
    s->mode = EASEMPE_MODE_MPE;
    s->master = 0;
    s->members[0] = 1;
    s->members[1] = 2;
    s->member_count = 2;
    s->mcm_size = 2;
    s->send_config = 1;
    s->bend_range = 48;
    s->master_bend_range = 2;
    s->channel_bend_range = 2;
    s->velocity = 100;
    s->snap = 1;
    s->in_tune = 0;
    s->y_mode = EASEMPE_Y_DRAG;
    s->y_drag_range = 1;

    easempe_config c;
    easempe_config_init(&c);
    c.jack = 1;
    c.jack_suffix = suffix;
    easempe *e = easempe_create(&c);
    easempe *e2 = easempe_create(&c);
    CHECK(easempe_start(e) == 0);
    CHECK(easempe_start(e2) == 0);
    easempe_stats st, st2;
    easempe_get_stats(e, &st);
    easempe_get_stats(e2, &st2);
    printf("clients: %s, %s; realtime thread: %d\n", st.jack_client, st2.jack_client, st.realtime);
    char expect[96];
    snprintf(expect, sizeof expect, "ease-mpe-%s", suffix);
    CHECK(st.jack_active && strcmp(st.jack_client, expect) == 0);
    CHECK(st.jack_sched_policy >= 0);  /* the process thread's scheduling is known */
    snprintf(expect, sizeof expect, "ease-mpe-%s-2", suffix);
    CHECK(st2.jack_active && strcmp(st2.jack_client, expect) == 0);
    easempe_destroy(e2);

    char port[128], dest[128];
    snprintf(port, sizeof port, "ease-mpe-%s:" EASEMPE_JACK_PORT, suffix);
    snprintf(dest, sizeof dest, "%s:in", name);
    CHECK(easempe_connect(e, dest) == 0);
    jack_port_t *ours = jack_port_by_name(reader, port);
    CHECK(ours != NULL);
    if (ours != NULL) {
        char *value = NULL, *type = NULL;
        if (jack_get_property(jack_port_uuid(ours), JACK_METADATA_PRETTY_NAME, &value, &type) == 0) {
            printf("pretty name: %s\n", value);
            CHECK(strcmp(value, EASEMPE_JACK_PRETTY_NAME) == 0);
            jack_free(value);
            jack_free(type);
        } else {
            printf("pretty name: not supported by this server\n");
        }
    }
    usleep(100000);  /* the connection settles */

    easempe_device_info d;
    memset(&d, 0, sizeof d);
    d.x_max = 7200;
    d.y_max = 11520;
    d.slots = 10;
    CHECK(easempe_set_device_info(e, &d) == 0);
    CHECK(easempe_set_table(e, &t) == 0);
    easempe_enable(e, 1);
    easempe_send_config(e);
    easempe_sync(e);

    /* A finger at cell (0, 0), then a glide of 20 units (1/30 cell) per 10 ms frame; each
     * frame's JACK frame as JACK maps it then (its clock estimate drifts over the replay) */
    uint32_t window;
    int64_t offset = jack_offset_us(&window);
    uint64_t times[STEPS + 1];
    jack_nframes_t frames[STEPS + 1];
    int xruns0 = atomic_load(&xruns);
    uint64_t t0 = now_us();
    easempe_input_event down[5] = {
        {(int64_t)(t0 / 1000000), (int64_t)(t0 % 1000000), EV_ABS, ABS_MT_SLOT, 0},
        {(int64_t)(t0 / 1000000), (int64_t)(t0 % 1000000), EV_ABS, ABS_MT_TRACKING_ID, 1},
        {(int64_t)(t0 / 1000000), (int64_t)(t0 % 1000000), EV_ABS, ABS_MT_POSITION_X, 300},
        {(int64_t)(t0 / 1000000), (int64_t)(t0 % 1000000), EV_ABS, ABS_MT_POSITION_Y, 10560},
        {(int64_t)(t0 / 1000000), (int64_t)(t0 % 1000000), EV_SYN, SYN_REPORT, 0},
    };
    times[0] = t0;
    easempe_feed_events(e, down, 5);
    for (int i = 1; i <= STEPS; i++) {
        usleep(10000);
        times[i] = now_us();
        feed_frame(e, times[i], 300 + 20 * i);
        frames[i] = jack_time_to_frames(reader, (jack_time_t)((int64_t)times[i] + offset));
    }
    easempe_sync(e);
    easempe_stop(e);  /* releases: the Note Off, then the bend's rest value */
    usleep(200000);
    easempe_get_stats(e, &st);

    int64_t offset_after = jack_offset_us(&window);
    printf("clocks: jack_get_time() - CLOCK_MONOTONIC %lld us before the replay, %lld us after (read window %u "
           "ns), the engine's %lld us (window %u ns); CLOCK_MONOTONIC_RAW - CLOCK_MONOTONIC %lld us\n",
           (long long)offset, (long long)offset_after, window, (long long)st.jack_clock_offset_us,
           st.jack_clock_window_ns, (long long)raw_offset_us());
    /* the engine measured the same offset (its last window ended a little earlier: the clocks
     * drift apart by tens of ppm) */
    CHECK(st.jack_clock_window_ns > 0);
    CHECK(llabs(st.jack_clock_offset_us - offset_after) <= 100);

    int n = atomic_load(&nevents);
    jack_nframes_t nframes = atomic_load(&period);
    printf("received %d events (sent %llu), period %u frames, rate %u, late %llu, off-clock %llu, "
           "dropped %llu, xruns %d\n", n, (unsigned long long)st.midi_sent, nframes, jack_get_sample_rate(reader),
           (unsigned long long)st.jack_late, (unsigned long long)st.jack_clock,
           (unsigned long long)st.jack_dropped, atomic_load(&xruns) - xruns0);
    CHECK((uint64_t)n == st.midi_sent);
    CHECK(st.jack_dropped == 0);
    /* in order */
    int ordered = 1;
    for (int i = 1; i < n; i++)
        ordered &= (int32_t)(events[i].frame - events[i - 1].frame) >= 0;
    CHECK(ordered);
    /* the configuration (the MCM: 5 CCs, 3 bend ranges: 6 each), the note's 4 messages, the bends, Note Off, rest bend */
    CHECK(n == CONFIG + 4 + STEPS + 2);
    if (n == CONFIG + 4 + STEPS + 2) {
        CHECK(events[CONFIG + 3].data[0] == 0x91);
        /* latency: each bend at its timestamp's frame plus one period */
        int exact = 0, worst = 0;
        for (int i = 1; i <= STEPS; i++) {
            got *g = &events[CONFIG + 3 + i];
            CHECK((g->data[0] & 0xF0) == 0xE0);
            int lat = (int)(int32_t)(g->frame - frames[i]);
            int dev = abs(lat - (int)nframes);
            exact += dev <= 1;
            worst = dev > worst ? dev : worst;
        }
        printf("bends at exactly one period latency (±1 frame): %d of %d; worst deviation %d frames\n",
               exact, STEPS, worst);
        CHECK(worst <= (int)nframes);
        /* the spacing follows the 10 ms frames */
        double rate = jack_get_sample_rate(reader);
        for (int i = 2; i <= STEPS; i++) {
            double dt = (double)(int32_t)(events[CONFIG + 3 + i].frame - events[CONFIG + 3 + i - 1].frame) / rate;
            double want = (double)(times[i] - times[i - 1]) / 1e6;
            CHECK(dt > want - (double)nframes / rate - 0.002 && dt < want + (double)nframes / rate + 0.002);
        }
    }
    easempe_destroy(e);
    jack_client_close(reader);
    printf("%s\n", failures ? "FAILED" : "ok");
    return failures ? 1 : 0;
}
