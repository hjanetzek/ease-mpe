/* The C unit tests: ring buffer, voice allocation, MPE encoding, the in-tune mapping, the
 * coordinate transform, the JACK placement, and the evdev replay through the engine (the Duet's
 * characteristics: 10 slots, 7200 x 11520 at 53 units/mm, pressure 0..127).
 * A tiny runner: every check counts, a failed one prints its line; exit 1 on any failure.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define _GNU_SOURCE
#include <errno.h>
#include <linux/input.h>
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "easempe.h"
#include "evdev.h"
#include "jack_out.h"
#include "model.h"
#include "ring.h"

static int checks, failures;

#define CHECK(cond) do { checks++; if (!(cond)) { failures++; \
    fprintf(stderr, "%s:%d: %s: CHECK(%s) failed\n", __FILE__, __LINE__, __func__, #cond); } } while (0)
#define CHECK_EQ(a, b) do { long long _a = (long long)(a), _b = (long long)(b); checks++; if (_a != _b) { \
    failures++; fprintf(stderr, "%s:%d: %s: %s == %lld, expected %lld\n", __FILE__, __LINE__, __func__, \
    #a, _a, _b); } } while (0)
#define CHECK_NEAR(a, b) do { double _a = (a), _b = (b); checks++; if (fabs(_a - _b) > 1e-9) { failures++; \
    fprintf(stderr, "%s:%d: %s: %s == %.12g, expected %.12g\n", __FILE__, __LINE__, __func__, #a, _a, _b); \
    } } while (0)

/* ---- A byte log -------------------------------------------------------------------------- */

typedef struct bytes_log {
    uint8_t data[65536];
    size_t len;
    uint64_t last_time;
    int count;
} bytes_log;

static void log_sink(void *user, uint64_t time_us, const uint8_t *data, uint32_t len)
{
    bytes_log *l = user;
    if (l->len + len <= sizeof l->data) {
        memcpy(l->data + l->len, data, len);
        l->len += len;
    }
    l->last_time = time_us;
    l->count++;
}

static void model_log(void *user, const uint8_t *data, uint32_t len)
{
    log_sink(user, 0, data, len);
}

/* Does the log hold exactly these bytes (and then clear it)? */
static int log_is(bytes_log *l, const uint8_t *expect, size_t n)
{
    int ok = l->len == n && memcmp(l->data, expect, n) == 0;
    if (!ok) {
        fprintf(stderr, "  got:     ");
        for (size_t i = 0; i < l->len; i++)
            fprintf(stderr, "%02X ", l->data[i]);
        fprintf(stderr, "\n  expected: ");
        for (size_t i = 0; i < n; i++)
            fprintf(stderr, "%02X ", expect[i]);
        fprintf(stderr, "\n");
    }
    l->len = 0;
    l->count = 0;
    return ok;
}

#define LOG_IS(l, ...) do { const uint8_t _e[] = {__VA_ARGS__}; CHECK(log_is((l), _e, sizeof _e)); } while (0)
#define LOG_EMPTY(l) do { CHECK((l)->len == 0); (l)->len = 0; } while (0)

/* ---- A table: a chromatic 12 x 6 grid in fourths from C3 (the Python defaults) ------------- */

typedef struct table_buf {
    easempe_table t;
    easempe_cell cells[EASEMPE_MAX_COLUMNS * EASEMPE_MAX_ROWS];
    double notes[EASEMPE_MAX_ROWS * 256];
} table_buf;

static void default_settings(easempe_settings *s)
{
    memset(s, 0, sizeof *s);
    s->size = sizeof *s;
    s->mode = EASEMPE_MODE_MPE;
    s->master = 0;
    for (int i = 0; i < 15; i++)
        s->members[i] = i + 1;
    s->member_count = 15;
    s->mcm_size = 15;
    s->channel = 0;
    s->send_config = 1;
    s->bend_range = 48;
    s->master_bend_range = 2;
    s->channel_bend_range = 2;
    s->velocity = 100;
    s->snap = 1;
    s->in_tune = 0.3;
    s->y_mode = EASEMPE_Y_DRAG;
    s->y_drag_range = 1.0;
    s->velocity_source = EASEMPE_VELOCITY_FIXED;
    s->velocity_in_min = 0;
    s->velocity_in_max = 127;
}

static easempe_table *chromatic(table_buf *b, int columns, int rows)
{
    memset(b, 0, sizeof *b);
    b->t.size = sizeof b->t;
    b->t.columns = columns;
    b->t.rows = rows;
    b->t.key_min = -columns - 2;
    b->t.key_count = 3 * columns + 5;
    b->t.period_keys = 1;
    b->t.period = 1;
    for (int r = 0; r < rows; r++) {
        for (int i = 0; i < b->t.key_count; i++)
            b->notes[r * b->t.key_count + i] = 48 + (b->t.key_min + i) + 5 * r;
        for (int c = 0; c < columns; c++) {
            b->cells[r * columns + c].note = 48 + c + 5 * r;
            b->cells[r * columns + c].playable = 1;
        }
    }
    b->t.cells = b->cells;
    b->t.row_notes = b->notes;
    default_settings(&b->t.settings);
    return &b->t;
}

/* The grid position of a cell's point (fx from the left, fy from the bottom). */
static double cx(const easempe_table *t, int col, double fx) { return (col + fx) / t->columns; }
static double cy(const easempe_table *t, int row, double fy) { return 1 - (row + fy) / t->rows; }

/* ---- Ring -------------------------------------------------------------------------------- */

static void test_ring(void)
{
    spsc_ring r;
    CHECK(spsc_init(&r, 6, 4) != 0);
    CHECK_EQ(spsc_init(&r, 8, sizeof(uint32_t)), 0);
    uint32_t v;
    CHECK(!spsc_pop(&r, &v));
    for (uint32_t round = 0; round < 5; round++) {  /* wraps the indices around */
        for (uint32_t i = 0; i < 8; i++) {
            uint32_t x = round * 100 + i;
            CHECK(spsc_push(&r, &x));
        }
        v = 999;
        CHECK(!spsc_push(&r, &v));  /* full */
        CHECK_EQ(spsc_count(&r), 8);
        for (uint32_t i = 0; i < 8; i++) {
            CHECK(spsc_pop(&r, &v));
            CHECK_EQ(v, round * 100 + i);
        }
        CHECK(spsc_peek(&r) == NULL);
    }
    spsc_free(&r);
}

#define RING_N 2000000u

static void *ring_producer(void *arg)
{
    spsc_ring *r = arg;
    for (uint32_t i = 0; i < RING_N;)
        if (spsc_push(r, &i))
            i++;
    return NULL;
}

static void test_ring_threads(void)
{
    spsc_ring r;
    CHECK_EQ(spsc_init(&r, 64, sizeof(uint32_t)), 0);
    pthread_t t;
    pthread_create(&t, NULL, ring_producer, &r);
    uint32_t expect = 0, bad = 0, v;
    while (expect < RING_N)
        if (spsc_pop(&r, &v)) {
            bad += v != expect;
            expect++;
        }
    pthread_join(t, NULL);
    CHECK_EQ(bad, 0);
    spsc_free(&r);
}

/* ---- Voices (tests/test_voices.py) ---------------------------------------------------------- */

static int32_t alloc(model_voices *v, int32_t key)
{
    int stolen;
    int32_t skey;
    return voices_allocate(v, key, &stolen, &skey);
}

static void test_voices(void)
{
    model_voices v;
    int32_t all[15];
    for (int i = 0; i < 15; i++)
        all[i] = i + 1;
    voices_init(&v, all, 15);
    for (int i = 0; i < 15; i++)
        CHECK_EQ(alloc(&v, i), i + 1);  /* round robin */

    int32_t four[] = {2, 3, 4, 5};
    voices_init(&v, four, 4);
    alloc(&v, 'a');
    alloc(&v, 'b');
    voices_release(&v, 'a');
    CHECK_EQ(alloc(&v, 'c'), 4);  /* never used before the just released */
    CHECK_EQ(alloc(&v, 'd'), 5);
    CHECK_EQ(alloc(&v, 'e'), 2);

    int32_t three[] = {2, 3, 4};
    voices_init(&v, three, 3);
    alloc(&v, 'a');
    alloc(&v, 'b');
    alloc(&v, 'c');
    voices_release(&v, 'b');
    voices_release(&v, 'a');
    voices_release(&v, 'c');
    CHECK_EQ(alloc(&v, 'd'), 3);  /* least recently released */
    CHECK_EQ(alloc(&v, 'e'), 2);
    CHECK_EQ(alloc(&v, 'f'), 4);

    int32_t two[] = {2, 3};
    voices_init(&v, two, 2);
    alloc(&v, 'a');
    alloc(&v, 'b');
    int stolen;
    int32_t skey;
    CHECK_EQ(voices_allocate(&v, 'c', &stolen, &skey), 2);
    CHECK(stolen && skey == 'a');
    voices_release(&v, 'a');  /* the stolen key's release does nothing */
    CHECK_EQ(voices_allocate(&v, 'd', &stolen, &skey), 3);
    CHECK(stolen && skey == 'b');

    int32_t gaps[] = {14, 13, 11};
    voices_init(&v, gaps, 3);
    CHECK_EQ(alloc(&v, 'a'), 14);
    CHECK_EQ(alloc(&v, 'b'), 13);
    CHECK_EQ(alloc(&v, 'c'), 11);
}

/* ---- Encoding ----------------------------------------------------------------------------- */

