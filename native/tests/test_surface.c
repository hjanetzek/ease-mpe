/* The remote surfaces' shared memory (easempe_surface.h): the layout, the sequence locks and the
 * event ring (also between two threads), the file's creation, claim and presence; version 1.1's
 * controls, held buttons and display (its double buffer between two threads).
 *
 * The waking: a client asleep in easempe_surface_wait woken by a push (its latency printed),
 * the timeout, and across a fork.
 *
 *   test_surface                 the tests (meson test)
 *   test_surface --offsets       "name offset size" lines, for the Python mirror's test
 *   test_surface --client PATH N a client for the Python host's test: makes the file, writes its
 *                                blocks (also the controls and a display frame), prints the first
 *                                N events it takes ("kind x y value flags"), then removes the
 *                                file (5 s at most)
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "easempe_surface.h"

static int checks, failures;

#define CHECK(cond) do { checks++; if (!(cond)) { failures++; \
    fprintf(stderr, "%s:%d: %s: CHECK(%s) failed\n", __FILE__, __LINE__, __func__, #cond); } } while (0)
#define CHECK_EQ(a, b) do { long long _a = (long long)(a), _b = (long long)(b); checks++; if (_a != _b) { \
    failures++; fprintf(stderr, "%s:%d: %s: %s == %lld, expected %lld\n", __FILE__, __LINE__, __func__, \
    #a, _a, _b); } } while (0)

/* ---- The layout (also asserted in the header, on every target by tests/test_surface_shm.py) */

#define FIELD(type, member) printf("%s.%s %zu %zu\n", #type, #member, offsetof(type, member), \
                                   sizeof(((type *)0)->member))
#define SIZE(type) printf("%s %zu %zu\n", #type, (size_t)0, sizeof(type))

static void print_offsets(void)
{
    SIZE(easempe_surface);
    SIZE(easempe_surface_header);
    SIZE(easempe_surface_block);
    SIZE(easempe_surface_grid);
    SIZE(easempe_surface_arc);
    SIZE(easempe_surface_group);
    SIZE(easempe_surface_labels);
    SIZE(easempe_surface_held);
    SIZE(easempe_surface_ring);
    SIZE(easempe_surface_event);
    SIZE(easempe_surface_controls);
    SIZE(easempe_surface_buttons_held);
    SIZE(easempe_surface_display_buffer);
    SIZE(easempe_surface_display);
    FIELD(easempe_surface, header);
    FIELD(easempe_surface, grid);
    FIELD(easempe_surface, arc);
    FIELD(easempe_surface, labels);
    FIELD(easempe_surface, held);
    FIELD(easempe_surface, ring);
    FIELD(easempe_surface, events);
    FIELD(easempe_surface, controls);
    FIELD(easempe_surface, buttons_held);
    FIELD(easempe_surface, display);
    FIELD(easempe_surface, display_data);
    FIELD(easempe_surface_header, magic);
    FIELD(easempe_surface_header, version_major);
    FIELD(easempe_surface_header, version_minor);
    FIELD(easempe_surface_header, size);
    FIELD(easempe_surface_header, features);
    FIELD(easempe_surface_header, client_pid);
    FIELD(easempe_surface_header, client_id);
    FIELD(easempe_surface_header, instance);
    FIELD(easempe_surface_header, client_heartbeat_ms);
    FIELD(easempe_surface_header, client_state);
    FIELD(easempe_surface_header, grid_wanted_cols);
    FIELD(easempe_surface_header, grid_wanted_rows);
    FIELD(easempe_surface_header, arc_wanted_rings);
    FIELD(easempe_surface_header, events_wanted);
    FIELD(easempe_surface_header, client_name);
    FIELD(easempe_surface_header, client_title);
    FIELD(easempe_surface_header, host_pid);
    FIELD(easempe_surface_header, host_id);
    FIELD(easempe_surface_header, host_heartbeat_ms);
    FIELD(easempe_surface_header, host_flags);
    FIELD(easempe_surface_header, grid_request_cols);
    FIELD(easempe_surface_header, grid_request_rows);
    FIELD(easempe_surface_header, arc_request_rings);
    FIELD(easempe_surface_header, host_name);
    FIELD(easempe_surface_block, magic);
    FIELD(easempe_surface_block, size);
    FIELD(easempe_surface_block, seq);
    FIELD(easempe_surface_grid, cols);
    FIELD(easempe_surface_grid, rows);
    FIELD(easempe_surface_grid, intensity);
    FIELD(easempe_surface_grid, flags);
    FIELD(easempe_surface_grid, level);
    FIELD(easempe_surface_arc, rings);
    FIELD(easempe_surface_arc, intensity);
    FIELD(easempe_surface_arc, flags);
    FIELD(easempe_surface_arc, level);
    FIELD(easempe_surface_arc, dot);
    FIELD(easempe_surface_group, x1);
    FIELD(easempe_surface_group, y1);
    FIELD(easempe_surface_group, x2);
    FIELD(easempe_surface_group, y2);
    FIELD(easempe_surface_group, style);
    FIELD(easempe_surface_group, name);
    FIELD(easempe_surface_labels, cols);
    FIELD(easempe_surface_labels, rows);
    FIELD(easempe_surface_labels, group_count);
    FIELD(easempe_surface_labels, script_kind);
    FIELD(easempe_surface_labels, script);
    FIELD(easempe_surface_labels, title);
    FIELD(easempe_surface_labels, ring);
    FIELD(easempe_surface_labels, group);
    FIELD(easempe_surface_labels, key);
    FIELD(easempe_surface_held, key);
    FIELD(easempe_surface_held, ring_keys);
    FIELD(easempe_surface_ring, magic);
    FIELD(easempe_surface_ring, size);
    FIELD(easempe_surface_ring, capacity);
    FIELD(easempe_surface_ring, slot_size);
    FIELD(easempe_surface_ring, dropped);
    FIELD(easempe_surface_ring, head);
    FIELD(easempe_surface_ring, tail);
    FIELD(easempe_surface_ring, waiting);
    FIELD(easempe_surface_event, time_ns);
    FIELD(easempe_surface_event, kind);
    FIELD(easempe_surface_event, touch);
    FIELD(easempe_surface_event, x);
    FIELD(easempe_surface_event, y);
    FIELD(easempe_surface_event, value);
    FIELD(easempe_surface_event, fx);
    FIELD(easempe_surface_event, fy);
    FIELD(easempe_surface_event, z);
    FIELD(easempe_surface_event, flags);
    FIELD(easempe_surface_controls, h);
    FIELD(easempe_surface_controls, button_count);
    FIELD(easempe_surface_controls, knob_count);
    FIELD(easempe_surface_controls, flags);
    FIELD(easempe_surface_controls, button);
    FIELD(easempe_surface_controls, knob);
    FIELD(easempe_surface_controls, knob_steps);
    FIELD(easempe_surface_controls, button_flags);
    FIELD(easempe_surface_controls, button_led);
    FIELD(easempe_surface_controls, reserved);
    FIELD(easempe_surface_buttons_held, h);
    FIELD(easempe_surface_buttons_held, buttons);
    FIELD(easempe_surface_buttons_held, reserved);
    FIELD(easempe_surface_display_buffer, length);
    FIELD(easempe_surface_display_buffer, generation);
    FIELD(easempe_surface_display_buffer, frame);
    FIELD(easempe_surface_display, h);
    FIELD(easempe_surface_display, format);
    FIELD(easempe_surface_display, width);
    FIELD(easempe_surface_display, height);
    FIELD(easempe_surface_display, flags);
    FIELD(easempe_surface_display, resources);
    FIELD(easempe_surface_display, which);
    FIELD(easempe_surface_display, frame);
    FIELD(easempe_surface_display, buf);
    FIELD(easempe_surface_display, reserved);
}

