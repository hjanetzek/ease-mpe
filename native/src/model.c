/* The playing model, a line-by-line port of ease_mpe/instrument.py, mpe_out.py and voices.py.
 * Keep it in step with them: tests/test_native.py compares the MIDI bytes of both.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "model.h"

#include <errno.h>
#include <math.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#define NONE INT32_MIN  /* Python's None for the expression arguments */

/* ---- Encoders (output.py) ---------------------------------------------------------------- */

static int clamp7(int v) { return v < 0 ? 0 : v > 127 ? 127 : v; }

uint32_t midi_note_on(uint8_t *b, int chan, int note, int velocity)
{
    int v = clamp7(velocity);
    b[0] = (uint8_t)(0x90 | chan);
    b[1] = (uint8_t)clamp7(note);
    b[2] = (uint8_t)(v < 1 ? 1 : v);
    return 3;
}

uint32_t midi_note_off(uint8_t *b, int chan, int note, int velocity)
{
    b[0] = (uint8_t)(0x80 | chan);
    b[1] = (uint8_t)clamp7(note);
    b[2] = (uint8_t)clamp7(velocity);
    return 3;
}

uint32_t midi_pitch_bend(uint8_t *b, int chan, int value)
{
    value = value < 0 ? 0 : value > BEND_MAX ? BEND_MAX : value;
    b[0] = (uint8_t)(0xE0 | chan);
    b[1] = (uint8_t)(value & 0x7F);
    b[2] = (uint8_t)(value >> 7);
    return 3;
}

uint32_t midi_cc(uint8_t *b, int chan, int controller, int value)
{
    b[0] = (uint8_t)(0xB0 | chan);
    b[1] = (uint8_t)clamp7(controller);
    b[2] = (uint8_t)clamp7(value);
    return 3;
}

uint32_t midi_channel_pressure(uint8_t *b, int chan, int value)
{
    b[0] = (uint8_t)(0xD0 | chan);
    b[1] = (uint8_t)clamp7(value);
    return 2;
}

static void send_note_on(model *m, int chan, int note, int velocity)
{
    uint8_t b[3];
    m->emit(m->emit_user, b, midi_note_on(b, chan, note, velocity));
}

static void send_note_off(model *m, int chan, int note, int velocity)
{
    uint8_t b[3];
    m->emit(m->emit_user, b, midi_note_off(b, chan, note, velocity));
}

static void send_cc(model *m, int chan, int controller, int value)
{
    uint8_t b[3];
    m->emit(m->emit_user, b, midi_cc(b, chan, controller, value));
}

static void send_rpn(model *m, int chan, int number, int msb, int lsb)
{
    send_cc(m, chan, 101, number >> 7);
    send_cc(m, chan, 100, number & 0x7F);
    send_cc(m, chan, 6, msb);
    if (lsb != NONE)
        send_cc(m, chan, 38, lsb);
    send_cc(m, chan, 101, 127);
    send_cc(m, chan, 100, 127);
}

/* ---- Numbers ------------------------------------------------------------------------------ */

long model_round(double v)
{
    return (long)nearbyint(v);  /* the default rounding mode: ties to even, as Python's round */
}

int32_t model_bend_value(double semitones, int32_t bend_range)
{
    long value = BEND_CENTRE + model_round(semitones / (double)bend_range * BEND_CENTRE);
    return (int32_t)(value < 0 ? 0 : value > BEND_MAX ? BEND_MAX : value);
}

double model_note_at(const model_table *t, int32_t row, int32_t key)
{
    int64_t i = (int64_t)key - t->key_min;
    double shift = 0;
    if (i < 0) {
        int64_t n = (-i + t->period_keys - 1) / t->period_keys;
        i += n * t->period_keys;
        shift = -(double)n * t->period;
    } else if (i >= t->key_count) {
        int64_t n = (i - t->key_count) / t->period_keys + 1;
        i -= n * t->period_keys;
        shift = (double)n * t->period;
    }
    return t->row_notes[(size_t)row * (size_t)t->key_count + (size_t)i] + shift;
}

/* instrument.glide_curve */
double model_glide(const model_table *t, int32_t row, double v)
{
    if (!(v > -1e6))  /* far off the grid (and NaN): the bend clamps there anyway */
        v = -1e6;
    else if (v > 1e6)
        v = 1e6;
    double fbase = floor(v);
    double frac = v - fbase;
    int32_t base = (int32_t)fbase;
    double low = model_note_at(t, row, base);
    double in_tune = t->s.in_tune;
    double half = in_tune / 2;
    if (frac <= half)
        return low;
    double high = model_note_at(t, row, base + 1);
    if (frac >= 1 - half)
        return high;
    return low + (high - low) * (frac - half) / (1 - in_tune);
}

/* ---- Voices (voices.py) -------------------------------------------------------------------- */

void voices_init(model_voices *v, const int32_t *channels, int32_t n)
{
    memset(v, 0, sizeof *v);
    v->n = n;
    for (int32_t i = 0; i < n; i++) {
        v->channels[i] = channels[i];
        v->released[i] = -1;
    }
}

int32_t voices_allocate(model_voices *v, int32_t key, int *stolen, int32_t *stolen_key)
{
    int32_t channel = -1;
    int best = -1;
    *stolen = 0;
    for (int32_t i = 0; i < v->n; i++) {
        int busy = 0;
        for (int32_t a = 0; a < v->nactive; a++)
            if (v->active[a].channel == v->channels[i])
                busy = 1;
        if (busy)
            continue;
        if (best < 0 || v->released[i] < v->released[best])
            best = i;  /* ties keep the lower index: the channel order */
    }
    if (best >= 0) {
        channel = v->channels[best];
    } else {
        int oldest = 0;
        for (int32_t a = 1; a < v->nactive; a++)
            if (v->active[a].started < v->active[oldest].started)
                oldest = a;
        *stolen = 1;
        *stolen_key = v->active[oldest].key;
        channel = v->active[oldest].channel;
        v->active[oldest] = v->active[--v->nactive];
    }
    model_voice *voice = &v->active[v->nactive++];
    voice->key = key;
    voice->channel = channel;
    voice->started = ++v->seq;
    return channel;
}

void voices_release(model_voices *v, int32_t key)
{
    for (int32_t a = 0; a < v->nactive; a++) {
        if (v->active[a].key != key)
            continue;
        int32_t channel = v->active[a].channel;
        v->active[a] = v->active[--v->nactive];
        v->seq++;
        for (int32_t i = 0; i < v->n; i++)
            if (v->channels[i] == channel)
                v->released[i] = (int64_t)v->seq;
        return;
    }
}

/* ---- The expression memory (mpe_out._Expression) ------------------------------------------ */

static void expr_clear(model *m)
{
    for (int c = 0; c < 16; c++)
        m->last[c][0] = m->last[c][1] = m->last[c][2] = m->last[c][3] = -1;
}

static void expr_send(model *m, int chan, int32_t bend, int32_t timbre, int32_t pressure, int32_t extra, int force)
{
    int32_t *last = m->last[chan];
    uint8_t b[3];
    if (bend != NONE && (force || last[0] != bend)) {
        last[0] = bend;
        m->emit(m->emit_user, b, midi_pitch_bend(b, chan, bend));
    }
    if (timbre != NONE && (force || last[1] != timbre)) {
        last[1] = timbre;
        m->emit(m->emit_user, b, midi_cc(b, chan, CC_TIMBRE, timbre));
    }
    if (pressure != NONE && (force || last[2] != pressure)) {
        last[2] = pressure;
        m->emit(m->emit_user, b, midi_channel_pressure(b, chan, pressure));
    }
    if (extra != NONE && m->extra_cc >= 0 && (force || last[3] != extra)) {
        last[3] = extra;
        m->emit(m->emit_user, b, midi_cc(b, chan, m->extra_cc, extra));
    }
}