static void test_encoding(void)
{
    uint8_t b[3];
    CHECK_EQ(midi_note_on(b, 1, 60, 100), 3);
    CHECK(b[0] == 0x91 && b[1] == 60 && b[2] == 100);
    midi_note_on(b, 0, 200, 0);
    CHECK(b[1] == 127 && b[2] == 1);  /* velocity at least 1 */
    midi_note_off(b, 15, 60, 64);
    CHECK(b[0] == 0x8F && b[2] == 64);
    midi_pitch_bend(b, 2, 8192);
    CHECK(b[0] == 0xE2 && b[1] == 0x00 && b[2] == 0x40);
    midi_pitch_bend(b, 2, 20000);
    CHECK(b[1] == 0x7F && b[2] == 0x7F);
    midi_pitch_bend(b, 2, -5);
    CHECK(b[1] == 0 && b[2] == 0);
    CHECK_EQ(midi_channel_pressure(b, 3, 0), 2);
    CHECK(b[0] == 0xD3 && b[1] == 0);
    midi_cc(b, 4, 74, 64);
    CHECK(b[0] == 0xB4 && b[1] == 74 && b[2] == 64);
    /* bend_value: ±48, ties to even as Python's round */
    CHECK_EQ(model_bend_value(1, 48), 8363);    /* 8192 + round(170.67) */
    CHECK_EQ(model_bend_value(-48, 48), 0);
    CHECK_EQ(model_bend_value(48, 48), 16383);  /* clamped */
    CHECK_EQ(model_bend_value(100, 48), 16383);
    CHECK_EQ(model_round(0.5), 0);
    CHECK_EQ(model_round(1.5), 2);
    CHECK_EQ(model_round(2.5), 2);
    CHECK_EQ(model_round(-0.5), 0);
    CHECK_EQ(model_round(60.5), 60);
}

/* ---- In tune ------------------------------------------------------------------------------- */

static void test_in_tune(void)
{
    table_buf b;
    model_table *t;
    int err;
    t = model_table_copy(chromatic(&b, 12, 6), &err);
    CHECK(t != NULL);
    /* the band: ±0.15 around a centre is flat */
    CHECK_NEAR(model_glide(t, 0, 0.0), 48);
    CHECK_NEAR(model_glide(t, 0, 0.15), 48);
    CHECK_NEAR(model_glide(t, 0, 0.85), 49);
    CHECK_NEAR(model_glide(t, 0, 0.5), 48.5);
    /* the ramp between: steeper by 1 / (1 - 0.3) */
    CHECK_NEAR(model_glide(t, 0, 0.3), 48 + 0.15 / 0.7);
    CHECK_NEAR(model_glide(t, 1, 2.0), 55);
    CHECK_NEAR(model_glide(t, 0, -0.9), 47);
    /* beyond the window: the period rule */
    CHECK_NEAR(model_note_at(t, 0, -100), -52);
    CHECK_NEAR(model_note_at(t, 0, 100), 148);
    free(t);
    /* in_tune 0: linear */
    b.t.settings.in_tune = 0;
    t = model_table_copy(&b.t, &err);
    CHECK_NEAR(model_glide(t, 0, 0.25), 48.25);
    free(t);
    /* an in-key row (C major): uneven steps, period 7 keys / 12 semitones */
    static const double major[] = {0, 2, 4, 5, 7, 9, 11};
    chromatic(&b, 7, 1);
    b.t.key_min = 0;
    b.t.key_count = 7;
    b.t.period_keys = 7;
    b.t.period = 12;
    for (int i = 0; i < 7; i++)
        b.notes[i] = 60 + major[i];
    b.t.settings.in_tune = 0;
    t = model_table_copy(&b.t, &err);
    CHECK(t != NULL);
    CHECK_NEAR(model_glide(t, 0, 2.5), 64.5);    /* E .. F: a semitone */
    CHECK_NEAR(model_glide(t, 0, 6.5), 71.5);    /* B .. C' over the period */
    CHECK_NEAR(model_glide(t, 0, -0.5), 59.5);   /* B, .. C */
    CHECK_NEAR(model_note_at(t, 0, 14), 84);
    CHECK_NEAR(model_note_at(t, 0, -7), 48);
    free(t);
    /* bad tables */
    chromatic(&b, 12, 6);
    b.t.settings.member_count = 0;
    CHECK(model_table_copy(&b.t, &err) == NULL && err < 0);
    chromatic(&b, 12, 6);
    b.t.size = 4;
    CHECK(model_table_copy(&b.t, &err) == NULL);
    chromatic(&b, 12, 6);
    b.t.settings.members[1] = 1;
    CHECK(model_table_copy(&b.t, &err) == NULL);  /* a member twice */
    chromatic(&b, 12, 6);
    b.t.settings.size = 8;
    CHECK(model_table_copy(&b.t, &err) == NULL);  /* the settings' size */
    chromatic(&b, 12, 6);
    b.t.settings.velocity_source = EASEMPE_VELOCITY_PRESSURE;
    b.t.settings.velocity_in_max = 0;
    CHECK(model_table_copy(&b.t, &err) == NULL);  /* an empty velocity range */
    b.t.settings.velocity_source = 3;
    b.t.settings.velocity_in_max = 127;
    CHECK(model_table_copy(&b.t, &err) == NULL);
}

static void test_velocity(void)
{
    easempe_settings s;
    default_settings(&s);
    CHECK_EQ(model_velocity(&s, 50, 9), 100);  /* fixed */
    s.velocity_source = EASEMPE_VELOCITY_PRESSURE;
    s.velocity_in_min = 10;
    s.velocity_in_max = 60;
    CHECK_EQ(model_velocity(&s, -1, 9), 100);  /* unknown: the fixed one */
    CHECK_EQ(model_velocity(&s, 0, 9), 1);
    CHECK_EQ(model_velocity(&s, 10, 9), 1);
    CHECK_EQ(model_velocity(&s, 35, 9), 64);
    CHECK_EQ(model_velocity(&s, 60, 9), 127);
    CHECK_EQ(model_velocity(&s, 99, 9), 127);
    s.velocity_source = EASEMPE_VELOCITY_SIZE;
    CHECK_EQ(model_velocity(&s, 99, 22), 1 + model_round(12.0 / 50 * 126));
}

/* The expression mapping (expression.py): sources, levels, curves, the output range */
static void test_mapping(void)
{
    easempe_mapping map = {.source = EASEMPE_SOURCE_PRESSURE, .out_min = 1, .out_max = 127, .in_min = 10,
                           .in_max = 60, .curve = 1.0};
    model_raw raw = {35, 9, -1};
    double r;
    CHECK(model_raw_value(EASEMPE_SOURCE_PRESSURE, &raw, &r) && r == 35);
    CHECK(model_raw_value(EASEMPE_SOURCE_MAJOR, &raw, &r) && r == 9);
    CHECK(!model_raw_value(EASEMPE_SOURCE_MINOR, &raw, &r));
    CHECK(model_raw_value(EASEMPE_SOURCE_AREA, &raw, &r) && r == 81);  /* no minor: major^2 */
    raw.minor = 4;
    CHECK(model_raw_value(EASEMPE_SOURCE_AREA, &raw, &r) && r == 36);
    CHECK(!model_raw_value(EASEMPE_SOURCE_NONE, &raw, &r));
    CHECK_NEAR(model_map_level(&map, 0), 0);
    CHECK_NEAR(model_map_level(&map, 35), 0.5);
    CHECK_NEAR(model_map_level(&map, 99), 1);
    CHECK_EQ(model_map_output(&map, 0.5), 64);  /* = the old 1 + round(f * 126) */
    map.curve = 2;
    CHECK_EQ(model_map_output(&map, 0.5), 1 + model_round(0.25 * 126));
    map.out_min = 127;  /* inverted */
    map.out_max = 0;
    CHECK_EQ(model_map_output(&map, 1.0), 0);
    CHECK_EQ(model_map_output(&map, 0.0), 127);
}