/* ---- Tests ------------------------------------------------------------------------------- */

static easempe_surface *fresh(void)
{
    easempe_surface *s = calloc(1, sizeof *s);
    easempe_surface_init(s, "test", 3, 77, 1234, EASEMPE_SURFACE_F_GRID | EASEMPE_SURFACE_F_ARC);
    return s;
}

static void test_init(void)
{
    easempe_surface *s = fresh();
    CHECK(easempe_surface_valid(s, sizeof *s));
    CHECK(!easempe_surface_valid(s, sizeof *s - 1));
    CHECK_EQ(s->header.size, 280192);
    CHECK_EQ(s->header.version_minor, 1);
    CHECK_EQ(s->header.instance, 3);
    CHECK_EQ(s->header.client_id, 77);
    CHECK(strcmp(s->header.client_name, "test") == 0);
    CHECK_EQ(s->ring.capacity, EASEMPE_SURFACE_EVENTS);
    CHECK_EQ(s->ring.slot_size, 24);
    CHECK_EQ(s->ring.size, 192 + 24 * EASEMPE_SURFACE_EVENTS);
    CHECK(s->arc.dot[0] < 0);
    CHECK_EQ(s->controls.h.magic, EASEMPE_SURFACE_CONTROLS_MAGIC);
    CHECK_EQ(s->controls.h.size, 256);
    for (int i = 0; i < EASEMPE_SURFACE_BUTTONS; i++)
        CHECK_EQ(s->controls.button_led[i], EASEMPE_SURFACE_NO_LED);
    CHECK_EQ(s->buttons_held.h.magic, EASEMPE_SURFACE_BUTTONS_MAGIC);
    CHECK_EQ(s->buttons_held.h.size, 64);
    CHECK_EQ(s->display.h.magic, EASEMPE_SURFACE_DISPLAY_MAGIC);
    CHECK_EQ(s->display.h.size, 256 + 2 * EASEMPE_SURFACE_DISPLAY_MAX);
    CHECK_EQ(offsetof(easempe_surface, controls), 17472); /* 1.0's layout ends there, unchanged */
    s->header.version_major++;
    CHECK(!easempe_surface_valid(s, sizeof *s));
    s->header.version_major--;
    /* a 1.0 file (17472 bytes) is refused: a 1.1 side needs the 1.1 blocks */
    CHECK(!easempe_surface_valid(s, 17472));
    s->header.size = 17472;
    CHECK(!easempe_surface_valid(s, sizeof *s));
    /* a later minor's larger file is fine */
    s->header.size = (uint32_t)sizeof *s + 4096;
    s->header.version_minor = 2;
    CHECK(easempe_surface_valid(s, sizeof *s + 4096));
    free(s);
}