/* ---- The output modes (mpe_out.py) -------------------------------------------------------- */

static int find_sounding(const model *m, int32_t key)
{
    for (int i = 0; i < m->nsounding; i++)
        if (m->sounding[i].key == key)
            return i;
    return -1;
}

static void remove_sounding(model *m, int i)
{
    memmove(&m->sounding[i], &m->sounding[i + 1], (size_t)(m->nsounding - i - 1) * sizeof m->sounding[0]);
    m->nsounding--;
}

/* note_on: the channel (EASEMPE_NONE when mute); *stolen_key the stolen note's key or NONE. */
static int32_t out_note_on(model *m, int32_t key, int note, int velocity, int32_t bend, int32_t timbre,
                           int32_t pressure, int32_t extra, int32_t *stolen_key)
{
    *stolen_key = NONE;
    if (m->out_kind == OUT_MPE) {
        int stolen;
        int32_t skey;
        int32_t chan = voices_allocate(&m->voices, key, &stolen, &skey);
        if (stolen) {
            *stolen_key = skey;
            int i = find_sounding(m, skey);
            if (i >= 0) {
                model_sounding old = m->sounding[i];
                remove_sounding(m, i);
                send_note_off(m, old.chan, old.note, 64);
            }
        }
        expr_send(m, chan, bend, timbre, pressure, extra, 1);
        send_note_on(m, chan, note, velocity);
        model_sounding *s = &m->sounding[m->nsounding++];
        s->key = key;
        s->chan = chan;
        s->note = note;
        return chan;
    }
    if (m->out_kind == OUT_CHANNEL) {
        int32_t chan = m->table->s.channel;
        int i = find_sounding(m, key);
        if (i >= 0)
            remove_sounding(m, i);
        model_sounding *s = &m->sounding[m->nsounding++];
        s->key = key;
        s->chan = chan;
        s->note = note;
        s->bend = bend;
        s->timbre = timbre;
        s->pressure = pressure;
        s->extra = extra;
        expr_send(m, chan, bend, timbre, pressure, extra, 0);
        if (m->note_count[note] == 0)
            send_note_on(m, chan, note, velocity);
        m->note_count[note]++;
        return chan;
    }
    return EASEMPE_NONE;
}

static void out_update(model *m, int32_t key, int32_t bend, int32_t timbre, int32_t pressure, int32_t extra)
{
    int i = find_sounding(m, key);
    if (i < 0)
        return;
    if (m->out_kind == OUT_MPE) {
        expr_send(m, m->sounding[i].chan, bend, timbre, pressure, extra, 0);
    } else if (m->out_kind == OUT_CHANNEL) {
        model_sounding *s = &m->sounding[i];
        if (bend != NONE)
            s->bend = bend;
        if (timbre != NONE)
            s->timbre = timbre;
        if (pressure != NONE)
            s->pressure = pressure;
        if (extra != NONE)
            s->extra = extra;
        if (i == m->nsounding - 1)
            expr_send(m, s->chan, bend, timbre, pressure, extra, 0);
    }
}

static void out_note_off(model *m, int32_t key)
{
    int i = find_sounding(m, key);
    if (m->out_kind == OUT_MPE) {
        if (i >= 0) {
            model_sounding s = m->sounding[i];
            remove_sounding(m, i);
            send_note_off(m, s.chan, s.note, 64);
        }
        voices_release(&m->voices, key);
    } else if (m->out_kind == OUT_CHANNEL) {
        if (i < 0)
            return;
        int latest = i == m->nsounding - 1;
        model_sounding s = m->sounding[i];
        remove_sounding(m, i);
        int count = (m->note_count[s.note] ? m->note_count[s.note] : 1) - 1;
        if (count <= 0) {
            m->note_count[s.note] = 0;
            send_note_off(m, s.chan, s.note, 64);
        } else {
            m->note_count[s.note] = count;
        }
        if (latest) {
            if (m->nsounding > 0) {
                model_sounding *n = &m->sounding[m->nsounding - 1];
                expr_send(m, s.chan, n->bend, n->timbre, n->pressure, n->extra, 0);
            } else {
                expr_send(m, s.chan, BEND_CENTRE, TIMBRE_REST, 0, NONE, 0);
            }
        }
    }
}

static void out_all_off(model *m)
{
    while (m->nsounding > 0 && m->out_kind != OUT_MUTE)
        out_note_off(m, m->sounding[0].key);
}

void model_start(model *m)
{
    const model_table *t = m->table;
    if (t == NULL || m->out_kind == OUT_MUTE)
        return;
    expr_clear(m);
    const easempe_settings *s = &t->s;
    if (!s->send_config)
        return;
    if (m->out_kind == OUT_MPE) {
        if (s->mcm_size != EASEMPE_NONE)
            send_rpn(m, s->master, RPN_MCM, s->mcm_size, NONE);
        for (int i = 0; i < s->member_count; i++)
            send_rpn(m, s->members[i], RPN_BEND_RANGE, s->bend_range, 0);
        if (s->master != EASEMPE_NONE)
            send_rpn(m, s->master, RPN_BEND_RANGE, s->master_bend_range, 0);
    } else {
        send_rpn(m, s->channel, RPN_BEND_RANGE, s->channel_bend_range, 0);
    }
}

/* ---- Pads (pads.py: the same formulas in the same order) ------------------------------------ */

/* ABI 2: the hit test's fields took reserved space, the sizes stay */
_Static_assert(sizeof(easempe_pad) == 64, "easempe_pad: ABI 2 size");
_Static_assert(sizeof(easempe_pad_settings) == 88, "easempe_pad_settings: ABI 2 size");
/* ABI 2: the expression, the sample ring and the device's width / orientation took reserved space */
/* The table holds pointers: its size depends on the data model (64-bit 368; 32-bit 360 with
 * doubles aligned to 8 as on armv7, 352 with doubles aligned to 4 as on i686) */
_Static_assert(sizeof(easempe_table) == (sizeof(void *) == 8 ? 368 : _Alignof(double) == 8 ? 360 : 352),
               "easempe_table: ABI 2 size");
_Static_assert(offsetof(easempe_table, expression) % sizeof(void *) == 0, "easempe_table.expression: aligned");
_Static_assert(offsetof(easempe_table, pad_extras) % sizeof(void *) == 0, "easempe_table.pad_extras: aligned");
_Static_assert(sizeof(easempe_pad_extra) == 232, "easempe_pad_extra: size");
_Static_assert(offsetof(easempe_table, glide) == offsetof(easempe_table, pad_extras) + sizeof(void *),
               "easempe_table.glide: took reserved space");
_Static_assert(sizeof(easempe_glide) == 1104, "easempe_glide: size");
_Static_assert(sizeof(easempe_touch_state) == 144, "easempe_touch_state: ABI 2 size");
_Static_assert(offsetof(easempe_touch_state, pitch) == 72, "easempe_touch_state: extra took reserved space");
_Static_assert(sizeof(easempe_device_info) == 472, "easempe_device_info: ABI 2 size");
_Static_assert(sizeof(easempe_stats) == 176 && offsetof(easempe_stats, jack_client) == 112,
               "easempe_stats: ABI 2 size (the clock offset took reserved space)");
_Static_assert(offsetof(easempe_stats, jack_clock_offset_us) % 8 == 0, "easempe_stats.jack_clock_offset_us: aligned");

const easempe_pad_extra *pad_extra(const model_table *t, int i)
{
    return t->extras != NULL ? &t->extras[i] : NULL;
}