/* Z to channel pressure, smoothed over the events' times; strike only; CC74; a CC */
static void test_model_z(void)
{
    table_buf b;
    bytes_log l = {0};
    model m;
    int err;
    model_init(&m, model_log, &l);
    easempe_table *src = chromatic(&b, 12, 6);
    easempe_expression ex;
    memset(&ex, 0, sizeof ex);
    ex.size = sizeof ex;
    ex.z_continuous = 1;
    ex.velocity = (easempe_mapping){.source = EASEMPE_SOURCE_MAJOR, .out_min = 20, .out_max = 120, .in_min = 0,
                                    .in_max = 50, .curve = 1.0};
    ex.z = (easempe_mapping){.source = EASEMPE_SOURCE_PRESSURE, .out_min = 0, .out_max = 127, .in_min = 0,
                             .in_max = 100, .curve = 1.0, .smooth_ms = 0};
    src->expression = &ex;
    model_table *tables[4];
    int ntables = 0;
    tables[ntables] = model_table_copy(src, &err);
    CHECK(tables[ntables] != NULL);
    model_set_table(&m, tables[ntables++]);
    model_raw raw = {50, 25, -1};
    model_input_ex(&m, EASEMPE_DOWN, 1, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 1000000, &raw);
    /* the initial pressure is Z's (round(0.5 * 127) = 64, ties to even); velocity 20 + 50 */
    LOG_IS(&l, 0xE1, 0x00, 0x40, 0xB1, 74, 64, 0xD1, 64, 0x91, 48, 70);
    raw.pressure = 100;
    model_input_ex(&m, EASEMPE_MOVE, 1, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 1010000, &raw);
    LOG_IS(&l, 0xD1, 127);
    raw.pressure = -1;  /* unknown: Z stays */
    model_input_ex(&m, EASEMPE_MOVE, 1, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 1020000, &raw);
    LOG_EMPTY(&l);
    model_release_all(&m);
    l.len = 0;
    /* smoothed: 10 ms with a 10 ms time constant moves 1 - e^-1 of the way */
    ex.z.smooth_ms = 10;
    tables[ntables] = model_table_copy(src, &err);
    model_set_table(&m, tables[ntables++]);
    raw.pressure = 0;
    model_input_ex(&m, EASEMPE_DOWN, 2, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 2000000, &raw);
    l.len = 0;
    raw.pressure = 100;
    model_input_ex(&m, EASEMPE_MOVE, 2, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 2010000, &raw);
    LOG_IS(&l, 0xD1, (uint8_t)model_round((1 - exp(-1.0)) * 127));
    model_input_ex(&m, EASEMPE_MOVE, 2, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 2010000, &raw);  /* dt 0 */
    LOG_EMPTY(&l);
    model_release_all(&m);
    l.len = 0;
    /* strike only, to CC74 */
    ex.z.smooth_ms = 0;
    ex.z_continuous = 0;
    ex.z_target = EASEMPE_Z_TIMBRE;
    tables[ntables] = model_table_copy(src, &err);
    model_set_table(&m, tables[ntables++]);
    raw.pressure = 20;
    model_input_ex(&m, EASEMPE_DOWN, 3, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 3000000, &raw);
    LOG_IS(&l, 0xE1, 0x00, 0x40, 0xB1, 74, 25, 0xD1, 0, 0x91, 48, 70);
    raw.pressure = 90;
    model_input_ex(&m, EASEMPE_MOVE, 3, cx(src, 0, 0.5), cy(src, 0, 1.0), 0, 3010000, &raw);  /* Y doesn't count */
    LOG_EMPTY(&l);
    model_release_all(&m);
    l.len = 0;
    /* to a CC (the extra value, after the others) */
    ex.z_continuous = 1;
    ex.z_target = EASEMPE_Z_CC;
    ex.z_cc = 2;
    tables[ntables] = model_table_copy(src, &err);
    model_set_table(&m, tables[ntables++]);
    raw.pressure = 100;
    model_input_ex(&m, EASEMPE_DOWN, 4, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 4000000, &raw);
    LOG_IS(&l, 0xE1, 0x00, 0x40, 0xB1, 74, 64, 0xD1, 0, 0xB1, 2, 127, 0x91, 48, 70);
    model_set_table(&m, NULL);
    for (int i = 0; i < ntables; i++)
        free(tables[i]);
    /* a bad expression is refused */
    ex.z.curve = 0;
    CHECK(model_table_copy(src, &err) == NULL);
    ex.z.curve = 1;
    ex.size = 4;
    CHECK(model_table_copy(src, &err) == NULL);
}

/* ---- The model ----------------------------------------------------------------------------- */

static void test_model_mpe(void)
{
    table_buf b;
    bytes_log l = {0};
    model m;
    int err;
    model_init(&m, model_log, &l);
    easempe_table *src = chromatic(&b, 12, 6);
    src->settings.member_count = 2;
    src->settings.mcm_size = 2;
    model_table *t = model_table_copy(src, &err);
    model_set_table(&m, t);
    LOG_EMPTY(&l);
    model_start(&m);
    LOG_IS(&l, 0xB0, 101, 0, 0xB0, 100, 6, 0xB0, 6, 2, 0xB0, 101, 127, 0xB0, 100, 127,
           0xB1, 101, 0, 0xB1, 100, 0, 0xB1, 6, 48, 0xB1, 38, 0, 0xB1, 101, 127, 0xB1, 100, 127,
           0xB2, 101, 0, 0xB2, 100, 0, 0xB2, 6, 48, 0xB2, 38, 0, 0xB2, 101, 127, 0xB2, 100, 127,
           0xB0, 101, 0, 0xB0, 100, 0, 0xB0, 6, 2, 0xB0, 38, 0, 0xB0, 101, 127, 0xB0, 100, 127);
    /* a note: the rest values, then the Note On */
    model_input(&m, EASEMPE_DOWN, 1, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 0, -1, -1);
    LOG_IS(&l, 0xE1, 0x00, 0x40, 0xB1, 74, 64, 0xD1, 0, 0x91, 48, 100);
    /* a glide of a cell: +1 semitone; Y up half a cell: CC74 96 */
    model_input(&m, EASEMPE_MOVE, 1, cx(src, 1, 0.5), cy(src, 0, 1.0), 0, 0, -1, -1);
    LOG_IS(&l, 0xE1, 0x2B, 0x41, 0xB1, 74, 96);
    model_input(&m, EASEMPE_MOVE, 1, cx(src, 1, 0.5), cy(src, 0, 1.0), 0, 0, -1, -1);
    LOG_EMPTY(&l);  /* no repeats */
    /* two more: the third steals the oldest */
    model_input(&m, EASEMPE_DOWN, 2, cx(src, 4, 0.5), cy(src, 0, 0.5), 0, 0, -1, -1);
    LOG_IS(&l, 0xE2, 0x00, 0x40, 0xB2, 74, 64, 0xD2, 0, 0x92, 52, 100);
    model_input(&m, EASEMPE_DOWN, 3, cx(src, 7, 0.5), cy(src, 0, 0.5), 0, 0, -1, -1);
    LOG_IS(&l, 0x81, 48, 64, 0xE1, 0x00, 0x40, 0xB1, 74, 64, 0xD1, 0, 0x91, 55, 100);
    CHECK(m.touches[0].stolen);
    model_input(&m, EASEMPE_MOVE, 1, cx(src, 3, 0.5), cy(src, 0, 0.5), 0, 0, -1, -1);
    LOG_EMPTY(&l);  /* the stolen touch is silent */
    model_input(&m, EASEMPE_UP, 1, 0, 0, 0, 0, -1, -1);
    LOG_EMPTY(&l);
    /* release_all: Note Offs in touch order, then the rest values that differ */
    model_input(&m, EASEMPE_MOVE, 2, cx(src, 4, 0.5), cy(src, 0, 0.0), 0, 0, -1, -1);
    LOG_IS(&l, 0xB2, 74, 32);
    model_release_all(&m);
    LOG_IS(&l, 0x82, 52, 64, 0x81, 55, 64, 0xB2, 74, 64);
    /* reset: CC123 on every member */
    model_input(&m, EASEMPE_DOWN, 4, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 0, -1, -1);
    l.len = 0;
    model_reset(&m);
    LOG_IS(&l, 0x82, 48, 64, 0xB1, 123, 0, 0xB2, 123, 0);
    /* outside the grid: nothing */
    model_input(&m, EASEMPE_DOWN, 5, 1.0, 0.5, 0, 0, -1, -1);
    CHECK_EQ(m.ntouches, 0);
    LOG_EMPTY(&l);
    model_set_table(&m, NULL);
    free(t);
}

static void test_model_channel(void)
{
    table_buf b;
    bytes_log l = {0};
    model m;
    int err;
    model_init(&m, model_log, &l);
    easempe_table *src = chromatic(&b, 12, 6);
    src->settings.mode = EASEMPE_MODE_CHANNEL;
    src->settings.channel = 3;
    model_table *t = model_table_copy(src, &err);
    model_set_table(&m, t);
    model_start(&m);
    LOG_IS(&l, 0xB3, 101, 0, 0xB3, 100, 0, 0xB3, 6, 2, 0xB3, 38, 0, 0xB3, 101, 127, 0xB3, 100, 127);
    /* C3 in row 0, the same note in row 1 col 7 - 5 = ... row 1 col 0 is F3; C3 again at row 0 */
    model_input(&m, EASEMPE_DOWN, 1, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 0, -1, -1);
    LOG_IS(&l, 0xE3, 0x00, 0x40, 0xB3, 74, 64, 0xD3, 0, 0x93, 48, 100);
    model_input(&m, EASEMPE_DOWN, 2, cx(src, 5, 0.5), cy(src, 0, 0.5), 0, 0, -1, -1);  /* F3 */
    LOG_IS(&l, 0x93, 53, 100);
    model_input(&m, EASEMPE_DOWN, 3, cx(src, 0, 0.5), cy(src, 1, 0.5), 0, 0, -1, -1);  /* F3 again */
    LOG_EMPTY(&l);
    /* the older touch's move: nothing audible */
    model_input(&m, EASEMPE_MOVE, 1, cx(src, 0, 0.5), cy(src, 0, 1.0), 0, 0, -1, -1);
    LOG_EMPTY(&l);
    /* the latest's: channel-wide (bend clamped at ±2) */
    model_input(&m, EASEMPE_MOVE, 3, cx(src, 3, 0.5), cy(src, 1, 0.5), 0, 0, -1, -1);
    LOG_IS(&l, 0xE3, 0x7F, 0x7F);
    model_input(&m, EASEMPE_UP, 3, 0, 0, 0, 0, -1, -1);  /* F3 still held by 2: no Note Off; 2's expression */
    LOG_IS(&l, 0xE3, 0x00, 0x40);
    model_input(&m, EASEMPE_UP, 2, 0, 0, 0, 0, -1, -1);  /* F3 off, back to touch 1 (CC74 96) */
    LOG_IS(&l, 0x83, 53, 64, 0xB3, 74, 96);
    model_release_all(&m);
    LOG_IS(&l, 0x83, 48, 64, 0xB3, 74, 64);
    model_reset(&m);
    LOG_IS(&l, 0xB3, 123, 0);
    model_set_table(&m, NULL);
    free(t);

    /* channel None: nothing playable, the touches still count */
    model_init(&m, model_log, &l);
    src->settings.channel = EASEMPE_NONE;
    t = model_table_copy(src, &err);
    model_set_table(&m, t);
    model_start(&m);
    model_input(&m, EASEMPE_DOWN, 1, cx(src, 0, 0.5), cy(src, 0, 0.5), 0, 0, -1, -1);
    CHECK_EQ(m.ntouches, 1);
    CHECK_EQ(m.touches[0].channel, EASEMPE_NONE);
    CHECK(!model_playable(&m));
    model_reset(&m);
    LOG_EMPTY(&l);
    model_set_table(&m, NULL);
    free(t);
}