static void test_presence(void)
{
    uint32_t beat = 0;
    CHECK(!easempe_surface_alive(&beat, 5000));          /* 0: none */
    beat = easempe_surface_beat(5000);
    CHECK(easempe_surface_alive(&beat, 5000 + EASEMPE_SURFACE_LAPSE_MS - 1));
    CHECK(!easempe_surface_alive(&beat, 5000 + EASEMPE_SURFACE_LAPSE_MS));
    CHECK_EQ(easempe_surface_beat(1ull << 32), 1);        /* never 0 */
    beat = easempe_surface_beat(0xffffff00u);             /* across the wrap of the low 32 bits */
    CHECK(easempe_surface_alive(&beat, 0x100000100ull));
    CHECK(!easempe_surface_alive(&beat, 0x100000000ull + EASEMPE_SURFACE_LAPSE_MS));
}

static void test_seqlock(void)
{
    easempe_surface *s = fresh();
    uint8_t lv[EASEMPE_SURFACE_GRID_ROWS][EASEMPE_SURFACE_GRID_COLS];
    memset(lv, 0, sizeof lv);
    CHECK_EQ(easempe_surface_seq(&s->grid.h), 0);
    CHECK_EQ(easempe_surface_update(&s->grid.h, s->grid.level, lv, sizeof lv), 0); /* no change */
    CHECK_EQ(easempe_surface_seq(&s->grid.h), 0);
    lv[2][3] = 15;
    CHECK_EQ(easempe_surface_update(&s->grid.h, s->grid.level, lv, sizeof lv), 1);
    CHECK_EQ(easempe_surface_seq(&s->grid.h), 2);
    uint8_t out[sizeof lv] = {0};
    uint32_t seq = 0;
    CHECK(easempe_surface_read(&s->grid.h, s->grid.level, out, sizeof out, &seq));
    CHECK_EQ(seq, 2);
    CHECK_EQ(out[2 * EASEMPE_SURFACE_GRID_COLS + 3], 15);
    easempe_surface_write_begin(&s->grid.h);              /* a writer in the middle: no copy */
    CHECK(!easempe_surface_read(&s->grid.h, s->grid.level, out, sizeof out, &seq));
    easempe_surface_write_end(&s->grid.h);
    CHECK_EQ(easempe_surface_seq(&s->grid.h), 4);
    free(s);
}

static void test_ring(void)
{
    easempe_surface *s = fresh();
    easempe_surface_event ev = {0}, got = {0};
    CHECK(!easempe_surface_pop(s, &got));
    for (int i = 0; i < EASEMPE_SURFACE_EVENTS; i++) {
        ev.kind = EASEMPE_EV_KEY;
        ev.value = i;
        CHECK(easempe_surface_push(s, &ev));
    }
    CHECK(!easempe_surface_push(s, &ev));                 /* full: dropped and counted */
    CHECK(!easempe_surface_push(s, &ev));
    CHECK_EQ(s->ring.dropped, 2);
    for (int i = 0; i < EASEMPE_SURFACE_EVENTS; i++) {
        CHECK(easempe_surface_pop(s, &got));
        CHECK_EQ(got.value, i);
    }
    CHECK(!easempe_surface_pop(s, &got));
    s->ring.head = s->ring.tail = 0xfffffffeu;            /* the indices wrap */
    for (int i = 0; i < 4; i++) {
        ev.value = 100 + i;
        CHECK(easempe_surface_push(s, &ev));
    }
    for (int i = 0; i < 4; i++) {
        CHECK(easempe_surface_pop(s, &got));
        CHECK_EQ(got.value, 100 + i);
    }
    ev.value = 9;
    easempe_surface_push(s, &ev);
    easempe_surface_flush(s);
    CHECK(!easempe_surface_pop(s, &got));
    free(s);
}

/* two threads: the host pushes 200000 numbered events, the client takes them all in order;
 * the client's grid writes are always seen whole by the host; every refused push is counted */
#define THREAD_EVENTS 200000

static uint32_t host_full; /* the pushes the full ring refused (each one counted in dropped) */

static void *host_thread(void *arg)
{
    easempe_surface *s = arg;
    easempe_surface_event ev;
    memset(&ev, 0, sizeof ev);
    ev.kind = EASEMPE_EV_ENC;
    for (int i = 0; i < THREAD_EVENTS;) {
        ev.value = i;
        ev.time_ns = (uint64_t)i * 3u;
        if (easempe_surface_push(s, &ev))
            i++;
        else {
            host_full++;
            sched_yield();
        }
    }
    return NULL;
}

static int torn;

static void *reader_thread(void *arg)
{
    easempe_surface *s = arg;
    uint8_t out[EASEMPE_SURFACE_GRID_ROWS * EASEMPE_SURFACE_GRID_COLS];
    uint32_t last = 0;
    while (__atomic_load_n(&s->header.client_state, __ATOMIC_ACQUIRE) != EASEMPE_SURFACE_STOPPED) {
        uint32_t seq;
        if (easempe_surface_seq(&s->grid.h) == last)
            continue;
        if (!easempe_surface_read(&s->grid.h, s->grid.level, out, sizeof out, &seq))
            continue;
        last = seq;
        for (size_t i = 1; i < sizeof out; i++)
            if (out[i] != out[0])
                torn++;
    }
    return NULL;
}