static int pad_slides(const easempe_pad_extra *x)
{
    return x != NULL && (x->axis[0] != 0 || x->axis[1] != 0);
}

/* pads.py polygon_distance */
double polygon_distance(const easempe_pad_extra *x, double lx, double ly, double margin)
{
    int n = x->vertex_count;
    double h = 0;
    for (int i = 0; i < n; i++) {
        int j = i + 1 < n ? i + 1 : 0;
        double x0 = x->vertices[2 * i], y0 = x->vertices[2 * i + 1];
        double x1 = x->vertices[2 * j], y1 = x->vertices[2 * j + 1];
        double nx = y1 - y0;
        double ny = x0 - x1;
        double c = nx * x0 + ny * y0;
        if (c < 0) {
            nx = -nx;
            ny = -ny;
            c = -c;
        }
        double v = (nx * lx + ny * ly) / (c + margin * sqrt(nx * nx + ny * ny));
        if (i == 0 || v > h)
            h = v;
    }
    return h;
}

/* pads.py along */
static double pad_along(const easempe_pad_extra *x, double lx, double ly)
{
    double t = (x->axis[0] * lx + x->axis[1] * ly - x->along_min) / (x->along_max - x->along_min);
    return t < 0.0 ? 0.0 : t > 1.0 ? 1.0 : t;
}

/* pads.py across */
static double pad_across(const easempe_pad_extra *x, double lx, double ly)
{
    return (x->axis[0] * ly - x->axis[1] * lx) / x->across;
}

void pad_local(const easempe_pad *p, double px, double py, double *lx, double *ly)
{
    double dx = px - p->cx;
    double dy = py - p->cy;
    double c = cos(p->angle);
    double s = sin(p->angle);
    *lx = c * dx + s * dy;
    *ly = -s * dx + c * dy;
}

int pad_contains(const easempe_pad *p, const easempe_pad_extra *x, double lx, double ly)
{
    if (p->shape == EASEMPE_PAD_POLYGON)
        return polygon_distance(x, lx, ly, 0.0) <= 1.0;
    if (p->shape == EASEMPE_PAD_ELLIPSE) {
        double u = lx / p->rx;
        double v = ly / p->ry;
        return u * u + v * v <= 1.0;
    }
    double ax = fabs(lx);
    double ay = fabs(ly);
    if (ax > p->rx || ay > p->ry)
        return 0;
    if (p->shape == EASEMPE_PAD_ROUNDED && p->corner > 0) {
        double ex = ax - (p->rx - p->corner);
        double ey = ay - (p->ry - p->corner);
        if (ex > 0 && ey > 0)
            return ex * ex + ey * ey <= p->corner * p->corner;
    }
    return 1;
}

double pad_hit_distance(const easempe_pad *p, const easempe_pad_extra *x, double lx, double ly)
{
    if (p->shape == EASEMPE_PAD_POLYGON)
        return polygon_distance(x, lx, ly, 0.0);
    if (p->shape == EASEMPE_PAD_ELLIPSE) {
        double u = lx / p->rx;
        double v = ly / p->ry;
        return sqrt(u * u + v * v);
    }
    double u = fabs(lx) / p->rx;
    double v = fabs(ly) / p->ry;
    return u >= v ? u : v;  /* Python's max(u, v) */
}

/* PadSurface.hit */
int pad_hit(const model_table *t, double x, double y, double *lx, double *ly)
{
    const easempe_pad_settings *s = &t->pad;
    double px = x * s->aspect;
    double scale = s->hit_scale > 1.0 ? s->hit_scale : 1.0;  /* max(1.0, hit_scale) */
    int best = -1, near = -1;
    double best_h = 0, near_h = 0, best_lx = 0, best_ly = 0, near_lx = 0, near_ly = 0;
    for (int i = 0; i < t->pad_count; i++) {
        const easempe_pad *p = &t->pads[i];
        if (p->hit == EASEMPE_PAD_HIT_BACKGROUND)
            continue;
        const easempe_pad_extra *x = pad_extra(t, i);
        double u, v;
        pad_local(p, px, y, &u, &v);
        double h = pad_hit_distance(p, x, u, v);
        if ((pad_contains(p, x, u, v) || (scale > 1.0 && h <= scale)) && (best < 0 || h < best_h)) {
            best = i;
            best_h = h;
            best_lx = u;
            best_ly = v;
        }
        if (near < 0 || h < near_h) {
            near = i;
            near_h = h;
            near_lx = u;
            near_ly = v;
        }
    }
    if (best >= 0) {
        *lx = best_lx;
        *ly = best_ly;
        return best;
    }
    for (int i = 0; i < t->pad_count; i++) {
        const easempe_pad *p = &t->pads[i];
        if (p->hit != EASEMPE_PAD_HIT_BACKGROUND)
            continue;
        pad_local(p, px, y, lx, ly);
        if (pad_contains(p, pad_extra(t, i), *lx, *ly))
            return i;
    }
    if (near >= 0 && s->hit_max > scale && near_h <= s->hit_max) {
        *lx = near_lx;
        *ly = near_ly;
        return near;
    }
    return -1;
}

double pad_distance(const easempe_pad *p, const easempe_pad_extra *x, double lx, double ly)
{
    if (p->shape == EASEMPE_PAD_POLYGON)
        return polygon_distance(x, lx, ly, 0.0);
    double u = lx / p->rx;
    double v = ly / p->ry;
    return sqrt(u * u + v * v);
}

double pad_angle(const easempe_pad *p, double lx, double ly)
{
    double u = lx / p->rx;
    double v = ly / p->ry;
    double a = atan2(-v, u);
    if (a < 0)
        a += 2 * M_PI;
    return a;
}

double pad_expression_distance(const easempe_pad_settings *s, const easempe_pad *p, const easempe_pad_extra *x,
                               double lx, double ly)
{
    if (pad_slides(x))
        return pad_along(x, lx, ly);
    if (p->shape == EASEMPE_PAD_POLYGON) {
        double e = polygon_distance(x, lx, ly, s->timbre_margin);
        return e < 1.0 ? e : 1.0;
    }
    double u = lx / (p->rx + s->timbre_margin);
    double v = ly / (p->ry + s->timbre_margin);
    double e;
    if (p->shape == EASEMPE_PAD_ELLIPSE) {
        e = sqrt(u * u + v * v);
    } else {
        double au = fabs(u), av = fabs(v);
        e = av > au ? av : au;  /* Python's max(abs(u), abs(v)) */
    }
    return e < 1.0 ? e : 1.0;  /* pads.py expression_distance */
}

/* ---- The expression mapping (expression.py: the same formulas in the same order) ---------- */

int model_raw_value(int32_t source, const model_raw *raw, double *value)
{
    int32_t v;
    switch (source) {
    case EASEMPE_SOURCE_PRESSURE: v = raw->pressure; break;
    case EASEMPE_SOURCE_MAJOR: v = raw->major; break;
    case EASEMPE_SOURCE_MINOR: v = raw->minor; break;
    case EASEMPE_SOURCE_AREA:
        if (raw->major < 0)
            return 0;
        *value = (double)raw->major * (double)(raw->minor >= 0 ? raw->minor : raw->major);
        return 1;
    default: return 0;
    }
    if (v < 0)
        return 0;
    *value = (double)v;
    return 1;
}

double model_map_level(const easempe_mapping *map, double raw)
{
    double f = (raw - map->in_min) / (map->in_max - map->in_min);
    return f < 0 ? 0.0 : f > 1 ? 1.0 : f;  /* Python's max(0.0, min(1.0, f)) */
}

