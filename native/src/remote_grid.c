/* The remote grid's key events (remote_grid.h): ease_mpe/grid_host.py's GridHost.touch, the
 * same rules in the same order, so both write the same events and held blocks (the parity
 * tests, tests/test_grid_native.py).
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define _GNU_SOURCE
#include "remote_grid.h"

#include <errno.h>
#include <math.h>
#include <string.h>

void easempe_remote_grid_init(easempe_remote_grid *g)
{
    memset(g, 0, sizeof *g);
    g->size = sizeof *g;
    g->cols = 16;
    g->rows = 8;
    g->slide = 1;
    g->z.in_max = 1.0;
    g->z.curve = 1.0;
}

void rg_init(remote_grid *g)
{
    memset(g, 0, sizeof *g);
    easempe_remote_grid_init(&g->cfg);
}

int rg_check(const easempe_remote_grid *c)
{
    if (c == NULL || c->size != sizeof *c || c->cols < 1 || c->cols > EASEMPE_SURFACE_GRID_COLS || c->rows < 1 ||
        c->rows > EASEMPE_SURFACE_GRID_ROWS)
        return -EINVAL;
    const easempe_mapping *z = &c->z;
    if (z->source < EASEMPE_SOURCE_NONE || z->source > EASEMPE_SOURCE_AREA)
        return -EINVAL;
    if (z->source != EASEMPE_SOURCE_NONE &&
        (!(z->in_max > z->in_min) || !isfinite(z->in_min) || !isfinite(z->in_max) || !(z->curve > 0) ||
         !isfinite(z->curve) || !(z->smooth_ms >= 0) || !isfinite(z->smooth_ms)))
        return -EINVAL;
    return 0;
}

int rg_has(const remote_grid *g, int32_t id, int from_device)
{
    for (int i = 0; i < g->ntouches; i++)
        if (g->touches[i].id == id && g->touches[i].from_device == from_device)
            return 1;
    return 0;
}

/* ---- Writing ------------------------------------------------------------------------------ */

/* The held block from the key counts and ring_keys (Host._write_held: only if they changed),
 * before a key or ring key event */
static void write_held_rings(remote_grid *g, uint32_t ring_keys)
{
    easempe_surface_held *h = &g->s->held;
    uint32_t words[EASEMPE_SURFACE_GRID_ROWS + 1];
    for (int y = 0; y < EASEMPE_SURFACE_GRID_ROWS; y++) {
        uint32_t bits = 0;
        for (int x = 0; x < EASEMPE_SURFACE_GRID_COLS; x++)
            if (g->count[y][x])
                bits |= 1u << x;
        words[y] = bits;
    }
    words[EASEMPE_SURFACE_GRID_ROWS] = ring_keys;
    easempe_surface_update(&h->h, h->key, words, sizeof words);
}

/* The held block with the ring keys as they are (the posted ENC_KEYs') */
static void write_held(remote_grid *g)
{
    write_held_rings(g, g->s->held.ring_keys);
}

static void push(remote_grid *g, int kind, int touch, int x, int y, int32_t value, uint16_t fx, uint16_t fy,
                 uint16_t z, uint16_t flags, uint64_t time_ns)
{
    easempe_surface_event ev;
    memset(&ev, 0, sizeof ev);
    ev.time_ns = time_ns;
    ev.kind = (uint8_t)kind;
    ev.touch = (uint8_t)touch;
    ev.x = (uint8_t)x;
    ev.y = (uint8_t)y;
    ev.value = value;
    ev.fx = fx;
    ev.fy = fy;
    ev.z = z;
    ev.flags = flags;
    easempe_surface_push(g->s, &ev);
    g->pending = 1;
    g->pushed++;
}

void rg_wake(remote_grid *g)
{
    if (g->pending && g->s != NULL)
        easempe_surface_wake(g->s);
    g->pending = 0;
}

void rg_release(remote_grid *g)
{
    int had = g->ntouches > 0;
    for (int y = 0; y < EASEMPE_SURFACE_GRID_ROWS && !had; y++)
        for (int x = 0; x < EASEMPE_SURFACE_GRID_COLS; x++)
            had |= g->count[y][x] != 0;
    if (g->s != NULL)  /* the posted ring keys and buttons count too (Host.reset clears them) */
        had |= easempe_surface_load(&g->s->held.ring_keys) != 0 || easempe_surface_buttons_held_mask(g->s) != 0;
    g->ntouches = 0;
    memset(g->count, 0, sizeof g->count);
    memset(g->posted, 0, sizeof g->posted);
    if (g->s != NULL && had) {
        write_held_rings(g, 0);
        easempe_surface_set_buttons_held(g->s, 0);
        push(g, EASEMPE_EV_RESET, EASEMPE_EV_NO_TOUCH, 0, 0, 0, 0, 0, 0, 0, easempe_surface_now_ns());
    }
}