static void test_threads(void)
{
    easempe_surface *s = fresh();
    pthread_t host, reader;
    pthread_create(&host, NULL, host_thread, s);
    pthread_create(&reader, NULL, reader_thread, s);
    uint8_t lv[EASEMPE_SURFACE_GRID_ROWS * EASEMPE_SURFACE_GRID_COLS];
    int n = 0, order = 1;
    easempe_surface_event ev;
    for (int frame = 0; n < THREAD_EVENTS; frame++) {
        while (easempe_surface_pop(s, &ev)) {
            if (ev.value != n || ev.time_ns != (uint64_t)n * 3u)
                order = 0;
            n++;
        }
        memset(lv, frame & 15, sizeof lv);
        easempe_surface_update(&s->grid.h, s->grid.level, lv, sizeof lv);
    }
    __atomic_store_n(&s->header.client_state, EASEMPE_SURFACE_STOPPED, __ATOMIC_RELEASE);
    pthread_join(host, NULL);
    pthread_join(reader, NULL);
    CHECK(order);
    CHECK_EQ(n, THREAD_EVENTS);
    CHECK_EQ(s->ring.dropped, host_full);
    CHECK_EQ(torn, 0);
    free(s);
}

/* ---- Version 1.1 ------------------------------------------------------------------------ */

static void test_controls(void)
{
    easempe_surface *s = fresh();
    easempe_surface_controls c, out;
    memset(&c, 0, sizeof c);
    memset(&out, 0x55, sizeof out);
    CHECK(easempe_surface_read_controls(s, &out));
    CHECK_EQ(out.h.seq, 0);
    CHECK_EQ(out.h.magic, EASEMPE_SURFACE_CONTROLS_MAGIC);
    CHECK_EQ(out.button_count, 0);
    CHECK_EQ(out.button_led[7], EASEMPE_SURFACE_NO_LED);
    c.button_count = 3;
    c.knob_count = 3;
    for (int i = 0; i < 3; i++) {
        snprintf(c.button[i], sizeof c.button[i], "K%d", i + 1);
        snprintf(c.knob[i], sizeof c.knob[i], "E%d", i + 1);
    }
    memcpy(c.button[3], "12345678", 8); /* all 8 bytes, no terminator */
    c.knob_steps[1] = 24;
    c.button_flags[0] = EASEMPE_SURFACE_BUTTON_MODIFIER;
    memset(c.button_led, EASEMPE_SURFACE_NO_LED, sizeof c.button_led);
    c.button_led[2] = 9;
    c.h.seq = 1234; /* ignored */
    CHECK_EQ(easempe_surface_set_controls(s, &c), 1);
    CHECK_EQ(easempe_surface_seq(&s->controls.h), 2);
    CHECK_EQ(easempe_surface_set_controls(s, &c), 0); /* no change */
    CHECK_EQ(easempe_surface_seq(&s->controls.h), 2);
    CHECK(easempe_surface_read_controls(s, &out));
    CHECK_EQ(out.h.seq, 2);
    CHECK_EQ(out.button_count, 3);
    CHECK_EQ(out.knob_count, 3);
    CHECK(strcmp(out.button[0], "K1") == 0 && strcmp(out.button[2], "K3") == 0);
    CHECK(strcmp(out.knob[2], "E3") == 0);
    CHECK(memcmp(out.button[3], "12345678", 8) == 0);
    CHECK_EQ(out.knob_steps[0], 0);
    CHECK_EQ(out.knob_steps[1], 24);
    CHECK_EQ(out.button_flags[0], EASEMPE_SURFACE_BUTTON_MODIFIER);
    CHECK_EQ(out.button_flags[1], 0);
    CHECK_EQ(out.button_led[2], 9);
    CHECK_EQ(out.button_led[0], EASEMPE_SURFACE_NO_LED);
    CHECK(memcmp(&out.button_count, &c.button_count, offsetof(easempe_surface_controls, reserved) - 16) == 0);
    easempe_surface_write_begin(&s->controls.h); /* the client in the middle: no copy */
    CHECK(!easempe_surface_read_controls(s, &out));
    easempe_surface_write_end(&s->controls.h);
    free(s);
}