int32_t model_map_output(const easempe_mapping *map, double level)
{
    return (int32_t)(map->out_min + model_round(pow(level, map->curve) * (double)(map->out_max - map->out_min)));
}

static double shaped(double d, double curve)
{
    return pow(d, curve);
}

int32_t pad_timbre(const easempe_pad_settings *s, double d)
{
    double c = shaped(d, s->curve);
    long v = model_round(s->timbre_centre + (double)(s->timbre_edge - s->timbre_centre) * c);
    return (int32_t)(v < 0 ? 0 : v > 127 ? 127 : v);
}

int32_t pad_velocity(const easempe_pad_settings *s, double d)
{
    double c = shaped(d, s->curve);
    long v = model_round(s->velocity_centre + (double)(s->velocity_edge - s->velocity_centre) * c);
    return (int32_t)(v < 1 ? 1 : v > 127 ? 127 : v);
}

int32_t pad_angle_value(double a)
{
    long v = model_round(a / (2 * M_PI) * 127);
    return (int32_t)(v < 0 ? 0 : v > 127 ? 127 : v);
}

double pad_bend(const easempe_pad_settings *s, const easempe_pad *p, const easempe_pad_extra *x, double lx0,
                double ly0, double d0, double lx, double ly, double d)
{
    double delta;
    if (pad_slides(x)) {
        if (s->slide_bend_range == 0)
            return 0.0;
        delta = pad_across(x, lx, ly) - pad_across(x, lx0, ly0);
        delta = delta < -1.0 ? -1.0 : delta > 1.0 ? 1.0 : delta;
        return s->slide_bend_range * delta;
    }
    switch (s->bend_mode) {
    case EASEMPE_PAD_BEND_RADIAL:
        delta = d - d0;
        break;
    case EASEMPE_PAD_BEND_VERTICAL:
        delta = (ly0 - ly) / p->ry;
        break;
    case EASEMPE_PAD_BEND_HORIZONTAL:
        delta = (lx - lx0) / p->rx;
        break;
    default:
        return 0.0;
    }
    delta = delta < -1.0 ? -1.0 : delta > 1.0 ? 1.0 : delta;  /* Python's max(-1, min(1, delta)) */
    return s->bend_range * delta;
}

/* ---- Glide steps (glide.py) ---------------------------------------------------------------- */

#define GLIDE_DEAD_ZONE 0.2

static double glide_shape(double t, double m)
{
    if (m >= 1.0)
        return t < 0.5 ? 0.0 : 1.0;
    if (m <= 0.0)
        return t;
    double x = t <= 0.5 ? t : 1.0 - t;
    double z = GLIDE_DEAD_ZONE * (1.0 - m);
    if (x > z) {
        double u = (x - z) / (0.5 - z);
        x = z + (0.5 - z) * pow(u, 1.0 / (1.0 - m));
    }
    return t <= 0.5 ? x : 1.0 - x;
}

double glide_quantize(const easempe_glide *g, double p, double ref, int64_t *index)
{
    int32_t n = g->step_count;
    double rel = p - ref;
    int64_t octave = (int64_t)floor(rel / g->period);
    double r = rel - (double)octave * g->period;
    if (r >= g->period) {
        r -= g->period;
        octave += 1;
    }
    if (r < 0.0)
        r = 0.0;
    int32_t i = n - 1;
    while (i > 0 && g->steps[i] > r)
        i--;
    double lo = g->steps[i];
    double hi = i + 1 < n ? g->steps[i + 1] : g->period;
    double t = (r - lo) / (hi - lo);
    double f = glide_shape(t, g->magnet);
    *index = octave * n + i + (t >= 0.5 ? 1 : 0);
    return ref + (double)octave * g->period + lo + f * (hi - lo);
}

/* glide.Follower(): at the touch-down */
static void glide_start(const model_table *tab, model_touch *t, uint64_t time_us)
{
    const easempe_glide *g = &tab->glide;
    t->glide = 1;
    t->q_ref = g->relative ? t->pitch : g->reference;
    t->q_out = t->pitch;
    glide_quantize(g, t->pitch, t->q_ref, &t->q_index);
    t->q_rate = 0.0;
    t->q_time = time_us;
}

/* glide.Follower.follow: the pitch played for the slide's pitch p */
static double glide_follow(const model_table *tab, model_touch *t, double p, uint64_t time_us)
{
    const easempe_glide *g = &tab->glide;
    int64_t index;
    double target = glide_quantize(g, p, t->q_ref, &index);
    double dt = (double)(int64_t)(time_us - t->q_time) / 1000.0;
    t->q_time = time_us;
    if (index != t->q_index) {
        t->q_index = index;
        t->q_rate = g->slew_ms > 0 ? fabs(target - t->q_out) / g->slew_ms : 0.0;
    }
    if (t->q_rate > 0) {
        double step = dt > 0 ? t->q_rate * dt : 0.0;
        double d = target - t->q_out;
        if (fabs(d) <= step) {
            t->q_out = target;
            t->q_rate = 0.0;
        } else if (d > 0) {
            t->q_out = t->q_out + step;
        } else {
            t->q_out = t->q_out - step;
        }
    } else {
        t->q_out = target;
    }
    return t->q_out;
}

/* Instrument._pad_bends: the pad's pitch follows the slide */
static int pad_bends(const easempe_pad_settings *ps, const easempe_pad_extra *x)
{
    return pad_slides(x) ? ps->slide_bend_range != 0 : ps->bend_mode != EASEMPE_PAD_BEND_OFF;
}

/* ---- The instrument (instrument.py) -------------------------------------------------------- */

void model_init(model *m, model_emit_fn emit, void *user)
{
    memset(m, 0, sizeof *m);
    m->emit = emit;
    m->emit_user = user;
    m->out_kind = OUT_MUTE;
    m->extra_cc = -1;
    expr_clear(m);
}

int model_playable(const model *m)
{
    return m->out_kind != OUT_MUTE;
}

static void build(model *m)
{
    const model_table *t = m->table;
    m->nsounding = 0;
    memset(m->note_count, 0, sizeof m->note_count);
    expr_clear(m);
    memset(&m->voices, 0, sizeof m->voices);
    m->extra_cc = -1;
    if (t == NULL) {
        m->out_kind = OUT_MUTE;
        m->bend_range = 2;
        return;
    }
    const easempe_settings *s = &t->s;
    if (t->surface == EASEMPE_SURFACE_PADS && t->pad.angle_cc != EASEMPE_NONE)
        m->extra_cc = t->pad.angle_cc;
    else if (t->has_expr && t->expr.z.source != EASEMPE_SOURCE_NONE && t->expr.z_target == EASEMPE_Z_CC)
        m->extra_cc = t->expr.z_cc;  /* mpe_out.extra_cc */
    if (s->mode == EASEMPE_MODE_CHANNEL) {
        m->out_kind = s->channel == EASEMPE_NONE ? OUT_MUTE : OUT_CHANNEL;
        m->bend_range = s->channel_bend_range;
    } else {
        m->out_kind = OUT_MPE;
        m->bend_range = s->bend_range;
        voices_init(&m->voices, s->members, s->member_count);
    }
}

void model_set_table(model *m, const model_table *table)
{
    model_release_all(m);
    m->table = table;
    build(m);
}

static int find_touch(const model *m, int32_t id)
{
    for (int i = 0; i < m->ntouches; i++)
        if (m->touches[i].id == id)
            return i;
    return -1;
}

static double pitch_at(const model *m, const model_touch *t, double u)
{
    double v = m->table->s.snap ? (double)t->col + (u - t->u0) : u;
    return model_glide(m->table, t->row, v);
}

