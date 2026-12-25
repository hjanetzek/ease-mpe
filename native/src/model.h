/* The playing model: ease_mpe.instrument.Instrument with MpeOut / ChannelOut / MuteOut and the
 * VoiceAllocator, on a cell table. Single-threaded and deterministic: the engine thread (or the
 * test) owns it. Messages go to an emit callback.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef EASEMPE_MODEL_H
#define EASEMPE_MODEL_H

#include <stdint.h>

#include "easempe.h"

#define BEND_CENTRE 8192
#define BEND_MAX 16383
#define TIMBRE_REST 64
#define CC_TIMBRE 74
#define CC_ALL_NOTES_OFF 123
#define RPN_BEND_RANGE 0
#define RPN_MCM 6

typedef void (*model_emit_fn)(void *user, const uint8_t *data, uint32_t len);

/* The table, owned (one allocation: the struct, then the cells, then the row notes). */
typedef struct model_table {
    int32_t columns, rows, key_min, key_count, period_keys;
    double period;
    easempe_settings s;
    easempe_cell *cells;
    double *row_notes;
    int32_t surface;
    int32_t pad_count;
    easempe_pad *pads;
    easempe_pad_extra *extras;  /* NULL, or pad_count (the table's pad_extras) */
    easempe_pad_settings pad;
    int32_t has_expr;           /* the table had an expression (else the velocity_source fields) */
    easempe_expression expr;
    int32_t has_glide;          /* the table had glide steps */
    easempe_glide glide;
} model_table;

/* A contact's raw values at an event (-1 unknown) */
typedef struct model_raw {
    int32_t pressure, major, minor;
} model_raw;

typedef struct model_voice {
    int32_t key;
    int32_t channel;
    uint64_t started;
} model_voice;

typedef struct model_voices {
    int32_t channels[16];
    int32_t n;
    int64_t released[16];       /* per index in channels: the release's sequence, -1 never */
    model_voice active[16];
    int32_t nactive;
    uint64_t seq;
} model_voices;

typedef struct model_sounding {
    int32_t key, chan, note;
    int32_t bend, timbre, pressure, extra;  /* channel mode: the held note's expression */
} model_sounding;

typedef struct model_touch {
    int32_t id, col, row, channel, note, velocity, bend, timbre, pressure, stolen, from_device;
    int32_t raw_pressure, raw_major, raw_minor;
    int32_t pad;                /* pads: the landing pad, else -1; u0 / r0 are its frame's lx0 / ly0 */
    double u0, r0, x0, y0, x, y, pitch;
    double distance0, distance, angle;  /* pads: the distance d (unclamped), the angle */
    double expression0;         /* pads: the expression's distance at the strike (e0) */
    double expression;          /* pads: e now */
    int32_t z;                  /* Z's value, -1 none */
    int32_t extra;              /* the extra controller's value (the pads' angle, Z's CC), -1 none */
    double z_level;             /* Z's smoothed level, -1 none */
    uint64_t z_time;            /* the time of Z's last value */
    uint64_t down_time_us;
    int32_t glide;              /* the glide steps follow this touch */
    int64_t q_index;            /* the glide: the nearest step */
    double q_ref, q_out, q_rate;  /* the origin, the pitch played, the slew's rate (semitones / ms; 0 none) */
    uint64_t q_time;            /* the touch's previous event */
    int32_t nsent;              /* a controller pad's touch (note EASEMPE_NONE): its values, 0 silent */
    int32_t sent[3];            /* the values it sent last, NONE: none */
} model_touch;

enum { OUT_MUTE = 0, OUT_MPE = 1, OUT_CHANNEL = 2 };

typedef struct model {
    const model_table *table;   /* NULL: nothing playable, touches ignored */
    int out_kind;
    int32_t bend_range;
    model_voices voices;
    int32_t last[16][4];        /* the expression sent per channel (bend, CC74, pressure, extra), -1 none */
    int32_t extra_cc;           /* the pads' angle CC, -1 none */
    /* MPE: the notes on, in Note On order; channel mode: the held notes, latest last */
    model_sounding sounding[EASEMPE_MAX_TOUCHES];
    int32_t nsounding;
    int32_t note_count[128];    /* channel mode */
    model_touch touches[EASEMPE_MAX_TOUCHES];  /* in touch-down order */
    int32_t ntouches;
    model_emit_fn emit;
    void *emit_user;
} model;