int rg_post_check(const easempe_surface_event *ev)
{
    if (ev == NULL)
        return -EINVAL;
    switch (ev->kind) {
    case EASEMPE_EV_BUTTON:
        return ev->x < EASEMPE_SURFACE_BUTTONS && (ev->value == 0 || ev->value == 1) ? 0 : -EINVAL;
    case EASEMPE_EV_KNOB:
        return ev->x < EASEMPE_SURFACE_KNOBS ? 0 : -EINVAL;
    case EASEMPE_EV_ENC:
        return ev->x < EASEMPE_SURFACE_RINGS ? 0 : -EINVAL;
    case EASEMPE_EV_ENC_KEY:
        return ev->x < EASEMPE_SURFACE_RINGS && (ev->value == 0 || ev->value == 1) ? 0 : -EINVAL;
    case EASEMPE_EV_KEY:
        return ev->x < EASEMPE_SURFACE_GRID_COLS && ev->y < EASEMPE_SURFACE_GRID_ROWS &&
                       (ev->value == 0 || ev->value == 1)
                   ? 0
                   : -EINVAL;
    default:
        return -EINVAL;  /* KEY_MOVE is a finger's, RESET the release's */
    }
}

/* A posted key (GridHost.post_key): one more holder of the key, without a finger */
static void post_key(remote_grid *g, const easempe_surface_event *ev)
{
    int kx = ev->x, ky = ev->y;
    uint32_t bit = 1u << kx;
    if (!(g->posted[ky] & bit) == !ev->value || (ev->value && (kx >= g->cfg.cols || ky >= g->cfg.rows)))
        return;  /* held (let go of) by a post already, or down outside the grid shown */
    if (ev->value) {
        g->posted[ky] |= bit;
        if (++g->count[ky][kx] != 1)
            return;
    } else {
        g->posted[ky] &= ~bit;
        if (--g->count[ky][kx] != 0)
            return;
    }
    write_held(g);
    push(g, EASEMPE_EV_KEY, EASEMPE_EV_NO_TOUCH, kx, ky, ev->value, 0, 0, 0, 0, ev->time_ns);
}

void rg_post(remote_grid *g, const easempe_surface_event *ev)
{
    if (g->s == NULL)
        return;
    if (ev->kind == EASEMPE_EV_KEY) {
        post_key(g, ev);
        return;
    }
    if (ev->kind == EASEMPE_EV_BUTTON) {
        /* the held buttons first (Host.button, easempe_surface_push_button) */
        uint32_t mask = easempe_surface_buttons_held_mask(g->s);
        mask = ev->value ? (mask | (1u << ev->x)) : (mask & ~(1u << ev->x));
        easempe_surface_set_buttons_held(g->s, mask);
    } else if (ev->kind == EASEMPE_EV_ENC_KEY) {
        /* the held block's ring keys first (Host.ring_key) */
        uint32_t rings = g->s->held.ring_keys;
        write_held_rings(g, ev->value ? (rings | (1u << ev->x)) : (rings & ~(1u << ev->x)));
    }
    easempe_surface_push(g->s, ev);
    g->pending = 1;
    g->pushed++;
}

void rg_set(remote_grid *g, easempe_surface *s, const easempe_remote_grid *cfg)
{
    if (s != g->s) {
        rg_release(g);
        rg_wake(g);
        g->s = s;
    }
    if (cfg != NULL)
        g->cfg = *cfg;
}

/* ---- The keys (GridHost.key_at, _extra, _press, _release) ----------------------------------- */

static int key_index(double v, int n)
{
    double k = v * n;  /* Python's int(x * cols) clamped: trunc toward 0, then [0, n - 1] */
    if (!(k >= 1.0))
        return 0;
    if (k >= n - 1)
        return n - 1;
    return (int)k;
}

static uint16_t unit16(double f)
{
    f = f > 1.0 ? 1.0 : f < 0.0 ? 0.0 : f;  /* min(1.0, max(0.0, f)) */
    return (uint16_t)model_round(f * 65535);
}

/* fx, fy, z and the flags of a key event (GridHost._extra) */
static void extra(const remote_grid *g, const rg_touch *t, int kx, int ky, uint16_t *fx, uint16_t *fy, uint16_t *z,
                  uint16_t *flags)
{
    *fx = *fy = *z = *flags = 0;
    uint32_t wanted = easempe_surface_load(&g->s->header.events_wanted);
    if (!(wanted & (EASEMPE_SURFACE_WANT_KEY_POS | EASEMPE_SURFACE_WANT_KEY_MOVE)))
        return;
    *fx = unit16(t->x * g->cfg.cols - kx);
    *fy = unit16(t->y * g->cfg.rows - ky);
    *flags = EASEMPE_EV_F_POS;
    if (t->z_level >= 0) {
        *z = (uint16_t)model_round(pow(t->z_level, g->cfg.z.curve) * 65535);
        *flags |= EASEMPE_EV_F_Z;
    }
}