static int32_t timbre_at(const model *m, const model_touch *t, double r)
{
    const easempe_settings *s = &m->table->s;
    double value;
    if (s->y_mode == EASEMPE_Y_ABSOLUTE)
        value = (r - t->row) * 127;
    else
        value = 64 + (r - t->r0) * 64 / s->y_drag_range;
    long v = model_round(value);
    return (int32_t)(v < 0 ? 0 : v > 127 ? 127 : v);
}

static void control_up(model *m, const model_touch *t);

static int touch_up(model *m, int32_t id)
{
    int i = find_touch(m, id);
    if (i < 0)
        return 0;
    model_touch t = m->touches[i];
    memmove(&m->touches[i], &m->touches[i + 1], (size_t)(m->ntouches - i - 1) * sizeof m->touches[0]);
    m->ntouches--;
    if (t.note == EASEMPE_NONE)
        control_up(m, &t);
    else if (!t.stolen)
        out_note_off(m, t.id);
    return 1;
}

int32_t model_table_velocity(const model_table *t, const model_raw *raw)
{
    if (!t->has_expr)
        return model_velocity(&t->s, raw->pressure, raw->major);
    const easempe_mapping *map = &t->expr.velocity;
    double r;
    if (!model_raw_value(map->source, raw, &r))
        return t->s.velocity;
    return model_map_output(map, model_map_level(map, r));
}

/* Z (Instrument._z): follow the event's value (ZFollower.follow), at the strike and, if
 * continuous, on moves */
static void z_follow(const model_table *tab, model_touch *t, const model_raw *raw, uint64_t time_us)
{
    const easempe_mapping *z = &tab->expr.z;
    double r;
    if (!model_raw_value(z->source, raw, &r))
        return;
    double f = model_map_level(z, r);
    if (t->z_level < 0 || !(z->smooth_ms > 0)) {
        t->z_level = f;
    } else {
        double dt = (double)(int64_t)(time_us - t->z_time) / 1000.0;
        if (dt > 0)
            t->z_level = t->z_level + (1.0 - exp(-dt / z->smooth_ms)) * (f - t->z_level);
    }
    t->z_time = time_us;
    t->z = model_map_output(z, t->z_level);
}

/* Z's value into its target: *timbre, *pressure (NONE: not sent), *extra */
static void z_apply(const model_table *tab, model_touch *t, const model_raw *raw, uint64_t time_us, int strike,
                    int32_t *timbre, int32_t *pressure, int32_t *extra)
{
    *pressure = NONE;
    if (!tab->has_expr || tab->expr.z.source == EASEMPE_SOURCE_NONE)
        return;
    if (strike || tab->expr.z_continuous)
        z_follow(tab, t, raw, time_us);
    if (t->z < 0)
        return;
    if (tab->expr.z_target == EASEMPE_Z_TIMBRE)
        *timbre = t->z;
    else if (tab->expr.z_target == EASEMPE_Z_CC)
        *extra = t->z;
    else
        *pressure = t->z;
}

int32_t model_velocity(const easempe_settings *s, int32_t pressure, int32_t size)
{
    int32_t raw = s->velocity_source == EASEMPE_VELOCITY_PRESSURE ? pressure
                : s->velocity_source == EASEMPE_VELOCITY_SIZE ? size : -1;
    if (raw < 0)
        return s->velocity;
    double f = (raw - s->velocity_in_min) / (s->velocity_in_max - s->velocity_in_min);
    f = f < 0 ? 0 : f > 1 ? 1 : f;
    return (int32_t)(1 + model_round(f * 126));
}

/* Instrument._control_values: a controller pad's values at the strike or a move, each sent when
 * it changed */
static void control_values(model *m, model_touch *t, const easempe_pad *p, const easempe_pad_extra *x, double lx,
                           double ly, double e, const model_raw *raw, uint64_t time_us, int strike)
{
    const model_table *tab = m->table;
    int32_t values[3];
    int n;
    if (x->action == EASEMPE_PAD_XYZ) {
        double fx = (lx + p->rx) / (2 * p->rx);
        double fy = (p->ry - ly) / (2 * p->ry);
        values[0] = (int32_t)model_round((fx < 0.0 ? 0.0 : fx > 1.0 ? 1.0 : fx) * 127);
        values[1] = (int32_t)model_round((fy < 0.0 ? 0.0 : fy > 1.0 ? 1.0 : fy) * 127);
        if (tab->has_expr && tab->expr.z.source != EASEMPE_SOURCE_NONE && (strike || tab->expr.z_continuous))
            z_follow(tab, t, raw, time_us);
        values[2] = t->z >= 0 ? t->z : NONE;
        t->timbre = values[1];
        t->extra = values[0];
        n = 3;
    } else if (x->action == EASEMPE_PAD_BUTTON) {
        values[0] = 127;
        t->timbre = 127;
        n = 1;
    } else {
        values[0] = (int32_t)model_round((e < 0.0 ? 0.0 : e > 1.0 ? 1.0 : e) * 127);
        t->timbre = values[0];
        n = 1;
    }
    for (int k = 0; k < n; k++) {
        if (values[k] != NONE && values[k] != t->sent[k]) {
            t->sent[k] = values[k];
            if (t->channel != EASEMPE_NONE && x->cc[k] != EASEMPE_NONE)
                send_cc(m, t->channel, x->cc[k], values[k]);
        }
    }
}

/* Instrument._control_down: a touch on a pad that plays no note */
static int control_down(model *m, int32_t id, int i, double x, double y, double lx, double ly, int from_device,
                        uint64_t time_us, const model_raw *raw, int silent)
{
    const model_table *tab = m->table;
    const easempe_pad *p = &tab->pads[i];
    const easempe_pad_extra *ex = pad_extra(tab, i);
    model_touch t;
    memset(&t, 0, sizeof t);
    t.id = id;
    t.pad = i;
    t.col = i;
    t.row = 0;
    t.u0 = lx;
    t.r0 = ly;
    t.x0 = t.x = x;
    t.y0 = t.y = y;
    t.distance0 = t.distance = pad_distance(p, ex, lx, ly);
    double e = pad_expression_distance(&tab->pad, p, ex, lx, ly);
    t.expression0 = t.expression = e;
    t.angle = pad_angle(p, lx, ly);
    t.channel = m->out_kind != OUT_MUTE && !silent ? ex->channel : EASEMPE_NONE;
    t.note = EASEMPE_NONE;
    t.pitch = 0.0;
    t.bend = BEND_CENTRE;
    t.timbre = -1;
    t.velocity = 0;
    t.from_device = from_device;
    t.raw_pressure = raw->pressure;
    t.raw_major = raw->major;
    t.raw_minor = raw->minor;
    t.down_time_us = time_us;
    t.z = -1;
    t.z_level = -1;
    t.extra = -1;
    t.sent[0] = t.sent[1] = t.sent[2] = NONE;
    if (!silent) {
        t.nsent = ex->action == EASEMPE_PAD_XYZ ? 3 : 1;
        control_values(m, &t, p, ex, lx, ly, e, raw, time_us, 1);
    }
    m->touches[m->ntouches++] = t;
    return 1;
}

/* Instrument._control_up: a button sends 0, an xyz pad's Z 0 (if it sent one) */
static void control_up(model *m, const model_touch *t)
{
    const easempe_pad_extra *x = pad_extra(m->table, t->pad);
    if (t->channel == EASEMPE_NONE || t->nsent == 0)
        return;
    if (x->action == EASEMPE_PAD_BUTTON)
        send_cc(m, t->channel, x->cc[0], 0);
    else if (x->action == EASEMPE_PAD_XYZ && t->sent[2] != NONE && t->sent[2] != 0 && x->cc[2] != EASEMPE_NONE)
        send_cc(m, t->channel, x->cc[2], 0);
}

