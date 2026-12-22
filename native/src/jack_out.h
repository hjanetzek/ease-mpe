/* The JACK MIDI output: a client with the port "mpe_out", fed through a lock-free SPSC ring
 * from the engine thread, events placed in the cycle by their CLOCK_MONOTONIC timestamps,
 * converted to JACK's clock with an offset measured every cycle.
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
    _Atomic int64_t clock_offset_us;    /* jack_get_time() - CLOCK_MONOTONIC (jack_clock_filter) */
    _Atomic uint32_t clock_window_ns;   /* its read window; 0: not measured yet */
} jack_out_stats;

/* The offset between JACK's clock (jack_get_time(): jack2 reads CLOCK_MONOTONIC_RAW, PipeWire's
 * JACK CLOCK_MONOTONIC) and CLOCK_MONOTONIC (the evdev timestamps'), pure (unit-tested): each
 * process cycle reads CLOCK_MONOTONIC, jack_get_time(), CLOCK_MONOTONIC back to back, a sample
 * is the JACK time minus the two reads' midpoint and its window the reads' distance. The narrowest
 * sample of each JACK_CLOCK_WINDOW_US of samples (rejects a read pair split by an interrupt or a
 * preemption) becomes the offset at the window's end (the first sample at once): fresh enough
 * for the clocks' drift (CLOCK_MONOTONIC_RAW runs without NTP's correction, tens of ppm). */
#define JACK_CLOCK_WINDOW_US 100000
typedef struct jack_clock_filter {
    int64_t offset_us;          /* the offset in use */
    uint32_t window_ns;         /* its sample's window; 0: no sample yet */
    int64_t best_us;            /* the current window's narrowest sample */
    uint32_t best_ns;           /* its window; 0: the window has no sample yet */
    uint64_t start_us;          /* the current window's first sample (CLOCK_MONOTONIC) */
} jack_clock_filter;

/* A sample taken at `mono_us`: returns 1 if the offset in use changed (*f's offset_us, window_ns). */
int jack_clock_add(jack_clock_filter *f, uint64_t mono_us, int64_t offset_us, uint32_t window_ns);

/* The cycle placement, pure (unit-tested): the offset of an event at frame `frame` in the cycle
 * that starts at `cycle_start` with `nframes` frames, events of the previous period placed one
 * period later (a constant latency of one period). Returns 1 and *offset (clamped to at least
 * `min_offset`), or 0: the event belongs to a later cycle. *late / *clock flag the clamps. */
int jack_place(uint32_t frame, uint32_t cycle_start, uint32_t nframes, uint32_t min_offset,
               uint32_t *offset, int *late, int *clock);

/* The client names tried: the base, then "-2" ... "-<JACK_NAME_TRIES>" */
#define JACK_NAME_TRIES 9  /* jack_error_text says "-9" */

/* jack_status_t's bits (jack/types.h: a stable ABI; jack_out.c checks them against JACK's own),
 * here so that the name search and the error text build and test without JACK */
#define JACK_ST_FAILURE 0x1u
#define JACK_ST_INVALID_OPTION 0x2u
#define JACK_ST_NAME_NOT_UNIQUE 0x4u
#define JACK_ST_SERVER_STARTED 0x8u
#define JACK_ST_SERVER_FAILED 0x10u
#define JACK_ST_SERVER_ERROR 0x20u
#define JACK_ST_NO_SUCH_CLIENT 0x40u
#define JACK_ST_LOAD_FAILURE 0x80u
#define JACK_ST_INIT_FAILURE 0x100u
#define JACK_ST_SHM_FAILURE 0x200u
#define JACK_ST_VERSION_ERROR 0x400u
#define JACK_ST_BACKEND_ERROR 0x800u
#define JACK_ST_CLIENT_ZOMBIE 0x1000u

/* How the name search opens a client (pure: the unit test stubs it): `exact` asks for exactly
 * `name` (JackUseExactName), else the server may rename it; NULL and *status on failure. */
typedef struct jack_open_ops {
    void *(*open)(void *ctx, const char *name, int exact, uint32_t *status);
    void (*close)(void *ctx, void *client);
    void *ctx;
} jack_open_ops;

/* Opens `base`, else "<base>-2" ... "<base>-<JACK_NAME_TRIES>", each with the exact name. A name
 * is taken if the server says JackNameNotUnique (PipeWire, jack1), or, since jack2 reports every
 * refusal after reaching the server as JackFailure | JackServerError (it overwrites the
 * JackNameNotUnique its server sent), if a probe without the exact name opens (the server works,
 * so the name was the problem; the probe closes again at once; one probe per search).
 * 0 and *client, or -ENODEV (no server) / -EBUSY (every name taken) / -EIO (the server refused);
 * *status: the last refusal's bits (0 on success). `name` (size >= 80) gets the name opened. */
int jack_open_unique(const jack_open_ops *ops, const char *base, void **client, char *name, uint32_t *status);

/* The text of a JACK open error (jack_out_open's, easempe_stats.jack_error) with the status
 * bits decoded: "server not running (status: failure, server failed)". "" for 0. */
size_t jack_error_text(int32_t error, uint32_t status, char *buf, size_t size);

#ifdef EASEMPE_HAVE_JACK
/* Opens the client ("ease-mpe" or "ease-mpe-<suffix>", then "-2" ... "-9" if taken:
 * jack_open_unique), the port, activates it. 0, or -ENODEV (no server) / -EBUSY (no free name) /
 * -EIO (refused, or the port or the activation failed); *status: JACK's status bits. */
int jack_out_open(jack_out **out, const char *suffix, jack_out_stats *stats, uint32_t *status);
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