/* ---- Transform ---------------------------------------------------------------------------- */

static void test_transform(void)
{
    easempe_transform t;
    easempe_device_info d;
    memset(&d, 0, sizeof d);
    d.x_max = 7200;  /* the Duet: 1200 x 1920 px at 6 units per px */
    d.y_max = 11520;
    double x, y;
    easempe_transform_init(&t);
    CHECK_EQ(easempe_map_point(&t, &d, 1800, 2880, &x, &y), 0);
    CHECK_NEAR(x, 0.25);
    CHECK_NEAR(y, 0.25);
    t.rotation = 90;  /* the panel's top-left is the screen's top-right */
    easempe_map_point(&t, &d, 0, 0, &x, &y);
    CHECK_NEAR(x, 1);
    CHECK_NEAR(y, 0);
    easempe_map_point(&t, &d, 7200, 0, &x, &y);
    CHECK_NEAR(x, 1);
    CHECK_NEAR(y, 1);
    t.rotation = 270;
    easempe_map_point(&t, &d, 0, 0, &x, &y);
    CHECK_NEAR(x, 0);
    CHECK_NEAR(y, 1);
    t.rotation = 180;
    easempe_map_point(&t, &d, 1800, 2880, &x, &y);
    CHECK_NEAR(x, 0.75);
    CHECK_NEAR(y, 0.75);
    t.rotation = 0;
    t.flip_x = 1;
    easempe_map_point(&t, &d, 1800, 2880, &x, &y);
    CHECK_NEAR(x, 0.75);
    CHECK_NEAR(y, 0.25);
    t.flip_x = 0;
    t.flip_y = 1;
    easempe_map_point(&t, &d, 1800, 2880, &x, &y);
    CHECK_NEAR(y, 0.75);
    t.flip_y = 0;
    /* a calibration matrix: swap the axes */
    t.use_matrix = 1;
    double swap[6] = {0, 1, 0, 1, 0, 0};
    memcpy(t.matrix, swap, sizeof swap);
    easempe_map_point(&t, &d, 1800, 5760, &x, &y);
    CHECK_NEAR(x, 0.5);
    CHECK_NEAR(y, 0.25);
    t.use_matrix = 0;
    /* landscape 1920 x 1200 (rotation 90), the grid below a 100 px bar */
    t.rotation = 90;
    t.screen_width = 1920;
    t.screen_height = 1200;
    t.grid_x = 0;
    t.grid_y = 100;
    t.grid_width = 1920;
    t.grid_height = 1100;
    easempe_map_point(&t, &d, 7200 * 650.0 / 1200, 11520 * 0.5, &x, &y);  /* screen (960, 650) */
    CHECK_NEAR(x, 0.5);
    CHECK_NEAR(y, 0.5);
    CHECK(easempe_map_point(&t, &d, 0, 0, &x, &y) == 0 && y < 0);  /* above the grid */
    t.size = 4;
    CHECK(easempe_map_point(&t, &d, 0, 0, &x, &y) < 0);  /* the transform's size */
    d.x_max = 0;
    easempe_transform_init(&t);
    CHECK(easempe_map_point(&t, &d, 0, 0, &x, &y) < 0);
}

/* ---- JACK placement ------------------------------------------------------------------------ */

static void test_jack_place(void)
{
    uint32_t off;
    int late, clock;
    /* the previous period [L - n, L): one period later */
    CHECK(jack_place(1000 - 256, 1000, 256, 0, &off, &late, &clock));
    CHECK_EQ(off, 0);
    CHECK(jack_place(1000 - 1, 1000, 256, 0, &off, &late, &clock));
    CHECK_EQ(off, 255);
    CHECK(jack_place(1000 - 100, 1000, 256, 0, &off, &late, &clock) && !late && !clock);
    CHECK_EQ(off, 156);
    /* monotonic */
    CHECK(jack_place(1000 - 200, 1000, 256, 156, &off, &late, &clock));
    CHECK_EQ(off, 156);
    /* late */
    CHECK(jack_place(100, 1000, 256, 0, &off, &late, &clock) && late);
    CHECK_EQ(off, 0);
    /* this cycle's period: the next cycle */
    CHECK(!jack_place(1000, 1000, 256, 0, &off, &late, &clock));
    CHECK(!jack_place(1000 + 300, 1000, 256, 0, &off, &late, &clock));
    /* far ahead: off the clock, at the end */
    CHECK(jack_place(100000, 1000, 256, 0, &off, &late, &clock) && clock);
    CHECK_EQ(off, 255);
    /* wrap-around of the frame counter */
    CHECK(jack_place(0xFFFFFFF0u, 10, 256, 0, &off, &late, &clock));
    CHECK_EQ(off, 256 - 26);
}

/* The clock offset: the first sample at once, then each window's narrowest sample at its end */
static void test_jack_clock(void)
{
    jack_clock_filter f;
    memset(&f, 0, sizeof f);
    const int64_t raw = -228000000;  /* jack2: CLOCK_MONOTONIC_RAW, minutes behind */
    CHECK(jack_clock_add(&f, 1000, raw + 7, 900));
    CHECK(f.offset_us == raw + 7 && f.window_ns == 900);
    /* inside the window: kept, not used yet; a preempted read (wide, far off) never wins */
    uint64_t t = 1000;
    CHECK(!jack_clock_add(&f, t += 5000, raw + 3000, 40000));
    CHECK(!jack_clock_add(&f, t += 5000, raw + 1, 60));
    CHECK(!jack_clock_add(&f, t += 5000, raw + 2, 80));
    CHECK(f.offset_us == raw + 7);
    /* the window's end: its narrowest */
    CHECK(jack_clock_add(&f, 1000 + JACK_CLOCK_WINDOW_US, raw + 4, 100));
    CHECK(f.offset_us == raw + 1 && f.window_ns == 60);
    /* the next window starts afresh: a wider sample than the last window's is used (the drift) */
    t = 1000 + JACK_CLOCK_WINDOW_US;
    CHECK(!jack_clock_add(&f, t += 1000, raw + 9, 500));
    CHECK(jack_clock_add(&f, t + JACK_CLOCK_WINDOW_US, raw + 12, 700));
    CHECK(f.offset_us == raw + 9 && f.window_ns == 500);
    /* the same sample again: no change */
    jack_clock_filter g;
    memset(&g, 0, sizeof g);
    CHECK(jack_clock_add(&g, 0, 0, 0));
    CHECK(g.window_ns == 1);  /* 0 is "none" */
    CHECK(!jack_clock_add(&g, JACK_CLOCK_WINDOW_US, 0, 0));
}

/* ---- The evdev replay through the engine (the Duet) ------------------------------------- */

typedef struct replay {
    easempe_input_event ev[4096];
    size_t n;
    int64_t t_us;
} replay;

static void ev(replay *r, uint16_t type, uint16_t code, int32_t value)
{
    easempe_input_event *e = &r->ev[r->n++];
    e->sec = r->t_us / 1000000;
    e->usec = r->t_us % 1000000;
    e->type = type;
    e->code = code;
    e->value = value;
}

static void syn(replay *r)
{
    ev(r, EV_SYN, SYN_REPORT, 0);
    r->t_us += 10000;  /* the Duet: about 100 Hz */
}

static void duet_info(easempe_device_info *d)
{
    memset(d, 0, sizeof *d);
    d->x_max = 7200;
    d->y_max = 11520;
    d->x_resolution = d->y_resolution = 53;
    d->slots = 10;
    d->pressure_max = 127;
    d->major_max = 255;
    d->has_pressure = 1;
    d->has_major = 1;
    d->minor_max = 255;
    snprintf(d->name, sizeof d->name, "Goodix replay");
}

static easempe *replay_engine(bytes_log *l, table_buf *b)
{
    easempe_config c;
    easempe_config_init(&c);
    c.sink = log_sink;
    c.sink_user = l;
    easempe *e = easempe_create(&c);
    easempe_device_info d;
    duet_info(&d);
    CHECK_EQ(easempe_set_device_info(e, &d), 0);
    CHECK_EQ(easempe_set_table(e, chromatic(b, 12, 6)), 0);
    return e;
}