static int modifier_held(const model *m)
{
    for (int k = 0; k < m->ntouches; k++) {
        const easempe_pad_extra *x = m->touches[k].pad >= 0 ? pad_extra(m->table, m->touches[k].pad) : NULL;
        if (x != NULL && x->action == EASEMPE_PAD_MODIFIER)
            return 1;
    }
    return 0;
}

/* Instrument._pad_down */
static int pad_down(model *m, int32_t id, double x, double y, int from_device, uint64_t time_us,
                    const model_raw *raw)
{
    const model_table *tab = m->table;
    double lx, ly;
    int i = pad_hit(tab, x, y, &lx, &ly);
    if (i < 0)
        return 0;
    const easempe_pad_extra *ex = pad_extra(tab, i);
    if (ex != NULL && ex->preset > 0 && modifier_held(m))
        return control_down(m, id, i, x, y, lx, ly, from_device, time_us, raw, 1);  /* selects its preset */
    if (ex != NULL && ex->action != EASEMPE_PAD_NOTE)
        return control_down(m, id, i, x, y, lx, ly, from_device, time_us, raw, ex->action == EASEMPE_PAD_MODIFIER);
    if (tab->pads[i].note == EASEMPE_NONE)
        return 0;
    const easempe_pad *p = &tab->pads[i];
    const easempe_pad_settings *ps = &tab->pad;
    model_touch t;
    memset(&t, 0, sizeof t);
    t.id = id;
    t.pad = i;
    t.col = i;
    t.row = 0;
    t.u0 = lx;
    t.r0 = ly;
    t.x0 = t.x = x;
    t.y0 = t.y = y;
    double d = pad_distance(p, ex, lx, ly);
    double e = pad_expression_distance(ps, p, ex, lx, ly);
    t.distance0 = t.distance = d;
    t.expression0 = t.expression = e;
    t.angle = pad_angle(p, lx, ly);
    t.timbre = pad_timbre(ps, e);
    int32_t extra = ps->angle_cc != EASEMPE_NONE ? pad_angle_value(t.angle) : NONE;
    t.note = p->note;
    double detune = p->detune / 10000.0;  /* the hands' microtonal fields start bent */
    t.pitch = (double)p->note + detune;
    t.bend = model_bend_value(detune, m->bend_range);
    t.velocity = ps->velocity_mode == EASEMPE_PAD_VELOCITY_DISTANCE ? pad_velocity(ps, e)
               : model_table_velocity(tab, raw);
    t.from_device = from_device;
    t.raw_pressure = raw->pressure;
    t.raw_major = raw->major;
    t.raw_minor = raw->minor;
    t.down_time_us = time_us;
    t.z = -1;
    t.z_level = -1;
    if (tab->has_glide && pad_bends(ps, ex))
        glide_start(tab, &t, time_us);
    int32_t pressure;
    z_apply(tab, &t, raw, time_us, 1, &t.timbre, &pressure, &extra);
    t.pressure = pressure == NONE ? 0 : pressure;
    t.extra = extra == NONE ? -1 : extra;
    int32_t stolen;
    t.channel = out_note_on(m, id, t.note, t.velocity, t.bend, t.timbre, t.pressure, extra, &stolen);
    if (stolen != NONE) {
        int s = find_touch(m, stolen);
        if (s >= 0)
            m->touches[s].stolen = 1;
    }
    m->touches[m->ntouches++] = t;
    return 1;
}

/* Instrument._pad_move */
static void pad_move(model *m, model_touch *t, double x, double y, const model_raw *raw, uint64_t time_us)
{
    const model_table *tab = m->table;
    const easempe_pad *p = &tab->pads[t->pad];
    const easempe_pad_extra *ex = pad_extra(tab, t->pad);
    const easempe_pad_settings *ps = &tab->pad;
    double lx, ly;
    pad_local(p, x * ps->aspect, y, &lx, &ly);
    double d = pad_distance(p, ex, lx, ly);
    double e = pad_expression_distance(ps, p, ex, lx, ly);
    t->distance = d;
    t->expression = e;
    t->angle = pad_angle(p, lx, ly);
    if (t->note == EASEMPE_NONE) {  /* Instrument._pad_move: a controller pad's touch */
        if (t->nsent > 0)
            control_values(m, t, p, ex, lx, ly, e, raw, time_us, 0);
        return;
    }
    t->timbre = pad_timbre(ps, e);
    double semitones = p->detune / 10000.0 + pad_bend(ps, p, ex, t->u0, t->r0, t->expression0, lx, ly, e);
    if (t->glide) {
        t->pitch = glide_follow(tab, t, (double)t->note + semitones, time_us);
        t->bend = model_bend_value(t->pitch - t->note, m->bend_range);
    } else {
        t->pitch = (double)t->note + semitones;
        t->bend = model_bend_value(semitones, m->bend_range);
    }
    int32_t extra = ps->angle_cc != EASEMPE_NONE ? pad_angle_value(t->angle) : NONE;
    int32_t pressure;
    z_apply(tab, t, raw, time_us, 0, &t->timbre, &pressure, &extra);
    if (pressure != NONE)
        t->pressure = pressure;
    t->extra = extra == NONE ? -1 : extra;
    out_update(m, t->id, t->bend, t->timbre, pressure, extra);
}

static int touch_down(model *m, int32_t id, double x, double y, int from_device, uint64_t time_us,
                      const model_raw *raw)
{
    int changed = touch_up(m, id);  /* a down for a held id (a lost up) */
    const model_table *tab = m->table;
    if (tab == NULL || m->ntouches >= EASEMPE_MAX_TOUCHES)
        return changed;
    if (tab->surface == EASEMPE_SURFACE_PADS)
        return pad_down(m, id, x, y, from_device, time_us, raw) | changed;
    /* Keygrid.hit */
    if (!(0 <= x && x < 1 && 0 <= y && y < 1))
        return changed;
    double hu = x * tab->columns;
    double hv = (1 - y) * tab->rows;
    int32_t col = (int32_t)floor(hu), row = (int32_t)floor(hv);
    if (col > tab->columns - 1)
        col = tab->columns - 1;
    if (row > tab->rows - 1)
        row = tab->rows - 1;
    const easempe_cell *cell = &tab->cells[row * tab->columns + col];
    if (!cell->playable)
        return changed;
    model_touch t;
    memset(&t, 0, sizeof t);
    t.id = id;
    t.col = col;
    t.row = row;
    t.u0 = x * tab->columns - 0.5;
    t.r0 = (1 - y) * tab->rows;
    t.x0 = t.x = x;
    t.y0 = t.y = y;
    t.note = (int32_t)model_round(cell->note);
    t.pitch = pitch_at(m, &t, t.u0);
    t.timbre = timbre_at(m, &t, t.r0);
    t.bend = model_bend_value(t.pitch - t.note, m->bend_range);
    t.velocity = model_table_velocity(tab, raw);
    t.pad = -1;
    t.from_device = from_device;
    t.raw_pressure = raw->pressure;
    t.raw_major = raw->major;
    t.raw_minor = raw->minor;
    t.down_time_us = time_us;
    t.z = -1;
    t.z_level = -1;
    if (tab->has_glide)
        glide_start(tab, &t, time_us);
    int32_t pressure, extra = NONE;
    z_apply(tab, &t, raw, time_us, 1, &t.timbre, &pressure, &extra);
    t.pressure = pressure == NONE ? 0 : pressure;
    t.extra = extra == NONE ? -1 : extra;
    int32_t stolen;
    t.channel = out_note_on(m, id, t.note, t.velocity, t.bend, t.timbre, t.pressure, extra, &stolen);
    if (stolen != NONE) {
        int s = find_touch(m, stolen);
        if (s >= 0)
            m->touches[s].stolen = 1;
    }
    m->touches[m->ntouches++] = t;
    return 1;
}