static void test_buttons(void)
{
    easempe_surface *s = fresh();
    easempe_surface_event ev;
    memset(&ev, 0, sizeof ev);
    uint32_t mask = 99;
    CHECK(easempe_surface_read_buttons_held(s, &mask));
    CHECK_EQ(mask, 0);
    CHECK(easempe_surface_push_button(s, 0, 1, 2, 111));
    CHECK(easempe_surface_push_button(s, 2, 1, EASEMPE_EV_NO_TOUCH, 112));
    CHECK(easempe_surface_push_knob(s, 1, -3, 0, 2, 113));
    CHECK(easempe_surface_push_knob(s, 2, 1, 1, 2, 114));
    CHECK(!easempe_surface_push_button(s, EASEMPE_SURFACE_BUTTONS, 1, 0, 0)); /* no such button */
    CHECK(!easempe_surface_push_knob(s, EASEMPE_SURFACE_KNOBS, 1, 0, 0, 0));
    CHECK(easempe_surface_read_buttons_held(s, &mask));
    CHECK_EQ(mask, 0x5);
    CHECK(easempe_surface_pop(s, &ev));
    CHECK(ev.kind == EASEMPE_EV_BUTTON && ev.x == 0 && ev.value == 1 && ev.touch == 2 && ev.time_ns == 111);
    CHECK(easempe_surface_pop(s, &ev));
    CHECK(ev.kind == EASEMPE_EV_BUTTON && ev.x == 2 && ev.value == 1 && ev.touch == EASEMPE_EV_NO_TOUCH);
    CHECK(easempe_surface_pop(s, &ev));
    CHECK(ev.kind == EASEMPE_EV_KNOB && ev.x == 1 && ev.value == -3 && ev.flags == 0);
    CHECK(easempe_surface_pop(s, &ev));
    CHECK(ev.kind == EASEMPE_EV_KNOB && ev.x == 2 && ev.value == 1 && ev.flags == EASEMPE_EV_F_FINE);
    CHECK(!easempe_surface_pop(s, &ev));
    CHECK(easempe_surface_push_button(s, 0, 0, 2, 115));
    CHECK_EQ(easempe_surface_buttons_held_mask(s), 0x4);
    CHECK(easempe_surface_pop(s, &ev));
    CHECK(ev.kind == EASEMPE_EV_BUTTON && ev.x == 0 && ev.value == 0);

    /* a full ring: the event dropped, the mask right */
    for (int i = 0; i < EASEMPE_SURFACE_EVENTS; i++)
        CHECK(easempe_surface_push_knob(s, 0, 1, 0, 0, 0));
    CHECK(!easempe_surface_push_button(s, 5, 1, 0, 0));
    CHECK_EQ(s->ring.dropped, 1);
    CHECK(easempe_surface_read_buttons_held(s, &mask));
    CHECK_EQ(mask, 0x24);
    easempe_surface_flush(s);
    uint32_t seq = easempe_surface_seq(&s->buttons_held.h);
    CHECK(easempe_surface_push_button(s, 5, 1, 0, 0)); /* already held: the block doesn't move */
    CHECK_EQ(easempe_surface_seq(&s->buttons_held.h), seq);

    /* RESET: every button up, the mask cleared first */
    easempe_surface_flush(s);
    CHECK(easempe_surface_push_reset(s, 116));
    CHECK_EQ(easempe_surface_buttons_held_mask(s), 0);
    CHECK(easempe_surface_pop(s, &ev));
    CHECK(ev.kind == EASEMPE_EV_RESET && ev.touch == EASEMPE_EV_NO_TOUCH && ev.time_ns == 116);
    free(s);
}

/* frame k's bytes: its number and length, then words from k (a torn copy mixes two frames) */
static uint32_t frame_length(uint32_t k)
{
    return 8u + (k * 7919u) % (EASEMPE_SURFACE_DISPLAY_MAX - 8u + 1u);
}

static void fill_frame(uint8_t *buf, uint32_t k, uint32_t n)
{
    memcpy(buf, &k, 4);
    memcpy(buf + 4, &n, 4);
    for (uint32_t j = 8; j < n; j++)
        buf[j] = (uint8_t)(k * 131u + j * 7u + (j >> 8));
}

static int frame_ok(const uint8_t *buf, uint32_t k, uint32_t n)
{
    uint32_t k2, n2;
    memcpy(&k2, buf, 4);
    memcpy(&n2, buf + 4, 4);
    if (k2 != k || n2 != n || n != frame_length(k))
        return 0;
    for (uint32_t j = 8; j < n; j++)
        if (buf[j] != (uint8_t)(k * 131u + j * 7u + (j >> 8)))
            return 0;
    return 1;
}

static void test_display(void)
{
    easempe_surface *s = fresh();
    static uint8_t in[EASEMPE_SURFACE_DISPLAY_MAX + 1], out[EASEMPE_SURFACE_DISPLAY_MAX];
    uint32_t n = 0, f = 0;
    CHECK_EQ(easempe_surface_display_frame(s), 0);
    CHECK_EQ(easempe_surface_display_read(s, out, sizeof out, &n, &f), 0); /* nothing yet */

    /* the descriptor */
    CHECK_EQ(easempe_surface_set_display(s, EASEMPE_SURFACE_DISPLAY_NORNS_ND, 128, 64, "/usr/share/norns/resources"), 1);
    CHECK_EQ(easempe_surface_set_display(s, EASEMPE_SURFACE_DISPLAY_NORNS_ND, 128, 64, "/usr/share/norns/resources"), 0);
    easempe_surface_display info;
    memset(&info, 0x55, sizeof info);
    CHECK(easempe_surface_read_display_info(s, &info));
    CHECK_EQ(info.h.seq, 2);
    CHECK(info.format == EASEMPE_SURFACE_DISPLAY_NORNS_ND && info.width == 128 && info.height == 64 && info.flags == 0);
    CHECK(strcmp(info.resources, "/usr/share/norns/resources") == 0);
    char longpath[300];
    memset(longpath, 'a', sizeof longpath - 1);
    longpath[sizeof longpath - 1] = 0;
    CHECK_EQ(easempe_surface_set_display(s, EASEMPE_SURFACE_DISPLAY_GRAY8, 128, 64, longpath), 1);
    CHECK(easempe_surface_read_display_info(s, &info));
    CHECK_EQ(strlen(info.resources), EASEMPE_SURFACE_DISPLAY_PATH - 1); /* cut, still terminated */

    /* frames: into the other buffer each time, which flips, frame counts */
    for (uint32_t k = 1; k <= 5; k++) {
        uint32_t len = frame_length(k);
        fill_frame(in, k, len);
        uint32_t before = s->display.which;
        CHECK(easempe_surface_display_publish(s, in, len));
        CHECK_EQ(s->display.which, before ^ 1u);
        CHECK_EQ(easempe_surface_display_frame(s), k);
        CHECK_EQ(s->display.buf[s->display.which].generation, 2 * ((k + 1) / 2));
        CHECK_EQ(easempe_surface_display_read(s, out, sizeof out, &n, &f), 1);
        CHECK_EQ(f, k);
        CHECK_EQ(n, len);
        CHECK(frame_ok(out, k, n));
    }
    CHECK(!easempe_surface_display_publish(s, in, EASEMPE_SURFACE_DISPLAY_MAX + 1)); /* too long */
    CHECK_EQ(easempe_surface_display_frame(s), 5);
    CHECK(easempe_surface_display_publish(s, in, 0)); /* an empty frame is a frame */
    CHECK_EQ(easempe_surface_display_read(s, out, sizeof out, &n, &f), 1);
    CHECK(n == 0 && f == 6);
    fill_frame(in, 7, 100);
    CHECK(easempe_surface_display_publish(s, in, 100));
    CHECK_EQ(easempe_surface_display_read(s, out, 99, &n, &f), -1); /* the caller's buffer too small */
    CHECK_EQ(easempe_surface_display_read(s, out, 100, &n, &f), 1);
    /* the buffer it is told to read in the client's hands (never, by the protocol): no copy */
    s->display.buf[s->display.which].generation |= 1u;
    CHECK_EQ(easempe_surface_display_read(s, out, sizeof out, &n, &f), 0);
    s->display.buf[s->display.which].generation++;
    CHECK_EQ(easempe_surface_display_read(s, out, sizeof out, &n, &f), 1);
    free(s);
}

