/* The JACK MIDI output: a client with the port "mpe_out", fed through a lock-free SPSC ring
 * from the engine thread, events placed in the cycle by their CLOCK_MONOTONIC timestamps.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef EASEMPE_JACK_OUT_H
#define EASEMPE_JACK_OUT_H

#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>

#include "easempe.h"

typedef struct jack_out jack_out;

typedef struct jack_out_stats {
    _Atomic uint64_t dropped, late, clock;
} jack_out_stats;

/* The cycle placement, pure (unit-tested): the offset of an event at frame `frame` in the cycle
 * that starts at `cycle_start` with `nframes` frames, events of the previous period placed one
 * period later (a constant latency of one period). Returns 1 and *offset (clamped to at least
 * `min_offset`), or 0: the event belongs to a later cycle. *late / *clock flag the clamps. */
int jack_place(uint32_t frame, uint32_t cycle_start, uint32_t nframes, uint32_t min_offset,
               uint32_t *offset, int *late, int *clock);

#ifdef EASEMPE_HAVE_JACK
/* Opens the client ("ease-mpe" or "ease-mpe-<suffix>", then "-2", "-3", ... if taken), the port,
 * activates it. 0, or -ENODEV (no server) / -EBUSY (no free name) / -EIO. */
int jack_out_open(jack_out **out, const char *suffix, jack_out_stats *stats);
void jack_out_close(jack_out *j);
/* Engine thread (the one producer): 0 if the ring is full. */
int jack_out_push(jack_out *j, const easempe_midi_message *msg);
/* Wait (up to timeout_ms) until the process callback took everything queued. */
void jack_out_drain(jack_out *j, int timeout_ms);
int jack_out_active(jack_out *j);
/* Whether the server runs realtime, and the process thread's scheduling (policy -1: unknown). */
void jack_out_realtime(jack_out *j, int *server_rt, int *policy, int *priority);
const char *jack_out_name(jack_out *j);
int jack_out_connect(jack_out *j, const char *destination);
#endif

#endif