static int touch_move(model *m, int32_t id, double x, double y, const model_raw *raw, uint64_t time_us)
{
    int i = find_touch(m, id);
    if (i < 0)
        return 0;
    model_touch *t = &m->touches[i];
    t->x = x;
    t->y = y;
    t->raw_pressure = raw->pressure;
    t->raw_major = raw->major;
    t->raw_minor = raw->minor;
    if (t->stolen)
        return 1;
    const model_table *tab = m->table;
    if (t->pad >= 0) {
        pad_move(m, t, x, y, raw, time_us);
        return 1;
    }
    t->pitch = pitch_at(m, t, x * tab->columns - 0.5);
    if (t->glide)
        t->pitch = glide_follow(tab, t, t->pitch, time_us);
    t->bend = model_bend_value(t->pitch - t->note, m->bend_range);
    t->timbre = timbre_at(m, t, (1 - y) * tab->rows);
    int32_t pressure, extra = NONE;
    z_apply(tab, t, raw, time_us, 0, &t->timbre, &pressure, &extra);
    if (pressure != NONE)
        t->pressure = pressure;
    t->extra = extra == NONE ? -1 : extra;
    out_update(m, t->id, t->bend, t->timbre, pressure, extra);
    return 1;
}

int model_input(model *m, int kind, int32_t id, double x, double y, int from_device, uint64_t time_us,
                int32_t pressure, int32_t size)
{
    model_raw raw = {pressure, size, -1};
    return model_input_ex(m, kind, id, x, y, from_device, time_us, &raw);
}

int model_input_ex(model *m, int kind, int32_t id, double x, double y, int from_device, uint64_t time_us,
                   const model_raw *raw)
{
    static const model_raw unknown = {-1, -1, -1};
    if (raw == NULL)
        raw = &unknown;
    switch (kind) {
    case EASEMPE_DOWN:
        return touch_down(m, id, x, y, from_device, time_us, raw);
    case EASEMPE_MOVE:
        return touch_move(m, id, x, y, raw, time_us);
    case EASEMPE_UP:
    case EASEMPE_CANCEL:
        return touch_up(m, id);
    }
    return 0;
}

void model_release_all(model *m)
{
    int32_t channels[EASEMPE_MAX_TOUCHES];
    int nch = 0;
    if (m->out_kind == OUT_MPE) {
        for (int i = 0; i < m->nsounding; i++) {
            int seen = 0;
            for (int c = 0; c < nch; c++)
                seen |= channels[c] == m->sounding[i].chan;
            if (!seen)
                channels[nch++] = m->sounding[i].chan;
        }
    } else if (m->out_kind == OUT_CHANNEL && m->nsounding > 0) {
        channels[nch++] = m->table->s.channel;
    }
    while (m->ntouches > 0)
        touch_up(m, m->touches[0].id);
    out_all_off(m);
    if (m->out_kind != OUT_MUTE)
        for (int c = 0; c < nch; c++)
            expr_send(m, channels[c], BEND_CENTRE, TIMBRE_REST, 0, NONE, 0);
}

void model_reset(model *m)
{
    model_release_all(m);
    if (m->out_kind == OUT_MPE) {
        for (int i = 0; i < m->table->s.member_count; i++)
            send_cc(m, m->table->s.members[i], CC_ALL_NOTES_OFF, 0);
    } else if (m->out_kind == OUT_CHANNEL) {
        send_cc(m, m->table->s.channel, CC_ALL_NOTES_OFF, 0);
    }
}

/* ---- The table ----------------------------------------------------------------------------- */

static int chan_ok(int32_t c, int none_ok)
{
    return (none_ok && c == EASEMPE_NONE) || (c >= 0 && c <= 15);
}

static int cc_ok(int32_t c, int none_ok)
{
    return (none_ok && c == EASEMPE_NONE) || (c >= 0 && c <= 127);
}

/* A pad's extra: the action's fields, the slide, the polygon convex around the frame's origin */
static int extra_ok(const easempe_pad_extra *x, const easempe_pad *p)
{
    if (x->action < EASEMPE_PAD_NOTE || x->action > EASEMPE_PAD_MODIFIER || !chan_ok(x->channel, 1) ||
        x->preset < 0 || x->preset > 9)
        return 0;
    if (x->action == EASEMPE_PAD_XYZ && !(cc_ok(x->cc[0], 1) && cc_ok(x->cc[1], 1) && cc_ok(x->cc[2], 1)))
        return 0;
    if ((x->action == EASEMPE_PAD_BUTTON || x->action == EASEMPE_PAD_SLIDER) && !cc_ok(x->cc[0], 1))
        return 0;
    if (!isfinite(x->axis[0]) || !isfinite(x->axis[1]))
        return 0;
    if (pad_slides(x) && !(isfinite(x->along_min) && isfinite(x->along_max) && x->along_max > x->along_min &&
                           isfinite(x->across) && x->across > 0))
        return 0;
    if (x->action == EASEMPE_PAD_SLIDER && !pad_slides(x))
        return 0;
    if (p->shape != EASEMPE_PAD_POLYGON)
        return 1;
    int n = x->vertex_count;
    if (n < 3 || n > EASEMPE_PAD_MAX_VERTICES)
        return 0;
    double sign = 0;
    for (int i = 0; i < n; i++) {
        const double *a = &x->vertices[2 * i], *b = &x->vertices[2 * ((i + 1) % n)], *c = &x->vertices[2 * ((i + 2) % n)];
        if (!isfinite(a[0]) || !isfinite(a[1]))
            return 0;
        double around = a[0] * b[1] - a[1] * b[0];                                  /* the origin inside */
        double turn = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]);  /* convex */
        if (sign == 0)
            sign = around > 0 ? 1 : -1;
        if (!(around * sign > 0) || turn * sign < 0)
            return 0;
    }
    return 1;
}

static int mapping_ok(const easempe_mapping *m, int velocity)
{
    if (m->source < EASEMPE_SOURCE_NONE || m->source > EASEMPE_SOURCE_AREA)
        return 0;
    if (m->source == EASEMPE_SOURCE_NONE)
        return 1;
    int lo = velocity ? 1 : 0;
    return m->in_max > m->in_min && isfinite(m->in_min) && isfinite(m->in_max) && m->curve > 0 &&
           isfinite(m->curve) && m->smooth_ms >= 0 && isfinite(m->smooth_ms) && m->out_min >= lo &&
           m->out_min <= 127 && m->out_max >= lo && m->out_max <= 127;
}