static void test_replay(void)
{
    table_buf b;
    bytes_log l = {0};
    easempe *e = replay_engine(&l, &b);
    easempe_state st;
    replay r = {.t_us = 5000000};
    /* Portrait, no transform: the grid is the panel. Cell (0, 0) is at the bottom left:
     * x = 300 (1/24 of 7200), y = 11520 * (1 - 1/12) = 10560 */
    ev(&r, EV_ABS, ABS_MT_SLOT, 0);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 41);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 300);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    ev(&r, EV_ABS, ABS_MT_PRESSURE, 51);
    ev(&r, EV_ABS, ABS_MT_TOUCH_MAJOR, 12);
    syn(&r);
    /* disabled: ignored, and still ignored after enabling until it lifts */
    easempe_feed_events(e, r.ev, r.n);
    easempe_enable(e, 1);
    easempe_sync(e);
    LOG_EMPTY(&l);
    easempe_get_state(e, &st);
    CHECK_EQ(st.touch_count, 0);
    CHECK_EQ(st.enabled, 1);
    r.n = 0;
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 900);
    syn(&r);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, -1);
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    LOG_EMPTY(&l);

    /* now a finger lands at cell (0, 0) and a second one in slot 3 at cell (4, 0) in one frame */
    r.n = 0;
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 42);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 300);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    ev(&r, EV_ABS, ABS_MT_SLOT, 3);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 43);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 2700);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    ev(&r, EV_ABS, ABS_MT_PRESSURE, 30);
    syn(&r);
    uint64_t down_time = (uint64_t)r.t_us - 10000;
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    LOG_IS(&l, 0xE1, 0x00, 0x40, 0xB1, 74, 64, 0xD1, 0, 0x91, 48, 100,
           0xE2, 0x00, 0x40, 0xB2, 74, 64, 0xD2, 0, 0x92, 52, 100);
    CHECK_EQ(l.last_time, down_time);  /* the kernel's timestamp */
    easempe_get_state(e, &st);
    CHECK_EQ(st.touch_count, 2);
    CHECK_EQ(st.touches[0].id, 42);
    CHECK_EQ(st.touches[0].raw_pressure, 51);  /* the slot keeps its values */
    CHECK_EQ(st.touches[0].raw_major, 12);
    CHECK_EQ(st.touches[1].id, 43);
    CHECK_EQ(st.touches[1].raw_pressure, 30);
    CHECK_EQ(st.touches[1].raw_minor, -1);
    CHECK_EQ(st.touches[1].from_device, 1);
    CHECK_NEAR(st.touches[1].x, 2700.0 / 7200);

    /* slot 0 glides a cell to the right (600 units) in 4 frames; Y unchanged */
    r.n = 0;
    ev(&r, EV_ABS, ABS_MT_SLOT, 0);
    for (int i = 1; i <= 4; i++) {
        ev(&r, EV_ABS, ABS_MT_POSITION_X, 300 + 150 * i);
        syn(&r);
    }
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    /* 0.25 of a cell: in the band (0.15) + 0.1 / 0.7 semitones; 0.5: half; 0.75: ...; 1: +1 */
    LOG_IS(&l, 0xE1, (uint8_t)((8192 + 24) & 0x7F), (uint8_t)((8192 + 24) >> 7),
           0xE1, (uint8_t)((8192 + 85) & 0x7F), (uint8_t)((8192 + 85) >> 7),
           0xE1, (uint8_t)((8192 + 146) & 0x7F), (uint8_t)((8192 + 146) >> 7),
           0xE1, 0x2B, 0x41);

    /* SYN_DROPPED: the events up to the next SYN_REPORT are lost (no device to resync from) */
    r.n = 0;
    ev(&r, EV_SYN, SYN_DROPPED, 0);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 5000);
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    LOG_EMPTY(&l);
    easempe_stats s;
    easempe_get_stats(e, &s);
    CHECK_EQ(s.syn_dropped, 1);

    /* lift slot 3, the tracking id replaced in slot 0 in one frame (an up, then a down) */
    r.n = 0;
    ev(&r, EV_ABS, ABS_MT_SLOT, 3);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, -1);
    ev(&r, EV_ABS, ABS_MT_SLOT, 0);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 44);
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    LOG_IS(&l, 0x81, 48, 64, 0x82, 52, 64,
           0xE3, 0x00, 0x40, 0xB3, 74, 64, 0xD3, 0, 0x93, 49, 100);  /* 44 at x 900: col 1 */
    easempe_get_state(e, &st);
    CHECK_EQ(st.touch_count, 1);
    CHECK_EQ(st.touches[0].id, 44);

    /* disable: release, the rest values that differ (none: 44 is at rest) */
    easempe_enable(e, 0);
    easempe_sync(e);
    LOG_IS(&l, 0x83, 49, 64);
    easempe_get_state(e, &st);
    CHECK_EQ(st.touch_count, 0);
    CHECK_EQ(st.enabled, 0);

    /* touches through easempe_touch: ignored while disabled */
    easempe_touch(e, EASEMPE_DOWN, 1, 0.5, 0.5, -1, -1);
    easempe_sync(e);
    LOG_EMPTY(&l);
    easempe_enable(e, 1);
    easempe_touch(e, EASEMPE_DOWN, 1, 0.5, 0.5, -1, -1);
    easempe_sync(e);
    CHECK(l.count == 4);
    /* a table swap releases */
    l.len = 0;
    l.count = 0;
    easempe_set_table(e, chromatic(&b, 8, 4));
    easempe_sync(e);
    CHECK(l.count == 1 && l.data[0] == 0x84);
    /* the velocity from the first frame's pressure (the slot's 51 from the first touch) */
    l.len = 0;
    l.count = 0;
    easempe_table *vt = chromatic(&b, 12, 6);
    vt->settings.velocity_source = EASEMPE_VELOCITY_PRESSURE;
    vt->settings.velocity_in_max = 102;
    easempe_set_table(e, vt);
    r.n = 0;
    ev(&r, EV_ABS, ABS_MT_SLOT, 5);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 50);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 300);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    ev(&r, EV_ABS, ABS_MT_PRESSURE, 51);
    syn(&r);
    ev(&r, EV_ABS, ABS_MT_PRESSURE, 102);  /* later frames don't change it */
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);
    easempe_touch(e, EASEMPE_DOWN, 2, 0.5, 0.5, -1, -1);  /* no pressure: the fixed velocity */
    easempe_sync(e);
    CHECK(l.len == 22 && (l.data[8] & 0xF0) == 0x90 && l.data[10] == 64 && l.data[21] == 100);
    easempe_get_state(e, &st);
    CHECK_EQ(st.touches[0].velocity, 64);
    CHECK_EQ(st.touches[0].raw_pressure, 102);
    easempe_midi_message mon[64];
    CHECK(easempe_read_monitor(e, mon, 64) > 20);
    easempe_destroy(e);
}

/* The device input switched off (the Qt touch fallback): the device's touches end and are
 * ignored, easempe_touch plays; on again, a finger already down waits until it lifts */
static void test_device_input(void)
{
    table_buf b;
    bytes_log l = {0};
    easempe *e = replay_engine(&l, &b);
    easempe_state st;
    easempe_enable(e, 1);
    replay r = {.t_us = 1000000};
    ev(&r, EV_ABS, ABS_MT_SLOT, 0);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 7);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 300);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    CHECK_EQ(l.count, 4);
    l.len = 0;
    l.count = 0;
    easempe_set_device_input(e, 0);
    easempe_sync(e);
    LOG_IS(&l, 0x81, 48, 64);
    r.n = 0;
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 900);  /* the held finger moves: ignored */
    syn(&r);
    ev(&r, EV_ABS, ABS_MT_SLOT, 1);          /* a new finger: ignored */
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 8);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 300);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    LOG_EMPTY(&l);
    easempe_touch(e, EASEMPE_DOWN, 1, 0.5, 0.5, -1, -1);  /* the host's touches play */
    easempe_sync(e);
    CHECK_EQ(l.count, 4);
    easempe_get_state(e, &st);
    CHECK_EQ(st.touch_count, 1);
    CHECK_EQ(st.touches[0].from_device, 0);
    l.len = 0;
    l.count = 0;
    easempe_set_device_input(e, 1);
    r.n = 0;
    ev(&r, EV_ABS, ABS_MT_SLOT, 1);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 600);  /* down since before: still ignored */
    syn(&r);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, -1);
    syn(&r);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 9);   /* a new touch in slot 1 plays */
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 300);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    CHECK_EQ(l.count, 4);
    easempe_get_state(e, &st);
    CHECK_EQ(st.touch_count, 2);
    CHECK_EQ(st.touches[1].id, 9);
    easempe_destroy(e);
}

/* ---- Pads ------------------------------------------------------------------------------------ */

/* Two pads side by side on a 2:1 surface: a circle (note 36) and a rounded square (38), with
 * the angle on CC 75 */
static easempe_table *two_pads(table_buf *b, easempe_pad *pads)
{
    easempe_table *t = chromatic(b, 12, 6);
    memset(pads, 0, 2 * sizeof *pads);
    pads[0] = (easempe_pad){.cx = 0.5, .cy = 0.5, .rx = 0.4, .ry = 0.4, .shape = EASEMPE_PAD_ELLIPSE, .note = 36};
    pads[1] = (easempe_pad){.cx = 1.5, .cy = 0.5, .rx = 0.4, .ry = 0.4, .corner = 0.1,
                            .shape = EASEMPE_PAD_ROUNDED, .note = 38};
    t->surface = EASEMPE_SURFACE_PADS;
    t->pad_count = 2;
    t->pads = pads;
    t->pad.aspect = 2.0;
    t->pad.curve = 1.0;
    t->pad.velocity_mode = EASEMPE_PAD_VELOCITY_DISTANCE;
    t->pad.velocity_centre = 127;
    t->pad.velocity_edge = 40;
    t->pad.timbre_centre = 0;
    t->pad.timbre_edge = 127;
    t->pad.angle_cc = 75;
    t->pad.bend_mode = EASEMPE_PAD_BEND_OFF;
    return t;
}