static void press(remote_grid *g, rg_touch *t, int kx, int ky, uint64_t time_us)
{
    t->kx = kx;
    t->ky = ky;
    if (++g->count[ky][kx] == 1) {
        uint16_t fx, fy, z, flags;
        extra(g, t, kx, ky, &fx, &fy, &z, &flags);
        write_held(g);
        push(g, EASEMPE_EV_KEY, t->finger, kx, ky, 1, fx, fy, z, flags, time_us * 1000u);
    }
}

static void release(remote_grid *g, rg_touch *t, uint64_t time_us)
{
    int kx = t->kx, ky = t->ky;
    t->kx = -1;
    if (kx < 0)
        return;
    if (g->count[ky][kx] > 1) {
        g->count[ky][kx]--;
        return;
    }
    g->count[ky][kx] = 0;
    uint16_t fx, fy, z, flags;
    extra(g, t, kx, ky, &fx, &fy, &z, &flags);
    write_held(g);
    push(g, EASEMPE_EV_KEY, t->finger, kx, ky, 0, fx, fy, z, flags, time_us * 1000u);
}

/* GridHost._z: the contact's value through z's mapping, smoothed (ZFollower.follow) */
static void follow_z(const remote_grid *g, rg_touch *t, const model_raw *raw, uint64_t time_us)
{
    const easempe_mapping *z = &g->cfg.z;
    double r;
    if (z->source == EASEMPE_SOURCE_NONE || raw == NULL || !model_raw_value(z->source, raw, &r))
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
}

static int find(const remote_grid *g, int32_t id, int from_device)
{
    for (int i = 0; i < g->ntouches; i++)
        if (g->touches[i].id == id && g->touches[i].from_device == from_device)
            return i;
    return -1;
}

static void lift(remote_grid *g, int i, uint64_t time_us)
{
    rg_touch t = g->touches[i];
    memmove(&g->touches[i], &g->touches[i + 1], (size_t)(g->ntouches - i - 1) * sizeof t);
    g->ntouches--;
    release(g, &t, time_us);
}

static int client_alive(const easempe_surface *s)
{
    return easempe_surface_load(&s->header.client_state) != EASEMPE_SURFACE_STOPPED &&
           easempe_surface_alive(&s->header.client_heartbeat_ms, easempe_surface_now_ms());
}

void rg_input(remote_grid *g, int kind, int32_t id, int from_device, int has_pos, double x, double y,
              const model_raw *raw, uint64_t time_us)
{
    if (g->s == NULL)
        return;
    int i = find(g, id, from_device);
    if (has_pos && (isnan(x) || isnan(y)))
        has_pos = 0;
    if (kind == EASEMPE_DOWN) {
        if (i >= 0)
            lift(g, i, time_us);
        if (!has_pos || !(x >= 0 && x <= 1 && y >= 0 && y <= 1) || g->ntouches >= EASEMPE_MAX_TOUCHES ||
            !client_alive(g->s))
            return;
        int finger = 0;
        for (int used = 1; used;) {  /* the lowest number no touch has */
            used = 0;
            for (int k = 0; k < g->ntouches; k++)
                if (g->touches[k].finger == finger) {
                    used = 1;
                    finger++;
                    break;
                }
        }
        rg_touch *t = &g->touches[g->ntouches++];
        memset(t, 0, sizeof *t);
        t->id = id;
        t->from_device = from_device;
        t->finger = finger < 254 ? finger : 254;
        t->kx = t->ky = -1;
        t->x = x;
        t->y = y;
        t->z_level = -1;
        follow_z(g, t, raw, time_us);
        press(g, t, key_index(x, g->cfg.cols), key_index(y, g->cfg.rows), time_us);
    } else if (kind == EASEMPE_MOVE) {
        if (i < 0 || !has_pos)
            return;
        rg_touch *t = &g->touches[i];
        t->x = x;
        t->y = y;
        follow_z(g, t, raw, time_us);
        int kx = key_index(x, g->cfg.cols), ky = key_index(y, g->cfg.rows);
        if ((kx != t->kx || ky != t->ky) && g->cfg.slide) {
            release(g, t, time_us);
            press(g, t, kx, ky, time_us);
        } else if ((easempe_surface_load(&g->s->header.events_wanted) & EASEMPE_SURFACE_WANT_KEY_MOVE) &&
                   t->kx >= 0) {
            uint16_t fx, fy, z, flags;
            extra(g, t, t->kx, t->ky, &fx, &fy, &z, &flags);
            push(g, EASEMPE_EV_KEY_MOVE, t->finger, t->kx, t->ky, 0, fx, fy, z, flags, time_us * 1000u);
        }
    } else if (i >= 0) {  /* UP, CANCEL */
        if (has_pos) {
            g->touches[i].x = x;
            g->touches[i].y = y;
        }
        lift(g, i, time_us);
    }
}