model_table *model_table_copy(const easempe_table *src, int *err)
{
    *err = -EINVAL;
    if (src == NULL || src->size != sizeof(easempe_table) || src->settings.size != sizeof(easempe_settings))
        return NULL;
    const easempe_settings *s = &src->settings;
    if (src->columns < 1 || src->columns > EASEMPE_MAX_COLUMNS || src->rows < 1 || src->rows > EASEMPE_MAX_ROWS)
        return NULL;
    if (src->period_keys < 1 || src->key_count < src->period_keys || src->key_count > EASEMPE_MAX_KEYS)
        return NULL;
    if (src->cells == NULL || src->row_notes == NULL || !isfinite(src->period))
        return NULL;
    if (s->mode != EASEMPE_MODE_MPE && s->mode != EASEMPE_MODE_CHANNEL)
        return NULL;
    if (!chan_ok(s->master, 1) || !chan_ok(s->channel, 1))
        return NULL;
    if (s->mode == EASEMPE_MODE_MPE) {
        if (s->member_count < 1 || s->member_count > 16)
            return NULL;
        for (int i = 0; i < s->member_count; i++) {
            if (!chan_ok(s->members[i], 0))
                return NULL;
            for (int j = 0; j < i; j++)
                if (s->members[j] == s->members[i])
                    return NULL;
        }
        if (s->mcm_size != EASEMPE_NONE && (s->master == EASEMPE_NONE || s->mcm_size < 1 || s->mcm_size > 15))
            return NULL;
    }
    if (s->bend_range < 1 || s->bend_range > 96 || s->master_bend_range < 1 || s->master_bend_range > 96 ||
        s->channel_bend_range < 1 || s->channel_bend_range > 96)
        return NULL;
    if (s->velocity < 1 || s->velocity > 127 || !(s->in_tune >= 0 && s->in_tune <= 0.9) ||
        !(s->y_drag_range > 0) || (s->y_mode != EASEMPE_Y_DRAG && s->y_mode != EASEMPE_Y_ABSOLUTE))
        return NULL;
    if (s->velocity_source < EASEMPE_VELOCITY_FIXED || s->velocity_source > EASEMPE_VELOCITY_SIZE ||
        (s->velocity_source != EASEMPE_VELOCITY_FIXED && !(s->velocity_in_max > s->velocity_in_min)))
        return NULL;
    const easempe_pad_settings *ps = &src->pad;
    size_t npads = 0;
    if (src->surface == EASEMPE_SURFACE_PADS) {
        if (src->pad_count < 1 || src->pad_count > EASEMPE_MAX_PADS || src->pads == NULL)
            return NULL;
        if (!(ps->aspect > 0 && isfinite(ps->aspect)) || !(ps->curve > 0 && isfinite(ps->curve)) ||
            !isfinite(ps->bend_range) || ps->velocity_mode < EASEMPE_PAD_VELOCITY_TOUCH ||
            ps->velocity_mode > EASEMPE_PAD_VELOCITY_DISTANCE || ps->velocity_centre < 1 ||
            ps->velocity_centre > 127 || ps->velocity_edge < 1 || ps->velocity_edge > 127 ||
            ps->timbre_centre < 0 || ps->timbre_centre > 127 || ps->timbre_edge < 0 || ps->timbre_edge > 127 ||
            (ps->angle_cc != EASEMPE_NONE && (ps->angle_cc < 0 || ps->angle_cc > 127)) ||
            ps->bend_mode < EASEMPE_PAD_BEND_OFF || ps->bend_mode > EASEMPE_PAD_BEND_HORIZONTAL ||
            !(ps->hit_scale >= 0 && isfinite(ps->hit_scale)) || !(ps->hit_max >= 0 && isfinite(ps->hit_max)) ||
            !(ps->timbre_margin >= 0 && isfinite(ps->timbre_margin)))
            return NULL;
        if (!(isfinite(ps->slide_bend_range)))
            return NULL;
        for (int32_t i = 0; i < src->pad_count; i++) {
            const easempe_pad *p = &src->pads[i];
            const easempe_pad_extra *x = src->pad_extras != NULL ? &src->pad_extras[i] : NULL;
            if ((x != NULL && !extra_ok(x, p)) || (p->shape == EASEMPE_PAD_POLYGON && x == NULL))
                return NULL;
            if (!(p->rx > 0 && p->ry > 0 && isfinite(p->rx) && isfinite(p->ry) && isfinite(p->cx) &&
                  isfinite(p->cy) && isfinite(p->angle) && p->corner >= 0 && p->corner <= p->rx &&
                  p->corner <= p->ry) ||
                p->shape < EASEMPE_PAD_RECT || p->shape > EASEMPE_PAD_POLYGON ||
                p->hit < EASEMPE_PAD_HIT_FIELD || p->hit > EASEMPE_PAD_HIT_BACKGROUND ||
                (p->note != EASEMPE_NONE && (p->note < 0 || p->note > 127)) ||
                p->detune < -EASEMPE_PAD_DETUNE_UNIT || p->detune > EASEMPE_PAD_DETUNE_UNIT)
                return NULL;
        }
        npads = (size_t)src->pad_count;
    } else if (src->surface != EASEMPE_SURFACE_KEYGRID) {
        return NULL;
    }
    const easempe_expression *ex = src->expression;
    if (ex != NULL) {
        if (ex->size != sizeof(easempe_expression) || ex->z_target < EASEMPE_Z_PRESSURE || ex->z_target > EASEMPE_Z_CC ||
            ex->z_cc < 0 || ex->z_cc > 127 || !mapping_ok(&ex->velocity, 1) || !mapping_ok(&ex->z, 0))
            return NULL;
        if (ex->z.source != EASEMPE_SOURCE_NONE && ex->z_target == EASEMPE_Z_CC && src->surface == EASEMPE_SURFACE_PADS &&
            ps->angle_cc != EASEMPE_NONE)
            return NULL;  /* one extra controller */
    }
    const easempe_glide *g = src->glide;
    if (g != NULL) {
        if (g->size != sizeof(easempe_glide) || g->step_count < 1 || g->step_count > EASEMPE_GLIDE_MAX_STEPS ||
            (g->relative != 0 && g->relative != 1) || !isfinite(g->reference) ||
            !(g->period > 0 && isfinite(g->period)) || !(g->magnet >= 0 && g->magnet <= 1) ||
            !(g->slew_ms >= 0 && g->slew_ms <= 1000) || g->steps[0] != 0.0)
            return NULL;
        for (int32_t i = 1; i < g->step_count; i++)
            if (!(g->steps[i] > g->steps[i - 1] && isfinite(g->steps[i])))
                return NULL;
        if (!(g->steps[g->step_count - 1] < g->period))
            return NULL;
    }
    size_t ncells = (size_t)src->columns * (size_t)src->rows;
    size_t nnotes = (size_t)src->rows * (size_t)src->key_count;
    size_t nextras = npads > 0 && src->pad_extras != NULL ? npads : 0;
    model_table *t = malloc(sizeof *t + npads * sizeof(easempe_pad) + nextras * sizeof(easempe_pad_extra) +
                            ncells * sizeof(easempe_cell) + nnotes * sizeof(double));
    if (t == NULL) {
        *err = -ENOMEM;
        return NULL;
    }
    t->columns = src->columns;
    t->rows = src->rows;
    t->key_min = src->key_min;
    t->key_count = src->key_count;
    t->period_keys = src->period_keys;
    t->period = src->period;
    t->s = *s;
    t->surface = src->surface;
    t->pad_count = (int32_t)npads;
    t->pad = *ps;
    t->has_expr = ex != NULL;
    if (ex != NULL)
        t->expr = *ex;
    else
        memset(&t->expr, 0, sizeof t->expr);
    t->has_glide = g != NULL;
    if (g != NULL)
        t->glide = *g;
    else
        memset(&t->glide, 0, sizeof t->glide);
    t->pads = (easempe_pad *)(t + 1);  /* the pads first: doubles, aligned after the struct */
    easempe_pad_extra *extras = (easempe_pad_extra *)(t->pads + npads);
    t->extras = nextras > 0 ? extras : NULL;
    t->cells = (easempe_cell *)(extras + nextras);
    t->row_notes = (double *)(t->cells + ncells);
    if (npads > 0)
        memcpy(t->pads, src->pads, npads * sizeof(easempe_pad));
    if (nextras > 0)
        memcpy(t->extras, src->pad_extras, nextras * sizeof(easempe_pad_extra));
    memcpy(t->cells, src->cells, ncells * sizeof(easempe_cell));
    memcpy(t->row_notes, src->row_notes, nnotes * sizeof(double));
    *err = 0;
    return t;
}