static void test_pads(void)
{
    table_buf b;
    easempe_pad pads[2];
    easempe_table *src = two_pads(&b, pads);
    int err;
    model_table *t = model_table_copy(src, &err);
    CHECK(t != NULL && err == 0);
    double lx, ly;
    CHECK_EQ(pad_hit(t, 0.25, 0.5, &lx, &ly), 0);
    CHECK_NEAR(lx, 0);
    CHECK_EQ(pad_hit(t, 0.75, 0.5, &lx, &ly), 1);
    CHECK_EQ(pad_hit(t, 0.5, 0.5, &lx, &ly), -1);         /* the gap between them */
    CHECK_EQ(pad_hit(t, 0.945, 0.86, &lx, &ly), -1);      /* the rounded corner is cut */
    CHECK_EQ(pad_hit(t, 0.93, 0.86, &lx, &ly), 1);
    CHECK_NEAR(pad_distance(&t->pads[0], NULL, 0.2, 0), 0.5);
    CHECK_NEAR(pad_angle(&t->pads[0], 0, -0.1), M_PI / 2);  /* up: a quarter turn */
    CHECK_EQ(pad_angle_value(M_PI / 2), 32);
    CHECK_EQ(pad_timbre(&t->pad, 0.5), 64);
    CHECK_EQ(pad_timbre(&t->pad, 3), 127);
    CHECK_EQ(pad_velocity(&t->pad, 1), 40);
    /* rotated: a long ellipse turned clockwise by 90 degrees is long along y */
    easempe_pad rot = {.cx = 0.5, .cy = 0.5, .rx = 0.3, .ry = 0.05, .angle = M_PI / 2, .shape = EASEMPE_PAD_ELLIPSE};
    pad_local(&rot, 0.5, 0.75, &lx, &ly);
    CHECK(pad_contains(&rot, NULL, lx, ly));
    pad_local(&rot, 0.75, 0.5, &lx, &ly);
    CHECK(!pad_contains(&rot, NULL, lx, ly));

    /* The model: the strike at half the radius above the centre of pad 0 */
    bytes_log l = {0};
    model m;
    model_init(&m, model_log, &l);
    model_set_table(&m, t);
    model_input(&m, EASEMPE_DOWN, 1, 0.25, 0.3, 0, 0, -1, -1);
    LOG_IS(&l, 0xE1, 0x00, 0x40, 0xB1, 74, 64, 0xD1, 0, 0xB1, 75, 32, 0x91, 36, 84);
    model_input(&m, EASEMPE_MOVE, 1, 0.25, 0.5, 0, 0, -1, -1);  /* to the centre: CC74 0; the angle 0 */
    LOG_IS(&l, 0xB1, 74, 0, 0xB1, 75, 0);
    CHECK_EQ(m.touches[0].pad, 0);
    model_input(&m, EASEMPE_DOWN, 2, 0.5, 0.5, 0, 0, -1, -1);   /* the gap: nothing */
    LOG_EMPTY(&l);
    model_release_all(&m);
    LOG_IS(&l, 0x81, 36, 64, 0xB1, 74, 64);
    model_set_table(&m, NULL);
    free(t);

    /* Bad pad tables */
    pads[1].rx = 0;
    CHECK(model_table_copy(src, &err) == NULL && err == -EINVAL);
    pads[1].rx = 0.4;
    pads[1].note = 128;
    CHECK(model_table_copy(src, &err) == NULL);
    pads[1].note = EASEMPE_NONE;
    src->pad.aspect = 0;
    CHECK(model_table_copy(src, &err) == NULL);
    src->pad.aspect = 2;
    src->surface = 7;
    CHECK(model_table_copy(src, &err) == NULL);
    src->surface = EASEMPE_SURFACE_PADS;
    src->pad_count = 0;
    CHECK(model_table_copy(src, &err) == NULL);
}

/* Polygon pads with their extras (the thunder layout): a square played as a slide along x, a
 * triangle as an XYZ pad, the hit by the polygon distance; a button; bad extras refused */
static void test_pad_polygons(void)
{
    table_buf b;
    easempe_pad pads[3];
    easempe_pad_extra x[3];
    easempe_table *src = two_pads(&b, pads);
    memset(x, 0, sizeof x);
    pads[0] = (easempe_pad){.cx = 0.5, .cy = 0.5, .rx = 0.4, .ry = 0.2, .shape = EASEMPE_PAD_POLYGON, .note = 60};
    x[0].vertex_count = 4;
    const double square[] = {-0.4, -0.2, 0.4, -0.2, 0.4, 0.2, -0.4, 0.2};
    memcpy(x[0].vertices, square, sizeof square);
    x[0].channel = EASEMPE_NONE;
    x[0].cc[0] = x[0].cc[1] = x[0].cc[2] = EASEMPE_NONE;
    x[0].axis[0] = 1.0;
    x[0].along_min = -0.4;
    x[0].along_max = 0.4;
    x[0].across = 0.2;
    pads[1] = (easempe_pad){.cx = 1.5, .cy = 0.5, .rx = 0.3, .ry = 0.3, .shape = EASEMPE_PAD_POLYGON,
                            .note = EASEMPE_NONE};
    x[1].action = EASEMPE_PAD_XYZ;
    x[1].vertex_count = 3;
    const double triangle[] = {0.0, -0.3, 0.3, 0.3, -0.3, 0.3};
    memcpy(x[1].vertices, triangle, sizeof triangle);
    x[1].channel = 2;
    x[1].cc[0] = 16;
    x[1].cc[1] = 17;
    x[1].cc[2] = EASEMPE_NONE;
    pads[2] = (easempe_pad){.cx = 1.0, .cy = 0.9, .rx = 0.05, .ry = 0.05, .shape = EASEMPE_PAD_RECT,
                            .note = EASEMPE_NONE};
    x[2].action = EASEMPE_PAD_BUTTON;
    x[2].channel = 0;
    x[2].cc[0] = 26;
    src->pad_count = 3;
    src->pad_extras = x;
    src->pad.angle_cc = EASEMPE_NONE;
    src->pad.velocity_mode = EASEMPE_PAD_VELOCITY_TOUCH;
    int err;
    model_table *t = model_table_copy(src, &err);
    CHECK(t != NULL && err == 0);
    double lx, ly;
    CHECK_EQ(pad_hit(t, 0.2, 0.5, &lx, &ly), 0);
    CHECK_EQ(pad_hit(t, 0.75, 0.35, &lx, &ly), 1);      /* inside the triangle */
    CHECK_EQ(pad_hit(t, 0.75, 0.15, &lx, &ly), -1);     /* above its tip */
    CHECK_NEAR(polygon_distance(&x[1], 0.0, 0.15, 0.0), 0.5);
    CHECK_NEAR(polygon_distance(&x[0], 0.5, 0.0, 0.1), 1.0);  /* the edge moved out by the margin */
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], &t->extras[0], 0.2, 0.15), 0.75);  /* along x */

    bytes_log l = {0};
    model m;
    model_init(&m, model_log, &l);
    model_set_table(&m, t);
    model_input(&m, EASEMPE_DOWN, 1, 0.05, 0.5, 0, 0, -1, -1);  /* the slide's near end: CC74 0 */
    LOG_IS(&l, 0xE1, 0x00, 0x40, 0xB1, 74, 0, 0xD1, 0, 0x91, 60, 100);
    model_input(&m, EASEMPE_MOVE, 1, 0.45, 0.6, 0, 0, -1, -1);  /* the far end: 127; no bend (off) */
    LOG_IS(&l, 0xB1, 74, 127);
    model_input(&m, EASEMPE_DOWN, 2, 0.75, 0.6, 0, 0, -1, -1);  /* the XYZ pad: X 64, Y 42, no note */
    LOG_IS(&l, 0xB2, 16, 64, 0xB2, 17, 42);
    CHECK_EQ(m.touches[1].note, EASEMPE_NONE);
    model_input(&m, EASEMPE_MOVE, 2, 0.8, 0.6, 0, 0, -1, -1);   /* X only */
    LOG_IS(&l, 0xB2, 16, 85);
    model_input(&m, EASEMPE_UP, 2, 0, 0, 0, 0, -1, -1);          /* no Z sent: nothing */
    LOG_EMPTY(&l);
    model_input(&m, EASEMPE_DOWN, 3, 0.5, 0.9, 0, 0, -1, -1);   /* the button */
    model_input(&m, EASEMPE_UP, 3, 0, 0, 0, 0, -1, -1);
    LOG_IS(&l, 0xB0, 26, 127, 0xB0, 26, 0);
    model_release_all(&m);
    model_set_table(&m, NULL);
    free(t);

    /* Bad extras: a polygon without extras, the centre outside, not convex, too many corners, a
     * slider without an axis, a bad controller */
    src->pad_extras = NULL;
    CHECK(model_table_copy(src, &err) == NULL);
    src->pad_extras = x;
    x[1].vertices[1] = 0.35;  /* the tip below the centre line: the origin outside */
    CHECK(model_table_copy(src, &err) == NULL);
    x[1].vertices[1] = -0.3;
    const double dart[] = {-0.4, -0.2, 0.0, 0.1, 0.4, -0.2, 0.0, 0.2};
    memcpy(x[0].vertices, dart, sizeof dart);
    CHECK(model_table_copy(src, &err) == NULL);
    memcpy(x[0].vertices, square, sizeof square);
    x[0].vertex_count = 9;
    CHECK(model_table_copy(src, &err) == NULL);
    x[0].vertex_count = 4;
    x[2].action = EASEMPE_PAD_SLIDER;
    CHECK(model_table_copy(src, &err) == NULL);
    x[2].action = EASEMPE_PAD_BUTTON;
    x[2].cc[0] = 128;
    CHECK(model_table_copy(src, &err) == NULL);
    x[2].cc[0] = 26;
    t = model_table_copy(src, &err);
    CHECK(t != NULL);
    free(t);
}