/* Python's round(): ties to even. */
long model_round(double v);
int32_t model_bend_value(double semitones, int32_t bend_range);
double model_glide(const model_table *t, int32_t row, double v);
/* Glide steps (easempe_glide): the pitch p on the grid with the origin ref, *index its nearest step */
double glide_quantize(const easempe_glide *g, double p, double ref, int64_t *index);
double model_note_at(const model_table *t, int32_t row, int32_t key);

/* Pads (ease_mpe/pads.py) */
/* The pad's extra (polygon, action, slide) on this table, NULL if none */
const easempe_pad_extra *pad_extra(const model_table *t, int i);
void pad_local(const easempe_pad *p, double px, double py, double *lx, double *ly);
/* x: the pad's extra or NULL (the polygon's corners) */
int pad_contains(const easempe_pad *p, const easempe_pad_extra *x, double lx, double ly);
double polygon_distance(const easempe_pad_extra *x, double lx, double ly, double margin);
/* The pad hit at grid position (x, y) (easempe.h, easempe_pad), -1 none; *lx / *ly in its frame. */
int pad_hit(const model_table *t, double x, double y, double *lx, double *ly);
double pad_distance(const easempe_pad *p, const easempe_pad_extra *x, double lx, double ly);
double pad_hit_distance(const easempe_pad *p, const easempe_pad_extra *x, double lx, double ly);
/* The expression's distance e: to the shape enlarged by timbre_margin, clamped to 1; a slide
 * pad's position along it */
double pad_expression_distance(const easempe_pad_settings *s, const easempe_pad *p, const easempe_pad_extra *x,
                               double lx, double ly);
double pad_angle(const easempe_pad *p, double lx, double ly);
int32_t pad_timbre(const easempe_pad_settings *s, double d);
int32_t pad_velocity(const easempe_pad_settings *s, double d);
int32_t pad_angle_value(double a);
double pad_bend(const easempe_pad_settings *s, const easempe_pad *p, const easempe_pad_extra *x, double lx0,
                double ly0, double d0, double lx, double ly, double d);

void model_init(model *m, model_emit_fn emit, void *user);
/* Swap the table: release_all on the old one, then fresh voices and expression memory. */
void model_set_table(model *m, const model_table *table);
/* Returns 1 if the touches changed (for the drawing state). */
/* pressure / size: the raw ABS_MT_PRESSURE / TOUCH_MAJOR at this event (-1 unknown), for the
 * velocity of a landing. */
int model_input(model *m, int kind, int32_t id, double x, double y, int from_device, uint64_t time_us,
                int32_t pressure, int32_t size);
/* model_input with the contact's raw values (the minor too, for Z and the velocity); raw NULL:
 * none known. */
int model_input_ex(model *m, int kind, int32_t id, double x, double y, int from_device, uint64_t time_us,
                   const model_raw *raw);
/* The Note On velocity of a landing by easempe_settings.velocity_source (a table without an
 * expression; Instrument._velocity). */
int32_t model_velocity(const easempe_settings *s, int32_t pressure, int32_t size);
/* The Note On velocity of a landing on this table (its expression's velocity mapping, else as
 * model_velocity). */
int32_t model_table_velocity(const model_table *t, const model_raw *raw);

/* The expression mapping (expression.py) */
/* The source's raw value: 1 and *value, 0 if unknown */
int model_raw_value(int32_t source, const model_raw *raw, double *value);
double model_map_level(const easempe_mapping *map, double raw);
int32_t model_map_output(const easempe_mapping *map, double level);
void model_release_all(model *m);
void model_reset(model *m);
void model_start(model *m);
int model_playable(const model *m);

/* Voices (voices.py) */
void voices_init(model_voices *v, const int32_t *channels, int32_t n);
/* The channel for key; *stolen_key the stolen voice's key, *stolen 1 if one was stolen. */
int32_t voices_allocate(model_voices *v, int32_t key, int *stolen, int32_t *stolen_key);
void voices_release(model_voices *v, int32_t key);

/* Table checks and copies: NULL and *err (negative errno) on a bad table. */
model_table *model_table_copy(const easempe_table *src, int *err);

/* Encoders (output.py's MidiOut defaults); return the length. */
uint32_t midi_note_on(uint8_t *b, int chan, int note, int velocity);
uint32_t midi_note_off(uint8_t *b, int chan, int note, int velocity);
uint32_t midi_pitch_bend(uint8_t *b, int chan, int value);
uint32_t midi_cc(uint8_t *b, int chan, int controller, int value);
uint32_t midi_channel_pressure(uint8_t *b, int chan, int value);

#endif
