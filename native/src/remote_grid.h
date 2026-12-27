/* The remote grid's key events (easempe.h, easempe_set_remote_grid): the touches as keys of a
 * client's grid, written into its shared memory (easempe_surface.h). ease_mpe/grid_host.py's
 * rules, event for event. Single-threaded: the engine thread (or the test) owns it.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef EASEMPE_REMOTE_GRID_H
#define EASEMPE_REMOTE_GRID_H

#include <stdint.h>

#include "easempe.h"
#include "easempe_surface.h"
#include "model.h"

typedef struct rg_touch {
    int32_t id;
    int32_t from_device;
    int32_t finger;             /* event.touch: the lowest number free at its landing (<= 254) */
    int32_t kx, ky;             /* the key it holds, kx -1: none */
    double x, y;                /* the position, the grid rect's 0..1 */
    double z_level;             /* z's smoothed level, < 0: none yet */
    uint64_t z_time;
} rg_touch;

typedef struct remote_grid {
    easempe_surface *s;         /* NULL: no grid */
    easempe_remote_grid cfg;
    rg_touch touches[EASEMPE_MAX_TOUCHES];  /* in landing order */
    int32_t ntouches;
    uint16_t count[EASEMPE_SURFACE_GRID_ROWS][EASEMPE_SURFACE_GRID_COLS];  /* holders per key [y][x]: the
                                 * fingers and a posted key */
    uint32_t posted[EASEMPE_SURFACE_GRID_ROWS];  /* the keys held by posts (bit x of row y) */
    int32_t pending;            /* pushed since the last wake */
    uint64_t pushed;            /* events written (or dropped: the ring was full) */
} remote_grid;

void rg_init(remote_grid *g);
/* A config's validity: 0 or -EINVAL */
int rg_check(const easempe_remote_grid *cfg);
/* Set the memory (NULL: none) and the config; other memory than before: the old one let go of
 * first (rg_release, a wake). */
void rg_set(remote_grid *g, easempe_surface *s, const easempe_remote_grid *cfg);
/* A touch (kind EASEMPE_DOWN / MOVE / UP / CANCEL) at the grid rect's (x, y); has_pos 0: the
 * position is unknown (only an UP is taken then). */
void rg_input(remote_grid *g, int kind, int32_t id, int from_device, int has_pos, double x, double y,
              const model_raw *raw, uint64_t time_us);
/* Every key, ring key and button up (the held blocks cleared; EV_RESET if any touch, key, ring
 * key or button was held), touches and posted keys forgotten */
void rg_release(remote_grid *g);
/* A posted event's validity (easempe_remote_grid_post): 0 or -EINVAL */
int rg_post_check(const easempe_surface_event *ev);
/* A host's event for the other parts (a button, a knob, a ring, a ring key) or a key without a
 * finger into the ring, as the host's helpers write it: the held buttons before EV_BUTTON, the
 * held block's ring keys before EV_ENC_KEY. A posted EV_KEY holds its key as one more finger
 * would (down for the first holder, up for the last; posted twice: once; a key outside the
 * grid's cols x rows: dropped). Nothing without memory. */
void rg_post(remote_grid *g, const easempe_surface_event *ev);
/* Wake the client if this pushed since the last wake (after a touch frame, a command batch) */
void rg_wake(remote_grid *g);
/* Whether a touch is the grid's */
int rg_has(const remote_grid *g, int32_t id, int from_device);

#endif