/* A detuned pad (the hands' microtonal fields): the note starts bent by the detune, a bend adds
 * to it; out of range is refused */
static void test_pad_detune(void)
{
    table_buf b;
    easempe_pad pads[2];
    easempe_table *src = two_pads(&b, pads);
    pads[0].detune = -2941;  /* 17-TET: 0.2941 semitone below the note */
    src->pad.bend_mode = EASEMPE_PAD_BEND_HORIZONTAL;
    src->pad.bend_range = 1.0;
    int err;
    model_table *t = model_table_copy(src, &err);
    CHECK(t != NULL && err == 0);
    bytes_log l = {0};
    model m;
    model_init(&m, model_log, &l);
    model_set_table(&m, t);
    model_input(&m, EASEMPE_DOWN, 1, 0.25, 0.5, 0, 0, -1, -1);
    CHECK_EQ(m.touches[0].note, 36);
    CHECK_NEAR(m.touches[0].pitch, 36 - 0.2941);
    CHECK_EQ(m.touches[0].bend, model_bend_value(-0.2941, m.bend_range));
    model_input(&m, EASEMPE_MOVE, 1, 0.35, 0.5, 0, 0, -1, -1);  /* half a radius right: +0.5 */
    CHECK_NEAR(m.touches[0].pitch, 36 - 0.2941 + 0.5);
    model_release_all(&m);
    model_set_table(&m, NULL);
    free(t);
    pads[0].detune = EASEMPE_PAD_DETUNE_UNIT + 1;
    CHECK(model_table_copy(src, &err) == NULL);
    pads[0].detune = -EASEMPE_PAD_DETUNE_UNIT;
    t = model_table_copy(src, &err);
    CHECK(t != NULL);
    free(t);
}

/* The hit areas: enlarged fields split by the weighted distance, a background, the reach, the
 * expression's margin (pads.py "hit test", "Expression") */
static void test_pad_hit_areas(void)
{
    table_buf b;
    easempe_pad pads[3];
    easempe_table *src = two_pads(&b, pads);
    pads[2] = (easempe_pad){.cx = 1.0, .cy = 0.5, .rx = 0.9, .ry = 0.45, .shape = EASEMPE_PAD_ELLIPSE, .note = 39,
                            .hit = EASEMPE_PAD_HIT_BACKGROUND};
    src->pad.hit_scale = 1.3;
    src->pad.hit_max = 1.6;
    src->pad.timbre_margin = 0.1;
    int err;
    model_table *t = model_table_copy(src, &err);
    CHECK(t != NULL && err == 0);
    double lx, ly;
    CHECK_EQ(pad_hit(t, 0.5, 0.5, &lx, &ly), 0);          /* the gap's middle: a tie, the first */
    CHECK_EQ(pad_hit(t, 0.505, 0.5, &lx, &ly), 1);        /* nearer the square (max norm) */
    CHECK_NEAR(lx, -0.49);
    CHECK_EQ(pad_hit(t, 0.945, 0.86, &lx, &ly), 1);       /* the rounded corner: in the active area */
    free(t);
    /* With the background: what no active area holds */
    src->pad_count = 3;
    src->pad.hit_scale = 1.2;
    t = model_table_copy(src, &err);
    CHECK(t != NULL && err == 0);
    CHECK_EQ(pad_hit(t, 0.5, 0.5, &lx, &ly), 2);          /* the gap's middle: 1.25 radii from both */
    CHECK_EQ(pad_hit(t, 0.52, 0.5, &lx, &ly), 1);         /* 1.15 radii from the square */
    CHECK_EQ(pad_hit(t, 0.25, 0.97, &lx, &ly), 0);        /* below the circle: 1.175 radii */
    CHECK_EQ(pad_hit(t, 0.25, 1.12, &lx, &ly), 0);        /* 1.55 radii, outside the background: the reach */
    CHECK_EQ(pad_hit(t, 0.25, 1.2, &lx, &ly), -1);        /* 1.75 radii: beyond it */
    CHECK_NEAR(pad_hit_distance(&t->pads[1], NULL, 0.2, -0.36), 0.9);
    /* The expression's distance: to the shape enlarged by the margin (0.4 + 0.1), clamped to 1 */
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], NULL, 0.0, 0.0), 0.0);
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], NULL, 0.4, 0.0), 0.8);    /* the drawn edge */
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], NULL, 0.0, -0.5), 1.0);   /* edge + margin */
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], NULL, 0.7, 0.0), 1.0);    /* beyond: clamped */
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], NULL, 0.2, 0.3), sqrt(0.52));
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[1], NULL, 0.2, -0.45), 0.9);  /* rounded: the max norm */
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[1], NULL, 0.4, 0.4), 0.8);
    free(t);
    /* Margin 0: the drawn shape (the edge's expression at the drawn edge) */
    src->pad.timbre_margin = 0;
    t = model_table_copy(src, &err);
    CHECK(t != NULL && err == 0);
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], NULL, 0.4, 0.0), 1.0);
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], NULL, 0.2, 0.0), 0.5);
    CHECK_NEAR(pad_expression_distance(&t->pad, &t->pads[0], NULL, 0.24, 0.32), pad_distance(&t->pads[0], NULL, 0.24, 0.32));
    free(t);
    /* No reach unless above the scale; negative values are refused */
    src->pad.hit_max = 1.2;
    t = model_table_copy(src, &err);
    CHECK_EQ(pad_hit(t, 0.25, 1.12, &lx, &ly), -1);
    free(t);
    src->pad.hit_scale = -1;
    CHECK(model_table_copy(src, &err) == NULL);
    src->pad.hit_scale = 1.3;
    src->pad.timbre_margin = -0.01;
    CHECK(model_table_copy(src, &err) == NULL);
    src->pad.timbre_margin = 0;
    pads[2].hit = 2;
    CHECK(model_table_copy(src, &err) == NULL);
}

/* The engine thread: the same replay with the thread running */
/* The sample ring: every device frame (also while disabled), the raw values, the model's touch;
 * injected touches with their time (easempe_touch_ex) */
static void test_samples(void)
{
    table_buf b;
    bytes_log l = {0};
    easempe *e = replay_engine(&l, &b);
    easempe_sample smp[16];
    replay r = {.t_us = 7000000};
    ev(&r, EV_ABS, ABS_MT_SLOT, 2);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 5);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 300);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    ev(&r, EV_ABS, ABS_MT_PRESSURE, 51);
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);  /* sampling off: nothing */
    easempe_sync(e);
    CHECK_EQ(easempe_read_samples(e, smp, 16), 0);
    easempe_set_sampling(e, 1);
    r.n = 0;
    ev(&r, EV_ABS, ABS_MT_PRESSURE, 60);
    syn(&r);
    easempe_feed_events(e, r.ev, r.n);  /* disabled: recorded, not playing */
    easempe_enable(e, 1);
    easempe_touch_input t = {.size = sizeof t, .kind = EASEMPE_DOWN, .id = 9, .pressure = 33, .major = 7,
                             .minor = 5, .x = 0.5, .y = 0.5, .time_us = 123456};
    CHECK_EQ(easempe_touch_ex(e, &t), 0);
    t.size = 3;
    CHECK_EQ(easempe_touch_ex(e, &t), -EINVAL);
    easempe_sync(e);
    CHECK_EQ(easempe_read_samples(e, smp, 16), 2);
    CHECK_EQ(smp[0].kind, EASEMPE_MOVE);
    CHECK_EQ(smp[0].slot, 2);
    CHECK_EQ(smp[0].pressure, 60);
    CHECK_EQ(smp[0].time_us, 7010000);
    CHECK(smp[0].flags & EASEMPE_SAMPLE_DEVICE);
    CHECK(smp[0].flags & EASEMPE_SAMPLE_PRESSURE);
    CHECK(!(smp[0].flags & EASEMPE_SAMPLE_MAJOR));
    CHECK(!(smp[0].flags & EASEMPE_SAMPLE_PLAYING));
    CHECK_EQ(smp[1].id, 9);
    CHECK_EQ(smp[1].time_us, 123456);
    CHECK_EQ(smp[1].touch_minor, 5);
    CHECK(smp[1].flags & EASEMPE_SAMPLE_PLAYING);
    CHECK(!(smp[1].flags & EASEMPE_SAMPLE_DEVICE));
    CHECK_EQ(smp[1].note, 48 + 6 + 15);  /* cell (6, 3) */
    CHECK_EQ(l.last_time, 123456);       /* the MIDI carries the touch's time */
    /* a full ring drops (and counts) the newest */
    for (int i = 0; i < EASEMPE_SAMPLE_RING + 5; i++) {
        t.size = sizeof t;
        t.kind = EASEMPE_MOVE;
        CHECK_EQ(easempe_touch_ex(e, &t), 0);
        if (i % 512 == 0)
            easempe_sync(e);
    }
    easempe_sync(e);
    CHECK_EQ(easempe_samples_dropped(e), 5);
    easempe_destroy(e);
}