/* two threads: the client publishes frames of varying size as fast as it can (see below for how many)
 * (one copy each, from 16 prepared patterns), the host copies the latest one over and over; no
 * torn copy is accepted (frame k is every byte DISPLAY_BYTE(k): frames k and k + 2 share a
 * buffer and differ in every byte, and in length) */
#define DISPLAY_FRAMES 200000
#define DISPLAY_READS 100
#define DISPLAY_SECONDS 30
#define DISPLAY_BYTE(k) ((uint8_t)(((k) & 15u) * 16u + 3u))

static int display_done, display_bad, display_busy, display_reads, display_backwards;

static void *display_reader(void *arg)
{
    easempe_surface *s = arg;
    static uint8_t out[EASEMPE_SURFACE_DISPLAY_MAX];
    uint32_t last = 0;
    while (!__atomic_load_n(&display_done, __ATOMIC_ACQUIRE)) {
        uint32_t n = 0, f = 0;
        int r = easempe_surface_display_read(s, out, sizeof out, &n, &f);
        if (r == 0) {
            display_busy++;
            continue;
        }
        int ok = r > 0 && n == frame_length(f);
        for (uint32_t j = 0; ok && j < n; j++)
            ok = out[j] == DISPLAY_BYTE(f);
        if (!ok)
            display_bad++;
        if (f < last)
            display_backwards++;
        last = f;
        __atomic_fetch_add(&display_reads, 1, __ATOMIC_RELAXED);
    }
    return NULL;
}

static void test_display_threads(void)
{
    easempe_surface *s = fresh();
    static uint8_t in[16][EASEMPE_SURFACE_DISPLAY_MAX];
    for (uint32_t t = 0; t < 16; t++)
        memset(in[t], DISPLAY_BYTE(t), sizeof in[t]);
    pthread_t reader;
    pthread_create(&reader, NULL, display_reader, s);
    /* at least DISPLAY_FRAMES frames, and on until the host has taken DISPLAY_READS copies: a busy
     * machine (a CI runner) may let the writer overtake nearly every read, so past DISPLAY_FRAMES
     * the writer yields now and then; at most DISPLAY_SECONDS */
    struct timespec t0, t;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    uint32_t k = 0;
    for (;;) {
        k++;
        easempe_surface_display_publish(s, in[k & 15u], frame_length(k));
        if (k < DISPLAY_FRAMES || (k & 255u))
            continue;
        if (__atomic_load_n(&display_reads, __ATOMIC_RELAXED) >= DISPLAY_READS)
            break;
        clock_gettime(CLOCK_MONOTONIC, &t);
        if (t.tv_sec - t0.tv_sec >= DISPLAY_SECONDS)
            break;
        sched_yield();
    }
    __atomic_store_n(&display_done, 1, __ATOMIC_RELEASE);
    pthread_join(reader, NULL);
    CHECK_EQ(display_bad, 0);
    CHECK_EQ(display_backwards, 0);
    CHECK(display_reads >= DISPLAY_READS);
    CHECK_EQ(easempe_surface_display_frame(s), k);
    printf("display: %u frames published, %d copies taken, %d reads overtaken every time\n", k, display_reads,
           display_busy);
    free(s);
}

