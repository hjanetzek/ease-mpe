/* The evdev side: the multitouch protocol B parser (pure, fed event by event, also by a replay)
 * and the device: open, capabilities, autodetection, SYN_DROPPED resync.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef EASEMPE_EVDEV_H
#define EASEMPE_EVDEV_H

#include <stddef.h>
#include <stdint.h>

#include "easempe.h"

#define MT_MAX_SLOTS 64
#define MT_UNKNOWN INT32_MIN  /* an orientation not reported */

typedef struct mt_slot {
    int32_t tid;        /* ABS_MT_TRACKING_ID as last set, -1 none */
    int32_t x, y, pressure, major, minor;
    int32_t wmajor, wminor;  /* ABS_MT_WIDTH_MAJOR / MINOR, -1 unknown */
    int32_t orientation;     /* ABS_MT_ORIENTATION, MT_UNKNOWN unknown */
    int32_t reported;   /* the id reported down (-1 none) */
    int32_t dirty;
} mt_slot;

/* A touch out of a frame: kind EASEMPE_DOWN / MOVE / UP, raw device values (-1 unknown). */
typedef void (*mt_touch_fn)(void *user, int kind, int32_t id, const mt_slot *slot, uint64_t time_us);

typedef struct mt_parser {
    mt_slot slots[MT_MAX_SLOTS];
    int32_t nslots;
    int32_t cur;
    int32_t dropped;    /* after SYN_DROPPED: events ignored up to the next SYN_REPORT */
    int32_t fd;         /* the device for the resync, -1 none (replay) */
    int32_t has_pressure, has_major, has_minor;  /* the axes the resync reads */
    int32_t has_wmajor, has_wminor, has_orientation;
    uint64_t syn_dropped;
    mt_touch_fn fn;
    void *user;
} mt_parser;

void mt_init(mt_parser *p, int32_t nslots, int fd, mt_touch_fn fn, void *user);
/* One event. A SYN_REPORT ends a frame: first the ups (in slot order), then the downs and
 * moves (in slot order). */
void mt_feed(mt_parser *p, const easempe_input_event *ev);
/* The slots' state from the device (EVIOCGMTSLOTS) after a SYN_DROPPED. */
int mt_resync(mt_parser *p);

/* Capabilities (bit arrays as EVIOCGPROP / EVIOCGBIT give them): a direct-touch multitouch
 * device with slots and positions, and not a pen. */
int evdev_caps_match(const unsigned long *props, const unsigned long *abs_bits, const unsigned long *key_bits);
/* The multitouch devices of a directory (easempe_list_devices on /dev/input), by event number;
 * usable_only: only those "auto" may pick. The count, or -errno. */
int evdev_list(const char *dir, easempe_device_entry *entries, size_t max, int usable_only);
/* Open read-only, non-blocking, CLOCK_MONOTONIC timestamps, the device info: the fd or -errno. */
int evdev_open(const char *path, easempe_device_info *info);

#endif