static void test_replay_threaded(void)
{
    table_buf b;
    bytes_log l = {0};
    easempe *e = replay_engine(&l, &b);
    CHECK_EQ(easempe_start(e), 0);
    easempe_enable(e, 1);
    replay r = {.t_us = 1000000};
    ev(&r, EV_ABS, ABS_MT_SLOT, 0);
    ev(&r, EV_ABS, ABS_MT_TRACKING_ID, 7);
    ev(&r, EV_ABS, ABS_MT_POSITION_X, 300);
    ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560);
    syn(&r);
    for (int i = 0; i < 1000; i++) {  /* more than the queue holds */
        ev(&r, EV_ABS, ABS_MT_POSITION_Y, 10560 - (i % 100));
        syn(&r);
    }
    easempe_feed_events(e, r.ev, r.n);
    easempe_sync(e);
    easempe_stats s;
    easempe_get_stats(e, &s);
    CHECK(s.running);
    CHECK(s.sched_policy == (s.realtime ? 1 : 0));
    CHECK(!s.realtime || s.sched_priority == 60);
    CHECK(s.realtime || s.rt_error != 0);
    CHECK_EQ(s.events_read, r.n);
    easempe_state st;
    easempe_get_state(e, &st);
    CHECK_EQ(st.touch_count, 1);
    CHECK(easempe_state_seq(e) > 10);
    easempe_stop(e);  /* releases */
    /* the Note Off, then CC74 back to 64 (Y had moved) */
    CHECK(l.len >= 6 && l.data[l.len - 6] == 0x81 && l.data[l.len - 3] == 0xB1 && l.data[l.len - 1] == 64);
    easempe_destroy(e);
}

/* ---- Capabilities ------------------------------------------------------------------------ */

#define NL(n) (((n) + sizeof(long) * 8 - 1) / (sizeof(long) * 8))
#define SETB(a, n) ((a)[(n) / (sizeof(long) * 8)] |= 1UL << ((n) % (sizeof(long) * 8)))

static void test_caps(void)
{
    unsigned long props[NL(INPUT_PROP_CNT)] = {0}, abs_bits[NL(ABS_CNT)] = {0}, keys[NL(KEY_CNT)] = {0};
    CHECK(!evdev_caps_match(props, abs_bits, keys));
    SETB(props, INPUT_PROP_DIRECT);
    SETB(abs_bits, ABS_MT_SLOT);
    SETB(abs_bits, ABS_MT_POSITION_X);
    SETB(abs_bits, ABS_MT_POSITION_Y);
    CHECK(evdev_caps_match(props, abs_bits, keys));
    SETB(keys, BTN_TOOL_PEN);
    CHECK(!evdev_caps_match(props, abs_bits, keys));  /* a pen */
    memset(keys, 0, sizeof keys);
    memset(props, 0, sizeof props);
    SETB(props, INPUT_PROP_POINTER);
    CHECK(!evdev_caps_match(props, abs_bits, keys));  /* a touchpad */
}

static void test_list(void)
{
    char dir[] = "/tmp/easempe-test-XXXXXX";
    CHECK(mkdtemp(dir) != NULL);
    easempe_device_entry entries[4];
    CHECK_EQ(evdev_list(dir, entries, 4, 0), 0);  /* empty */
    char path[64];
    snprintf(path, sizeof path, "%s/event3", dir);
    FILE *f = fopen(path, "w");  /* not a device: the ioctls fail, left out */
    fputs("x", f);
    fclose(f);
    CHECK_EQ(evdev_list(dir, entries, 4, 0), 0);
    unlink(path);
    rmdir(dir);
    CHECK(evdev_list("/nonexistent-easempe", entries, 4, 0) < 0);
}

/* ---- The JACK client names (a stub server) ------------------------------------------------- */

typedef struct stub_server {
    int jack2;                  /* refusals as jack2's library reports them: Failure | ServerError */
    int running;
    int broken;                 /* reachable, but it refuses every client */
    const char *taken[12];
    int ntaken;
    int opens, probes, closes;
    char last[80];
} stub_server;

static int stub_taken(const stub_server *s, const char *name)
{
    for (int i = 0; i < s->ntaken; i++)
        if (strcmp(s->taken[i], name) == 0)
            return 1;
    return 0;
}

static void *stub_open(void *ctx, const char *name, int exact, uint32_t *status)
{
    stub_server *s = ctx;
    *status = 0;
    if (exact)
        s->opens++;
    else
        s->probes++;
    if (!s->running) {
        *status = JACK_ST_FAILURE | JACK_ST_SERVER_FAILED;
        return NULL;
    }
    if (s->broken || (exact && stub_taken(s, name))) {
        *status = s->jack2 || s->broken ? JACK_ST_FAILURE | JACK_ST_SERVER_ERROR : JACK_ST_FAILURE | JACK_ST_NAME_NOT_UNIQUE;
        return NULL;
    }
    snprintf(s->last, sizeof s->last, "%s", name);
    return s;
}

static void stub_close(void *ctx, void *client)
{
    stub_server *s = ctx;
    CHECK(client == s);
    s->closes++;
}

static int stub_search(stub_server *s, char *name, uint32_t *status)
{
    jack_open_ops ops = {stub_open, stub_close, s};
    void *client = NULL;
    int err = jack_open_unique(&ops, "ease-mpe-t", &client, name, status);
    CHECK(err == 0 ? client == s : client == NULL);
    return err;
}

static void test_jack_names(void)
{
    char name[80], text[160];
    uint32_t status;
    /* PipeWire / jack1: a taken name says JackNameNotUnique, no probe */
    stub_server pw = {.running = 1, .taken = {"ease-mpe-t", "ease-mpe-t-2"}, .ntaken = 2};
    CHECK_EQ(stub_search(&pw, name, &status), 0);
    CHECK(strcmp(name, "ease-mpe-t-3") == 0 && strcmp(pw.last, "ease-mpe-t-3") == 0);
    CHECK_EQ(status, 0);
    CHECK_EQ(pw.opens, 3);
    CHECK_EQ(pw.probes, 0);
    /* jack2: Failure | ServerError for the taken name; one probe tells it from a broken server */
    stub_server j2 = {.jack2 = 1, .running = 1, .taken = {"ease-mpe-t", "ease-mpe-t-2"}, .ntaken = 2};
    CHECK_EQ(stub_search(&j2, name, &status), 0);
    CHECK(strcmp(name, "ease-mpe-t-3") == 0);
    CHECK_EQ(j2.opens, 3);
    CHECK_EQ(j2.probes, 1);
    CHECK_EQ(j2.closes, 1);  /* the probe */
    /* a free name at once: no probe */
    stub_server free_ = {.jack2 = 1, .running = 1};
    CHECK_EQ(stub_search(&free_, name, &status), 0);
    CHECK(strcmp(name, "ease-mpe-t") == 0);
    CHECK_EQ(free_.probes, 0);
    /* no server */
    stub_server none = {.jack2 = 1};
    CHECK_EQ(stub_search(&none, name, &status), -ENODEV);
    CHECK_EQ(none.opens, 1);
    CHECK_EQ(status, JACK_ST_FAILURE | JACK_ST_SERVER_FAILED);
    jack_error_text(-ENODEV, status, text, sizeof text);
    CHECK(strcmp(text, "server not running (status: failure, server failed)") == 0);
    /* a server that refuses everyone: not a name problem */
    stub_server broken = {.jack2 = 1, .running = 1, .broken = 1};
    CHECK_EQ(stub_search(&broken, name, &status), -EIO);
    CHECK_EQ(broken.opens, 1);
    CHECK_EQ(broken.probes, 1);
    CHECK_EQ(broken.closes, 0);
    jack_error_text(-EIO, status, text, sizeof text);
    CHECK(strcmp(text, "the server refused the client (status: failure, server error)") == 0);
    /* every name taken, both kinds of server */
    for (int kind = 0; kind < 2; kind++) {
        stub_server all = {.jack2 = kind, .running = 1,
                           .taken = {"ease-mpe-t", "ease-mpe-t-2", "ease-mpe-t-3", "ease-mpe-t-4", "ease-mpe-t-5",
                                     "ease-mpe-t-6", "ease-mpe-t-7", "ease-mpe-t-8", "ease-mpe-t-9"},
                           .ntaken = 9};
        CHECK_EQ(stub_search(&all, name, &status), -EBUSY);
        CHECK_EQ(all.opens, JACK_NAME_TRIES);
        CHECK_EQ(all.probes, kind);
        CHECK(status & JACK_ST_NAME_NOT_UNIQUE);
    }
    /* the texts */
    CHECK_EQ(jack_error_text(0, 0x21, text, sizeof text), 0);
    CHECK(text[0] == 0);
    jack_error_text(-EBUSY, JACK_ST_FAILURE | JACK_ST_NAME_NOT_UNIQUE, text, sizeof text);
    CHECK(strcmp(text, "every client name taken (the base and -2 ... -9) (status: failure, name not unique)") == 0);
    jack_error_text(-ESHUTDOWN, 0, text, sizeof text);
    CHECK(strcmp(text, "the server shut down") == 0);
    /* truncation: as snprintf */
    char small[8];
    size_t need = jack_error_text(-ENODEV, JACK_ST_FAILURE | JACK_ST_SERVER_FAILED, small, sizeof small);
    CHECK_EQ(need, strlen("server not running (status: failure, server failed)"));
    CHECK(strcmp(small, "server ") == 0);
    CHECK(easempe_jack_error_text(-ENOTSUP, 0, text, sizeof text) > 0 && strstr(text, "without JACK") != NULL);
}

int main(void)
{
    test_ring();
    test_ring_threads();
    test_voices();
    test_encoding();
    test_in_tune();
    test_velocity();
    test_mapping();
    test_model_z();
    test_model_mpe();
    test_model_channel();
    test_transform();
    test_jack_place();
    test_jack_clock();
    test_jack_names();
    test_caps();
    test_list();
    test_pads();
    test_pad_detune();
    test_pad_polygons();
    test_pad_hit_areas();
    test_replay();
    test_device_input();
    test_samples();
    test_replay_threaded();
    printf("%d checks, %d failed\n", checks, failures);
    return failures ? 1 : 0;
}