static void test_files(void)
{
    char dir[] = "/tmp/easempe-surface-XXXXXX";
    CHECK(mkdtemp(dir) != NULL);
    setenv("EASEMPE_SURFACE_DIR", dir, 1);
    char path[600], d[512];
    CHECK(easempe_surface_dir(d, sizeof d, 0));
    CHECK(strcmp(d, dir) == 0);
    CHECK(easempe_surface_path(path, sizeof path, "norns", 2, 1));
    char want[600];
    snprintf(want, sizeof want, "%s/surface-norns-2.shm", dir);
    CHECK(strcmp(path, want) == 0);

    int fd = -1;
    CHECK(easempe_surface_attach(path, &fd) == NULL && errno == ENOENT);
    easempe_surface *c = easempe_surface_create(path, "norns", 2, EASEMPE_SURFACE_F_GRID);
    CHECK(c != NULL);
    if (c == NULL)
        return;
    CHECK(easempe_surface_alive(&c->header.client_heartbeat_ms, easempe_surface_now_ms()));
    CHECK_EQ(c->header.client_pid, getpid());
    char tmp[620];
    snprintf(tmp, sizeof tmp, "%s.tmp", path);
    CHECK(access(tmp, F_OK) != 0);                        /* renamed into place */

    easempe_surface *h = easempe_surface_attach(path, &fd);
    CHECK(h != NULL);
    int fd2 = -1;
    CHECK(easempe_surface_attach(path, &fd2) == NULL && errno == EWOULDBLOCK); /* one host */
    if (h) {
        easempe_surface_store(&h->header.host_pid, (uint32_t)getpid());
        easempe_surface_heartbeat(&h->header.host_heartbeat_ms);
        easempe_surface_store(&h->header.host_flags, EASEMPE_SURFACE_GRID_PLUGGED);
        CHECK(easempe_surface_alive(&c->header.host_heartbeat_ms, easempe_surface_now_ms()));
        CHECK_EQ(easempe_surface_load(&c->header.host_flags), EASEMPE_SURFACE_GRID_PLUGGED);
        easempe_surface_event ev = {0}, got = {0};
        ev.kind = EASEMPE_EV_KEY;
        ev.x = 4;
        ev.y = 7;
        ev.value = 1;
        CHECK(easempe_surface_push(h, &ev));
        CHECK(easempe_surface_pop(c, &got));
        CHECK_EQ(got.x, 4);
        CHECK_EQ(got.y, 7);
        easempe_surface_detach(h, fd);
        CHECK_EQ(c->header.host_pid, 0);
        CHECK(!easempe_surface_alive(&c->header.host_heartbeat_ms, easempe_surface_now_ms()));
    }
    h = easempe_surface_attach(path, &fd);                 /* free again */
    CHECK(h != NULL);
    easempe_surface_detach(h, fd);

    /* a file of another major version is refused */
    c->header.version_major = EASEMPE_SURFACE_VERSION_MAJOR + 1;
    CHECK(easempe_surface_attach(path, &fd) == NULL && errno == EPROTO);
    easempe_surface_unmap(c);
    unlink(path);
    rmdir(dir);
    unsetenv("EASEMPE_SURFACE_DIR");
}

/* ---- Waking ---------------------------------------------------------------------------- */

typedef struct {
    easempe_surface *s;
    int timeout_ms;
    int result;
    uint64_t woke_ns;
} waiter;

static void *wait_thread(void *arg)
{
    waiter *w = arg;
    w->result = easempe_surface_wait(w->s, w->timeout_ms);
    w->woke_ns = easempe_surface_now_ns();
    return NULL;
}

/* until the client says it waits, then a little longer: it is in the kernel */
static void until_waiting(easempe_surface *s)
{
    while (!__atomic_load_n(&s->ring.waiting, __ATOMIC_ACQUIRE))
        sched_yield();
    usleep(5000);
}

