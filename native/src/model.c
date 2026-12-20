/* The playing model, a line-by-line port of ease_mpe/instrument.py, mpe_out.py and voices.py.
 * Keep it in step with them: tests/test_native.py compares the MIDI bytes of both.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "model.h"

#include <errno.h>
#include <math.h>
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
        m->last[c][0] = m->last[c][1] = m->last[c][2] = -1;
}

static void expr_send(model *m, int chan, int32_t bend, int32_t timbre, int32_t pressure, int force)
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
                           int32_t pressure, int32_t *stolen_key)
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
        expr_send(m, chan, bend, timbre, pressure, 1);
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
        expr_send(m, chan, bend, timbre, pressure, 0);
        if (m->note_count[note] == 0)
            send_note_on(m, chan, note, velocity);
        m->note_count[note]++;
        return chan;
    }
    return EASEMPE_NONE;
}

static void out_update(model *m, int32_t key, int32_t bend, int32_t timbre, int32_t pressure)
{
    int i = find_sounding(m, key);
    if (i < 0)
        return;
    if (m->out_kind == OUT_MPE) {
        expr_send(m, m->sounding[i].chan, bend, timbre, pressure, 0);
    } else if (m->out_kind == OUT_CHANNEL) {
        model_sounding *s = &m->sounding[i];
        if (bend != NONE)
            s->bend = bend;
        if (timbre != NONE)
            s->timbre = timbre;
        if (pressure != NONE)
            s->pressure = pressure;
        if (i == m->nsounding - 1)
            expr_send(m, s->chan, bend, timbre, pressure, 0);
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
                expr_send(m, s.chan, n->bend, n->timbre, n->pressure, 0);
            } else {
                expr_send(m, s.chan, BEND_CENTRE, TIMBRE_REST, 0, 0);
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

/* ---- The instrument (instrument.py) -------------------------------------------------------- */

void model_init(model *m, model_emit_fn emit, void *user)
{
    memset(m, 0, sizeof *m);
    m->emit = emit;
    m->emit_user = user;
    m->out_kind = OUT_MUTE;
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
    if (t == NULL) {
        m->out_kind = OUT_MUTE;
        m->bend_range = 2;
        return;
    }
    const easempe_settings *s = &t->s;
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

static int touch_up(model *m, int32_t id)
{
    int i = find_touch(m, id);
    if (i < 0)
        return 0;
    model_touch t = m->touches[i];
    memmove(&m->touches[i], &m->touches[i + 1], (size_t)(m->ntouches - i - 1) * sizeof m->touches[0]);
    m->ntouches--;
    if (!t.stolen)
        out_note_off(m, t.id);
    return 1;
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

static int touch_down(model *m, int32_t id, double x, double y, int from_device, uint64_t time_us,
                      int32_t pressure, int32_t size)
{
    int changed = touch_up(m, id);  /* a down for a held id (a lost up) */
    const model_table *tab = m->table;
    if (tab == NULL || m->ntouches >= EASEMPE_MAX_TOUCHES)
        return changed;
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
    t.velocity = model_velocity(&tab->s, pressure, size);
    t.from_device = from_device;
    t.raw_pressure = t.raw_major = t.raw_minor = -1;
    t.down_time_us = time_us;
    int32_t stolen;
    t.channel = out_note_on(m, id, t.note, t.velocity, t.bend, t.timbre, 0, &stolen);
    if (stolen != NONE) {
        int s = find_touch(m, stolen);
        if (s >= 0)
            m->touches[s].stolen = 1;
    }
    m->touches[m->ntouches++] = t;
    return 1;
}

static int touch_move(model *m, int32_t id, double x, double y)
{
    int i = find_touch(m, id);
    if (i < 0)
        return 0;
    model_touch *t = &m->touches[i];
    t->x = x;
    t->y = y;
    if (t->stolen)
        return 1;
    const model_table *tab = m->table;
    t->pitch = pitch_at(m, t, x * tab->columns - 0.5);
    t->bend = model_bend_value(t->pitch - t->note, m->bend_range);
    t->timbre = timbre_at(m, t, (1 - y) * tab->rows);
    out_update(m, t->id, t->bend, t->timbre, NONE);
    return 1;
}

int model_input(model *m, int kind, int32_t id, double x, double y, int from_device, uint64_t time_us,
                int32_t pressure, int32_t size)
{
    switch (kind) {
    case EASEMPE_DOWN:
        return touch_down(m, id, x, y, from_device, time_us, pressure, size);
    case EASEMPE_MOVE:
        return touch_move(m, id, x, y);
    case EASEMPE_UP:
    case EASEMPE_CANCEL:
        return touch_up(m, id);
    }
    return 0;
}

void model_touch_raw(model *m, int32_t id, int32_t pressure, int32_t major, int32_t minor)
{
    int i = find_touch(m, id);
    if (i < 0)
        return;
    m->touches[i].raw_pressure = pressure;
    m->touches[i].raw_major = major;
    m->touches[i].raw_minor = minor;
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
            expr_send(m, channels[c], BEND_CENTRE, TIMBRE_REST, 0, 0);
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
    size_t ncells = (size_t)src->columns * (size_t)src->rows;
    size_t nnotes = (size_t)src->rows * (size_t)src->key_count;
    model_table *t = malloc(sizeof *t + ncells * sizeof(easempe_cell) + nnotes * sizeof(double));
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
    t->cells = (easempe_cell *)(t + 1);
    t->row_notes = (double *)(t->cells + ncells);
    memcpy(t->cells, src->cells, ncells * sizeof(easempe_cell));
    memcpy(t->row_notes, src->row_notes, nnotes * sizeof(double));
    *err = 0;
    return t;
}