static void test_wake(void)
{
    easempe_surface *s = fresh();
    easempe_surface_event ev = {0};
    ev.kind = EASEMPE_EV_KEY;
    CHECK_EQ(easempe_surface_wake(s), 0);                 /* nobody waits: no syscall */

    /* events already there: no sleep */
    easempe_surface_push(s, &ev);
    CHECK_EQ(easempe_surface_wait(s, 1000), 1);
    CHECK_EQ(s->ring.waiting, 0);
    easempe_surface_flush(s);

    /* the timeout */
    uint64_t t0 = easempe_surface_now_ns();
    CHECK_EQ(easempe_surface_wait(s, 30), 0);
    uint64_t slept = easempe_surface_now_ns() - t0;
    CHECK(slept >= 25000000u && slept < 1000000000u);
    CHECK_EQ(s->ring.waiting, 0);

    /* asleep, woken by a push: the latency, best of five (well below the 250 ms timeout) */
    uint64_t best = UINT64_MAX;
    for (int i = 0; i < 5; i++) {
        waiter w = {s, 250, -2, 0};
        pthread_t t;
        pthread_create(&t, NULL, wait_thread, &w);
        until_waiting(s);
        uint64_t pushed = easempe_surface_now_ns();
        CHECK(easempe_surface_push(s, &ev));
        CHECK_EQ(easempe_surface_wake(s), 1);
        pthread_join(t, NULL);
        CHECK_EQ(w.result, 1);
        if (w.woke_ns - pushed < best)
            best = w.woke_ns - pushed;
        easempe_surface_flush(s);
    }
    CHECK(best < 20000000u);
    printf("wake latency (threads): %.1f us\n", best / 1000.0);
    free(s);

    /* across processes: a shared mapping, the client a forked child */
    easempe_surface *m = mmap(NULL, sizeof *m, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    CHECK(m != MAP_FAILED);
    if (m == MAP_FAILED)
        return;
    easempe_surface_init(m, "fork", 0, 1, 1, 0);
    pid_t child = fork();
    if (child == 0) {
        int r = easempe_surface_wait(m, 2000);
        uint64_t woke = easempe_surface_now_ns();
        easempe_surface_event got;
        uint64_t pushed = 0;
        if (r == 1 && easempe_surface_pop(m, &got))
            pushed = got.time_ns;
        _exit(r == 1 && pushed && woke - pushed < 100000000u ? 0 : 1);
    }
    until_waiting(m);
    ev.time_ns = easempe_surface_now_ns();
    easempe_surface_push(m, &ev);
    uint64_t t1 = easempe_surface_now_ns();
    CHECK_EQ(easempe_surface_wake(m), 1);
    int status = -1;
    waitpid(child, &status, 0);
    CHECK(WIFEXITED(status) && WEXITSTATUS(status) == 0);
    CHECK(easempe_surface_now_ns() - t1 < 1000000000u); /* not the child's 2 s timeout */
    munmap(m, sizeof *m);
}

/* ---- The Python test's client ----------------------------------------------------------- */

static int run_client(const char *path, int want)
{
    easempe_surface *s = easempe_surface_create(path, "peer", 0, EASEMPE_SURFACE_F_GRID | EASEMPE_SURFACE_F_LABELS);
    if (s == NULL) {
        perror("create");
        return 1;
    }
    easempe_surface_store(&s->header.grid_wanted_cols, 16);
    easempe_surface_store(&s->header.grid_wanted_rows, 8);
    uint8_t lv[EASEMPE_SURFACE_GRID_ROWS][EASEMPE_SURFACE_GRID_COLS];
    memset(lv, 0, sizeof lv);
    for (int y = 0; y < 8; y++)
        for (int x = 0; x < 16; x++)
            lv[y][x] = (uint8_t)((x + y) & 15);
    easempe_surface_write_begin(&s->grid.h);
    s->grid.cols = 16;
    s->grid.rows = 8;
    s->grid.intensity = 12;
    memcpy(s->grid.level, lv, sizeof lv);
    easempe_surface_write_end(&s->grid.h);
    easempe_surface_write_begin(&s->labels.h);
    s->labels.cols = 16;
    s->labels.rows = 8;
    strcpy(s->labels.title, "peer title");
    memcpy(s->labels.key[1][2], "rec", 3);
    s->labels.group_count = 1;
    s->labels.group[0] = (easempe_surface_group){.x1 = 8, .y1 = 1, .x2 = 14, .y2 = 6, .name = "speed"};
    easempe_surface_write_end(&s->labels.h);
    easempe_surface_controls c;
    memset(&c, 0, sizeof c);
    c.button_count = 3;
    c.knob_count = 3;
    for (int i = 0; i < 3; i++) {
        snprintf(c.button[i], sizeof c.button[i], "K%d", i + 1);
        snprintf(c.knob[i], sizeof c.knob[i], "E%d", i + 1);
    }
    c.button_flags[0] = EASEMPE_SURFACE_BUTTON_MODIFIER;
    memset(c.button_led, EASEMPE_SURFACE_NO_LED, sizeof c.button_led);
    c.knob_steps[2] = 20;
    easempe_surface_set_controls(s, &c);
    easempe_surface_set_display(s, EASEMPE_SURFACE_DISPLAY_GRAY8, 128, 64, "/usr/share/norns/resources");
    uint8_t px[128 * 64];
    for (int i = 0; i < (int)sizeof px; i++)
        px[i] = (uint8_t)(i * 3);
    easempe_surface_display_publish(s, px, 100);    /* frame 1 */
    easempe_surface_display_publish(s, px, sizeof px); /* frame 2: the latest */
    easempe_surface_store(&s->header.client_state, EASEMPE_SURFACE_READY);
    printf("ready\n");
    fflush(stdout);

    uint64_t end = easempe_surface_now_ms() + 5000;
    int got = 0;
    while (got < want && easempe_surface_now_ms() < end) {
        easempe_surface_heartbeat(&s->header.client_heartbeat_ms);
        easempe_surface_event ev;
        while (got < want && easempe_surface_pop(s, &ev)) {
            printf("%d %d %d %d %d\n", ev.kind, ev.x, ev.y, ev.value, ev.flags);
            fflush(stdout);
            got++;
        }
        if (got < want && easempe_surface_wait(s, (int)EASEMPE_SURFACE_HEARTBEAT_MS) < 0) /* the host wakes it */
            perror("wait");
    }
    easempe_surface_store(&s->header.client_state, EASEMPE_SURFACE_STOPPED);
    easempe_surface_unmap(s);
    unlink(path);
    return got == want ? 0 : 2;
}

int main(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "--offsets") == 0) {
        print_offsets();
        return 0;
    }
    if (argc == 4 && strcmp(argv[1], "--client") == 0)
        return run_client(argv[2], atoi(argv[3]));
    test_init();
    test_presence();
    test_seqlock();
    test_ring();
    test_threads();
    test_controls();
    test_buttons();
    test_display();
    test_display_threads();
    test_files();
    test_wake();
    printf("%d checks, %d failed\n", checks, failures);
    return failures ? 1 : 0;
}
