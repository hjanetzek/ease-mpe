/* easempe_surface.h: the remote control surfaces of ease-mpe (a grid of keys, arc rings, buttons,
 * knobs, a display), shown and played by ease-mpe and driven by a client (a norns instance; later
 * zynseq, Anton, ...).
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * doc/CONTROL_SURFACE_PLAN.md describes the design; this header is the contract. One shared
 * memory file per client instance, mapped by the client and by one ease-mpe (the host):
 *
 *   $EASEMPE_SURFACE_DIR, else $XDG_RUNTIME_DIR/ease-mpe, else /tmp/ease-mpe-<uid>
 *       (mode 0700) / surface-<client>-<instance>.shm (mode 0600), e.g. surface-norns-0.shm
 *
 * - The client creates the file (written to a .tmp name, then renamed into place: a reader never
 *   sees it half made), writes the LED, label, controls and display blocks and reads the event
 *   ring; it removes the file when it ends. A restarted client makes a new file (a new inode and
 *   client_id).
 * - The host (ease-mpe) finds the files by scanning the directory, claims one with
 *   flock(LOCK_EX | LOCK_NB) on the file (one host per surface; the kernel drops the lock when
 *   the host dies), reads the client's blocks and writes the event ring and the held blocks.
 * - Presence: each side renews its heartbeat word (CLOCK_MONOTONIC ms, the low 32 bits, never 0)
 *   every EASEMPE_SURFACE_HEARTBEAT_MS; a heartbeat older than EASEMPE_SURFACE_LAPSE_MS (or 0)
 *   means that side is gone: the client unplugs its virtual grid/arc, the host hides them.
 * - The blocks are sequence locks: the writer makes seq odd, writes, makes it even again; a reader
 *   copies and keeps the copy only if seq was even and unchanged (easempe_surface_read). seq
 *   moves only on a real change (easempe_surface_update compares first): seq / 2 is the frame,
 *   so a reader that polls seq redraws only when something changed.
 * - The event ring is single-producer (the host) single-consumer (the client), lock-free: the
 *   host owns head, the client tail; a full ring drops the new event and counts it (dropped);
 *   the held blocks then tell the client which keys and buttons are down.
 * - The display (version 1.1) is a double buffer: the client fills the buffer the host isn't
 *   told to read, then flips `which`; per-buffer generations catch a reader that was overtaken
 *   (easempe_surface_display_publish / _display_read).
 * - Waking (Linux): instead of polling, the client may sleep on the ring's head word
 *   (easempe_surface_wait: a shared futex, with a timeout); the host wakes it after its pushes
 *   (easempe_surface_wake: one load when nobody waits). The ring's waiting word says whether
 *   the client sleeps or is about to.
 *
 * Layout rules: fixed-width fields only, no pointers, natural alignment, every offset explicit
 * and asserted below, so the file is identical on x86_64, i686, aarch64 and armv7. Native byte
 * order (one computer). The words accessed without a lock (heartbeats, flags, seq, head, tail,
 * dropped) are 32-bit: a single aligned load or store on every target, also from Python.
 *
 * Atomics: plain integer fields, accessed through the GCC/Clang __atomic builtins (the helpers
 * below). They work alike in C and C++ on the same memory; <stdatomic.h>'s _Atomic and C++'s
 * std::atomic aren't one layout contract across the two languages.
 *
 * Versioning: version_major changes with any incompatible change (no compatibility code: a host
 * and a client of different majors don't talk). version_minor counts additions in reserved
 * space (zero there means "not set") or new blocks at the end (a feature bit, a larger size).
 * Each block also carries its size. A side accepts a file of its major whose size is at least
 * its own sizeof(easempe_surface) (easempe_surface_valid): a newer minor's file is fine (its
 * additions are unknown and left alone), an older minor's smaller file is refused (EPROTO), so a
 * host built for 1.1 talks to 1.1 clients and later, not to 1.0 ones. There is no code for the
 * features a smaller file lacks.
 *
 * Version 1.1 appended the controls (buttons, knobs), the held buttons and the display (its
 * descriptor and two frame buffers) after the 1.0 layout: every 1.0 offset is unchanged.
 *
 * Coordinates: grid keys x from the left, y from the top, 0-based, as the client's device has
 * them (norns: not rotated; a monome rotation is the client's business). Ring LEDs: 0 at the top,
 * clockwise. Levels 0-15.
 *
 * Define EASEMPE_SURFACE_NO_POSIX for the layout and the lock-free helpers only (no libc: the
 * cross-target layout check uses it). The file helpers need POSIX 2008 and flock: build with
 * -std=gnu11 / gnu++11 or later, or define _GNU_SOURCE (or _DEFAULT_SOURCE) before the first
 * system header.
 */
#ifndef EASEMPE_SURFACE_H
#define EASEMPE_SURFACE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define EASEMPE_SURFACE_MAGIC 0x46525345u /* "ESRF" */
#define EASEMPE_SURFACE_VERSION_MAJOR 1u
#define EASEMPE_SURFACE_VERSION_MINOR 1u

#define EASEMPE_SURFACE_HEARTBEAT_MS 250u
#define EASEMPE_SURFACE_LAPSE_MS 2000u /* no heartbeat for this long: that side is gone */

#define EASEMPE_SURFACE_GRID_COLS 32   /* the most columns and rows a grid has */
#define EASEMPE_SURFACE_GRID_ROWS 32
#define EASEMPE_SURFACE_RINGS 4        /* arc rings */
#define EASEMPE_SURFACE_RING_LEDS 64
#define EASEMPE_SURFACE_LABEL 8        /* bytes of a key's name: UTF-8, NUL-padded, no terminator needed */
#define EASEMPE_SURFACE_GROUPS 32
#define EASEMPE_SURFACE_EVENTS 256     /* event ring slots, a power of two */
#define EASEMPE_SURFACE_TICKS_PER_TURN 1024 /* arc rotation, as norns' SN_ARC_ENC */
#define EASEMPE_SURFACE_BUTTONS 8      /* buttons (norns: K1-K3) */
#define EASEMPE_SURFACE_KNOBS 8        /* endless knobs (norns: E1-E3) */
#define EASEMPE_SURFACE_CONTROL_NAME 8 /* bytes of a button's or knob's name: UTF-8, NUL-padded */
#define EASEMPE_SURFACE_DISPLAY_MAX 131072 /* bytes of a display frame (norns' largest: a full-canvas
                                            * bitmap is 32 KB + 64) */
#define EASEMPE_SURFACE_DISPLAY_PATH 128   /* bytes of the display's resources path, NUL-terminated */

/* header.features: the blocks the client fills */
#define EASEMPE_SURFACE_F_GRID (1u << 0)
#define EASEMPE_SURFACE_F_ARC (1u << 1)
#define EASEMPE_SURFACE_F_LABELS (1u << 2)
#define EASEMPE_SURFACE_F_BUTTONS (1u << 3) /* 1.1: the controls block's buttons */
#define EASEMPE_SURFACE_F_KNOBS (1u << 4)   /* 1.1: the controls block's knobs */
#define EASEMPE_SURFACE_F_DISPLAY (1u << 5) /* 1.1: the display */

/* header.client_state */
enum { EASEMPE_SURFACE_STARTING = 0, EASEMPE_SURFACE_READY = 1, EASEMPE_SURFACE_STOPPED = 2 };

/* header.events_wanted: the optional events the client takes (keys, rings, RESET always come) */
#define EASEMPE_SURFACE_WANT_KEY_MOVE (1u << 0) /* EASEMPE_EV_KEY_MOVE: a held key's position, Z */
#define EASEMPE_SURFACE_WANT_KEY_POS (1u << 1)  /* fx, fy, z on EASEMPE_EV_KEY as well */

/* header.host_flags */
#define EASEMPE_SURFACE_GRID_PLUGGED (1u << 0) /* the host offers the grid: the client plugs its device */
#define EASEMPE_SURFACE_GRID_VISIBLE (1u << 1) /* and shows it right now */
#define EASEMPE_SURFACE_ARC_PLUGGED (1u << 2)
#define EASEMPE_SURFACE_ARC_VISIBLE (1u << 3)
#define EASEMPE_SURFACE_BUTTONS_PLUGGED (1u << 4) /* 1.1 */
#define EASEMPE_SURFACE_BUTTONS_VISIBLE (1u << 5)
#define EASEMPE_SURFACE_KNOBS_PLUGGED (1u << 6)
#define EASEMPE_SURFACE_KNOBS_VISIBLE (1u << 7)
#define EASEMPE_SURFACE_DISPLAY_PLUGGED (1u << 8) /* the host shows the client's display: it may draw */
#define EASEMPE_SURFACE_DISPLAY_VISIBLE (1u << 9) /* and it is on screen now: without it the client
                                                   * may skip publishing frames */

#define EASEMPE_SURFACE_GRID_MAGIC 0x44495247u   /* "GRID" */
#define EASEMPE_SURFACE_ARC_MAGIC 0x20435241u    /* "ARC " */
#define EASEMPE_SURFACE_LABELS_MAGIC 0x4c42414cu /* "LABL" */
#define EASEMPE_SURFACE_HELD_MAGIC 0x444c4548u   /* "HELD" */
#define EASEMPE_SURFACE_RING_MAGIC 0x53545645u   /* "EVTS" */
#define EASEMPE_SURFACE_CONTROLS_MAGIC 0x4c525443u /* "CTRL" */
#define EASEMPE_SURFACE_BUTTONS_MAGIC 0x534e5442u  /* "BTNS" */
#define EASEMPE_SURFACE_DISPLAY_MAGIC 0x50534944u  /* "DISP" */

/* The file's header: the first 128 bytes the client's, the next 128 the host's (two cache lines
 * each: the sides don't share a line). */
typedef struct {
    /* written by the client */
    uint32_t magic;               /*   0 EASEMPE_SURFACE_MAGIC */
    uint32_t version_major;       /*   4 */
    uint32_t version_minor;       /*   8 */
    uint32_t size;                /*  12 of the whole file: sizeof(easempe_surface) */
    uint32_t features;            /*  16 EASEMPE_SURFACE_F_* */
    uint32_t client_pid;          /*  20 */
    uint32_t client_id;           /*  24 new at every start of the client (never 0) */
    uint32_t instance;            /*  28 the client's instance number (norns: NORNS_INSTANCE) */
    uint32_t client_heartbeat_ms; /*  32 CLOCK_MONOTONIC ms (low 32 bits, never 0) */
    uint32_t client_state;        /*  36 EASEMPE_SURFACE_STARTING, _READY, _STOPPED */
    uint32_t grid_wanted_cols;    /*  40 the grid the client has (0: none) */
    uint32_t grid_wanted_rows;    /*  44 */
    uint32_t arc_wanted_rings;    /*  48 the arc's rings (0: none, 1-4) */
    uint32_t events_wanted;       /*  52 EASEMPE_SURFACE_WANT_* */
    uint32_t client_reserved[2];  /*  56 */
    char client_name[32];         /*  64 the kind of client, [a-z0-9_]: "norns" (also in the file name) */
    char client_title[32];        /*  96 what a person reads: "norns 1" */
    /* written by the host */
    uint32_t host_pid;            /* 128 0: no host */
    uint32_t host_id;             /* 132 new at every attach of a host (never 0) */
    uint32_t host_heartbeat_ms;   /* 136 CLOCK_MONOTONIC ms (low 32 bits, never 0) */
    uint32_t host_flags;          /* 140 EASEMPE_SURFACE_GRID_PLUGGED, ... */
    uint32_t grid_request_cols;   /* 144 the size the host's user picked (0: no wish); the client may follow */
    uint32_t grid_request_rows;   /* 148 */
    uint32_t arc_request_rings;   /* 152 */
    uint32_t host_reserved0;      /* 156 */
    char host_name[32];           /* 160 "ease-mpe" */
    uint32_t host_reserved[16];   /* 192 */
} easempe_surface_header;         /* 256 */

/* Every block starts with this. seq: odd while its writer writes; it moves only on a change. */
typedef struct {
    uint32_t magic; /* the block's EASEMPE_SURFACE_*_MAGIC */
    uint32_t size;  /* the block's size */
    uint32_t seq;
    uint32_t reserved;
} easempe_surface_block;          /* 16 */

/* The grid's lights (client) */
typedef struct {
    easempe_surface_block h;
    uint32_t cols, rows;          /* the size the levels are for (0: no grid) */
    uint32_t intensity;           /* 0-15, the whole grid's brightness (monome's /grid/led/intensity) */
    uint32_t flags;               /* none yet */
    uint8_t level[EASEMPE_SURFACE_GRID_ROWS][EASEMPE_SURFACE_GRID_COLS]; /* [y][x], 0-15 */
    uint8_t reserved[32];
} easempe_surface_grid;           /* 1088 */

/* The arc's rings (client) */
typedef struct {
    easempe_surface_block h;
    uint32_t rings;               /* 0: no arc, 1-4 */
    uint32_t intensity;           /* 0-15 */
    uint32_t flags;               /* none yet */
    uint32_t reserved0;
    uint8_t level[EASEMPE_SURFACE_RINGS][EASEMPE_SURFACE_RING_LEDS]; /* [ring][led], led 0 at the top, clockwise */
    float dot[EASEMPE_SURFACE_RINGS]; /* where each knob's dot is, in turns 0..1 from the top; < 0: none */
    uint32_t reserved[20];
} easempe_surface_arc;            /* 384 */

/* A named rectangle of keys (0-based, inclusive) */
enum { EASEMPE_SURFACE_GROUP_OUTLINE = 0, EASEMPE_SURFACE_GROUP_REGION = 1 };
typedef struct {
    uint8_t x1, y1, x2, y2;
    uint8_t style;                /* EASEMPE_SURFACE_GROUP_OUTLINE (a frame), _REGION (a filled area) */
    uint8_t reserved[3];
    char name[16];                /* UTF-8, NUL-padded */
} easempe_surface_group;          /* 24 */

/* What the keys and rings do right now (client; replaces norns-ease's .labels file) */
enum { EASEMPE_SURFACE_SCRIPT_NONE = 0, EASEMPE_SURFACE_SCRIPT_OWN = 1, EASEMPE_SURFACE_SCRIPT_OVERLAY = 2 };
typedef struct {
    easempe_surface_block h;
    uint32_t cols, rows;          /* the size the key names are for (0: no names) */
    uint32_t group_count;         /* 0..EASEMPE_SURFACE_GROUPS */
    uint32_t script_kind;         /* EASEMPE_SURFACE_SCRIPT_*: where the names come from */
    char script[32];              /* the script's name */
    char title[64];               /* the page, the focus, held modifiers */
    char ring[EASEMPE_SURFACE_RINGS][16]; /* each arc ring's name */
    easempe_surface_group group[EASEMPE_SURFACE_GROUPS];
    char key[EASEMPE_SURFACE_GRID_ROWS][EASEMPE_SURFACE_GRID_COLS][EASEMPE_SURFACE_LABEL]; /* [y][x] */
    uint8_t reserved[64];
} easempe_surface_labels;         /* 9216 */

/* The keys held on the host right now (host): after an overflow (ring.dropped moved) the client
 * makes its keys match this */
typedef struct {
    easempe_surface_block h;
    uint32_t key[EASEMPE_SURFACE_GRID_ROWS]; /* [y]: bit x set while key (x, y) is held */
    uint32_t ring_keys;           /* bit n while ring n's key is held */
    uint32_t reserved[11];
} easempe_surface_held;           /* 192 */

/* The event ring's control words: head the host's, tail the client's, each on its own line */
typedef struct {
    uint32_t magic;               /*   0 EASEMPE_SURFACE_RING_MAGIC */
    uint32_t size;                /*   4 this struct and the slots */
    uint32_t capacity;            /*   8 EASEMPE_SURFACE_EVENTS */
    uint32_t slot_size;           /*  12 sizeof(easempe_surface_event) */
    uint32_t dropped;             /*  16 host: events not written (the ring was full), counts up */
    uint32_t reserved0[11];
    uint32_t head;                /*  64 host: events written (runs freely, masked) */
    uint32_t reserved1[15];
    uint32_t tail;                /* 128 client: events taken */
    uint32_t waiting;             /* 132 client: 1 while it sleeps (or is about to) on head's futex */
    uint32_t reserved2[14];
} easempe_surface_ring;           /* 192 */

/* easempe_surface_event.kind */
enum {
    EASEMPE_EV_NONE = 0,
    EASEMPE_EV_KEY = 1,           /* grid key (x, y): value 1 down, 0 up */
    EASEMPE_EV_KEY_MOVE = 2,      /* a held key's finger moved (fx, fy, z), value 0; if wanted */
    EASEMPE_EV_ENC = 3,           /* ring x turned: value ticks (EASEMPE_SURFACE_TICKS_PER_TURN to the turn, + clockwise) */
    EASEMPE_EV_ENC_KEY = 4,       /* ring x's key: value 1 down, 0 up */
    EASEMPE_EV_RESET = 5,         /* every key, ring key and button is up (the host attached, hid the surface, lost its touches) */
    EASEMPE_EV_BUTTON = 6,        /* 1.1: button x (0-based): value 1 down, 0 up */
    EASEMPE_EV_KNOB = 7           /* 1.1: knob x turned: value signed steps (1 a detent, + clockwise), EASEMPE_EV_F_FINE */
};
/* easempe_surface_event.flags */
#define EASEMPE_EV_F_POS (1u << 0)  /* fx, fy are set */
#define EASEMPE_EV_F_Z (1u << 1)    /* z is set */
#define EASEMPE_EV_F_FINE (1u << 2) /* ENC, KNOB: turned with the fine modifier (already scaled) */
#define EASEMPE_EV_NO_TOUCH 0xffu   /* touch: not from a finger (a script, the mouse) */

typedef struct easempe_surface_event { /* tagged: easempe.h declares it (easempe_remote_grid_post) */
    uint64_t time_ns;             /*  0 CLOCK_MONOTONIC (the touch's evdev time) */
    uint8_t kind;                 /*  8 EASEMPE_EV_* */
    uint8_t touch;                /*  9 the finger (0-254) that made it, EASEMPE_EV_NO_TOUCH */
    uint8_t x, y;                 /* 10 key column and row; ENC, ENC_KEY: x the ring */
    int32_t value;                /* 12 */
    uint16_t fx, fy;              /* 16 the finger in the key: 0 left / top .. 65535 right / bottom */
    uint16_t z;                   /* 20 contact (area or pressure), 0..65535 */
    uint16_t flags;               /* 22 EASEMPE_EV_F_* */
} easempe_surface_event;          /* 24 */

/* ---- Version 1.1: buttons, knobs, a display (appended after 1.0's events) -------------- */

/* easempe_surface_controls.button_flags[] */
#define EASEMPE_SURFACE_BUTTON_MODIFIER (1u << 0) /* stays usable while other buttons are held (norns' K1) */
#define EASEMPE_SURFACE_NO_LED 0xffu              /* button_led[]: the button has no light */

/* The buttons and knobs the client has (client). Buttons send EASEMPE_EV_BUTTON, knobs
 * EASEMPE_EV_KNOB (not the arc's ENC / ENC_KEY). */
typedef struct {
    easempe_surface_block h;      /*   0 */
    uint32_t button_count;        /*  16 0..EASEMPE_SURFACE_BUTTONS */
    uint32_t knob_count;          /*  20 0..EASEMPE_SURFACE_KNOBS */
    uint32_t flags;               /*  24 none yet */
    uint32_t reserved0;           /*  28 */
    char button[EASEMPE_SURFACE_BUTTONS][EASEMPE_SURFACE_CONTROL_NAME]; /*  32 names ("K1"), NUL-padded */
    char knob[EASEMPE_SURFACE_KNOBS][EASEMPE_SURFACE_CONTROL_NAME];     /*  96 names ("E1") */
    uint16_t knob_steps[EASEMPE_SURFACE_KNOBS]; /* 160 steps per turn, for the host's drawing (0: its default) */
    uint8_t button_flags[EASEMPE_SURFACE_BUTTONS]; /* 176 EASEMPE_SURFACE_BUTTON_* */
    uint8_t button_led[EASEMPE_SURFACE_BUTTONS];   /* 184 0-15, EASEMPE_SURFACE_NO_LED (init's value) */
    uint8_t reserved[64];         /* 192 */
} easempe_surface_controls;       /* 256 */

/* The buttons held on the host right now (host): written before every EASEMPE_EV_BUTTON (and
 * cleared before EASEMPE_EV_RESET), so a client that lost events (ring.dropped moved) makes its
 * buttons match it. Separate from the grid's held block (which the engine may write). */
typedef struct {
    easempe_surface_block h;      /*   0 */
    uint32_t buttons;             /*  16 bit n while button n is held */
    uint32_t reserved[11];        /*  20 */
} easempe_surface_buttons_held;   /*  64 */

/* easempe_surface_display.format: what the frames' bytes are */
enum {
    EASEMPE_SURFACE_DISPLAY_NONE = 0,
    EASEMPE_SURFACE_DISPLAY_NORNS_ND = 1, /* norns' display list "ND" v1 (norns-ease linux/display-list.md) */
    EASEMPE_SURFACE_DISPLAY_GRAY8 = 2,    /* pixels, a byte each (0 black - 255 white), rows of width bytes */
    EASEMPE_SURFACE_DISPLAY_ARGB32 = 3    /* pixels, a native-endian uint32 each, premultiplied alpha
                                           * (cairo's ARGB32), rows of 4 * width bytes */
};

/* One of the display's two frame buffers */
typedef struct {
    uint32_t length;              /*   0 bytes of the frame in the buffer */
    uint32_t generation;          /*   4 the buffer's lock: odd while the client writes it */
    uint32_t frame;               /*   8 the frame number it holds */
    uint32_t reserved;            /*  12 */
} easempe_surface_display_buffer; /*  16 */

/* The client's display (client). seq locks the descriptor (format .. resources); the frames are
 * in the file's display_data[2], each buffer locked by its own generation:
 * - the client writes the buffer `which` doesn't name (generation odd, the bytes, length, frame,
 *   generation even), then stores which (release), then frame (release): it never writes the
 *   buffer the host is told to read;
 * - the host polls frame and, when it moved, reads which (acquire), the buffer's generation
 *   (acquire; odd: retry), copies length bytes, and keeps the copy only if the generation and
 *   which are unchanged. The window: a host that read which, and is still copying when the
 *   client has published one frame (into the other buffer) and begun the next (into this one),
 *   sees the generation move and tries again with the new which. The check of which keeps the
 *   frames in order: a host whose which is a flip behind may find a newer frame complete in the
 *   buffer that isn't published yet, and an older one after it (easempe_surface_display_read). */
typedef struct {
    easempe_surface_block h;      /*   0 */
    uint32_t format;              /*  16 EASEMPE_SURFACE_DISPLAY_* */
    uint32_t width, height;       /*  20 pixels (norns: 128 x 64) */
    uint32_t flags;               /*  28 none yet */
    char resources[EASEMPE_SURFACE_DISPLAY_PATH]; /* 32 the client's resources (norns: its fonts for
                                                   * TEXT, "/usr/share/norns/resources"), NUL-terminated */
    uint32_t which;               /* 160 the buffer with the latest frame (0, 1) */
    uint32_t frame;               /* 164 frames published (0: none yet): the host redraws when it moved */
    uint32_t reserved0[6];        /* 168 */
    easempe_surface_display_buffer buf[2]; /* 192 */
    uint8_t reserved[32];         /* 224 */
} easempe_surface_display;        /* 256 */

/* The whole file */
typedef struct {
    easempe_surface_header header; /*     0 */
    easempe_surface_grid grid;     /*   256 client */
    easempe_surface_arc arc;       /*  1344 client */
    easempe_surface_labels labels; /*  1728 client */
    easempe_surface_held held;     /* 10944 host */
    easempe_surface_ring ring;     /* 11136 host and client */
    easempe_surface_event events[EASEMPE_SURFACE_EVENTS]; /* 11328 host */
    /* version 1.1 */
    easempe_surface_controls controls;         /*  17472 client */
    easempe_surface_buttons_held buttons_held; /*  17728 host */
    easempe_surface_display display;           /*  17792 client */
    uint8_t display_data[2][EASEMPE_SURFACE_DISPLAY_MAX]; /* 18048 client: the frame buffers */
} easempe_surface;                 /* 280192 */

/* ---- The layout of version 1.1: identical on every data model ---------------------------- */

#ifdef __cplusplus
#define EASEMPE_SURFACE_ASSERT(c, m) static_assert(c, m)
#else
#define EASEMPE_SURFACE_ASSERT(c, m) _Static_assert(c, m)
#endif
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_header) == 256, "header");
EASEMPE_SURFACE_ASSERT(offsetof(easempe_surface_header, client_state) == 36, "client_state");
EASEMPE_SURFACE_ASSERT(offsetof(easempe_surface_header, client_name) == 64, "client_name");
EASEMPE_SURFACE_ASSERT(offsetof(easempe_surface_header, host_pid) == 128, "host side");
EASEMPE_SURFACE_ASSERT(offsetof(easempe_surface_header, host_name) == 160, "host_name");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_block) == 16, "block");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_grid) == 1088 && offsetof(easempe_surface_grid, level) == 32, "grid");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_arc) == 384 && offsetof(easempe_surface_arc, dot) == 288, "arc");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_group) == 24, "group");
EASEMPE_SURFACE_ASSERT(offsetof(easempe_surface_labels, group) == 192 && offsetof(easempe_surface_labels, key) == 960, "labels");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_labels) == 9216, "labels size");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_held) == 192, "held");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_ring) == 192 && offsetof(easempe_surface_ring, head) == 64 &&
                       offsetof(easempe_surface_ring, tail) == 128 && offsetof(easempe_surface_ring, waiting) == 132,
                       "ring");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_event) == 24 && offsetof(easempe_surface_event, value) == 12 &&
                       offsetof(easempe_surface_event, flags) == 22, "event");
EASEMPE_SURFACE_ASSERT(offsetof(easempe_surface, grid) == 256 && offsetof(easempe_surface, arc) == 1344 &&
                       offsetof(easempe_surface, labels) == 1728 && offsetof(easempe_surface, held) == 10944 &&
                       offsetof(easempe_surface, ring) == 11136 && offsetof(easempe_surface, events) == 11328,
                       "blocks");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_controls) == 256 && offsetof(easempe_surface_controls, button) == 32 &&
                       offsetof(easempe_surface_controls, knob) == 96 &&
                       offsetof(easempe_surface_controls, knob_steps) == 160 &&
                       offsetof(easempe_surface_controls, button_flags) == 176 &&
                       offsetof(easempe_surface_controls, button_led) == 184 &&
                       offsetof(easempe_surface_controls, reserved) == 192, "controls");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_buttons_held) == 64 && offsetof(easempe_surface_buttons_held, buttons) == 16,
                       "buttons held");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_display_buffer) == 16, "display buffer");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface_display) == 256 && offsetof(easempe_surface_display, resources) == 32 &&
                       offsetof(easempe_surface_display, which) == 160 && offsetof(easempe_surface_display, frame) == 164 &&
                       offsetof(easempe_surface_display, buf) == 192, "display");
EASEMPE_SURFACE_ASSERT(offsetof(easempe_surface, controls) == 17472 && offsetof(easempe_surface, buttons_held) == 17728 &&
                       offsetof(easempe_surface, display) == 17792 && offsetof(easempe_surface, display_data) == 18048,
                       "1.1 blocks");
EASEMPE_SURFACE_ASSERT(sizeof(easempe_surface) == 280192, "file");
EASEMPE_SURFACE_ASSERT((EASEMPE_SURFACE_EVENTS & (EASEMPE_SURFACE_EVENTS - 1)) == 0, "a power of two");

/* ---- Lock-free helpers (no libc) --------------------------------------------------------- */

static inline uint32_t easempe_surface_load(const uint32_t *word)
{
    return __atomic_load_n(word, __ATOMIC_ACQUIRE);
}

static inline void easempe_surface_store(uint32_t *word, uint32_t value)
{
    __atomic_store_n(word, value, __ATOMIC_RELEASE);
}

/* A heartbeat word's value for now_ms (never 0: 0 means "none") */
static inline uint32_t easempe_surface_beat(uint64_t now_ms)
{
    uint32_t v = (uint32_t)now_ms;
    return v ? v : 1u;
}

/* Whether a heartbeat word is fresh at now_ms (wrap-safe) */
static inline int easempe_surface_alive(const uint32_t *heartbeat, uint64_t now_ms)
{
    uint32_t beat = easempe_surface_load(heartbeat);
    return beat != 0 && (uint32_t)((uint32_t)now_ms - beat) < EASEMPE_SURFACE_LAPSE_MS;
}

/* A block's seq (poll it; frame = seq / 2) */
static inline uint32_t easempe_surface_seq(const easempe_surface_block *h)
{
    return __atomic_load_n(&h->seq, __ATOMIC_ACQUIRE);
}

/* Writer (one per block): around changing a block's contents */
static inline void easempe_surface_write_begin(easempe_surface_block *h)
{
    uint32_t s = __atomic_load_n(&h->seq, __ATOMIC_RELAXED);
    __atomic_store_n(&h->seq, s | 1u, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_RELEASE);
}

static inline void easempe_surface_write_end(easempe_surface_block *h)
{
    uint32_t s = __atomic_load_n(&h->seq, __ATOMIC_RELAXED);
    __atomic_store_n(&h->seq, (s | 1u) + 1u, __ATOMIC_RELEASE);
}

/* Writer: n bytes from src to dst (inside the block of h) only if they differ. 1: written */
static inline int easempe_surface_update(easempe_surface_block *h, void *dst, const void *src, size_t n)
{
    if (__builtin_memcmp(dst, src, n) == 0)
        return 0;
    easempe_surface_write_begin(h);
    __builtin_memcpy(dst, src, n);
    easempe_surface_write_end(h);
    return 1;
}

/* Reader: a consistent copy of n bytes at src (inside the block of h). 1: copied, *seq its seq;
 * 0: the writer was busy every time (try again at the next frame) */
static inline int easempe_surface_read(const easempe_surface_block *h, const void *src, void *out, size_t n,
                                       uint32_t *seq)
{
    for (int tries = 0; tries < 64; tries++) {
        uint32_t s1 = __atomic_load_n(&h->seq, __ATOMIC_ACQUIRE);
        if (s1 & 1u)
            continue;
        __builtin_memcpy(out, src, n);
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        if (__atomic_load_n(&h->seq, __ATOMIC_RELAXED) == s1) {
            if (seq)
                *seq = s1;
            return 1;
        }
    }
    return 0;
}

/* Host: put an event in the ring. 1: put; 0: full (counted in dropped) */
static inline int easempe_surface_push(easempe_surface *s, const easempe_surface_event *ev)
{
    uint32_t head = __atomic_load_n(&s->ring.head, __ATOMIC_RELAXED);
    uint32_t tail = __atomic_load_n(&s->ring.tail, __ATOMIC_ACQUIRE);
    if (head - tail >= EASEMPE_SURFACE_EVENTS) {
        __atomic_store_n(&s->ring.dropped, __atomic_load_n(&s->ring.dropped, __ATOMIC_RELAXED) + 1u,
                         __ATOMIC_RELEASE);
        return 0;
    }
    s->events[head & (EASEMPE_SURFACE_EVENTS - 1)] = *ev;
    __atomic_store_n(&s->ring.head, head + 1u, __ATOMIC_RELEASE);
    return 1;
}

/* Client: take the oldest event. 1: taken; 0: none */
static inline int easempe_surface_pop(easempe_surface *s, easempe_surface_event *ev)
{
    uint32_t tail = __atomic_load_n(&s->ring.tail, __ATOMIC_RELAXED);
    uint32_t head = __atomic_load_n(&s->ring.head, __ATOMIC_ACQUIRE);
    if (head == tail)
        return 0;
    *ev = s->events[tail & (EASEMPE_SURFACE_EVENTS - 1)];
    __atomic_store_n(&s->ring.tail, tail + 1u, __ATOMIC_RELEASE);
    return 1;
}

/* Client: empty the ring without reading (e.g. when the host changed) */
static inline void easempe_surface_flush(easempe_surface *s)
{
    __atomic_store_n(&s->ring.tail, __atomic_load_n(&s->ring.head, __ATOMIC_ACQUIRE), __ATOMIC_RELEASE);
}

/* Anyone: a fresh file's contents (the client calls it on its new, zeroed mapping, before the
 * rename). name: the kind of client ([a-z0-9_], < 32 bytes) */
static inline void easempe_surface_init(easempe_surface *s, const char *name, uint32_t instance, uint32_t client_id,
                                        uint32_t pid, uint32_t features)
{
    __builtin_memset(s, 0, sizeof *s);
    easempe_surface_header *h = &s->header;
    h->version_major = EASEMPE_SURFACE_VERSION_MAJOR;
    h->version_minor = EASEMPE_SURFACE_VERSION_MINOR;
    h->size = (uint32_t)sizeof *s;
    h->features = features;
    h->client_pid = pid;
    h->client_id = client_id ? client_id : 1u;
    h->instance = instance;
    for (size_t i = 0; name && name[i] && i + 1 < sizeof h->client_name; i++)
        h->client_name[i] = name[i];
    s->grid.h.magic = EASEMPE_SURFACE_GRID_MAGIC;
    s->grid.h.size = (uint32_t)sizeof s->grid;
    s->arc.h.magic = EASEMPE_SURFACE_ARC_MAGIC;
    s->arc.h.size = (uint32_t)sizeof s->arc;
    for (int i = 0; i < EASEMPE_SURFACE_RINGS; i++)
        s->arc.dot[i] = -1.0f;
    s->labels.h.magic = EASEMPE_SURFACE_LABELS_MAGIC;
    s->labels.h.size = (uint32_t)sizeof s->labels;
    s->held.h.magic = EASEMPE_SURFACE_HELD_MAGIC;
    s->held.h.size = (uint32_t)sizeof s->held;
    s->ring.magic = EASEMPE_SURFACE_RING_MAGIC;
    s->ring.size = (uint32_t)(sizeof s->ring + sizeof s->events);
    s->ring.capacity = EASEMPE_SURFACE_EVENTS;
    s->ring.slot_size = (uint32_t)sizeof(easempe_surface_event);
    s->controls.h.magic = EASEMPE_SURFACE_CONTROLS_MAGIC;
    s->controls.h.size = (uint32_t)sizeof s->controls;
    __builtin_memset(s->controls.button_led, (int)EASEMPE_SURFACE_NO_LED, sizeof s->controls.button_led);
    s->buttons_held.h.magic = EASEMPE_SURFACE_BUTTONS_MAGIC;
    s->buttons_held.h.size = (uint32_t)sizeof s->buttons_held;
    s->display.h.magic = EASEMPE_SURFACE_DISPLAY_MAGIC;
    s->display.h.size = (uint32_t)(sizeof s->display + sizeof s->display_data);
    __atomic_store_n(&h->magic, EASEMPE_SURFACE_MAGIC, __ATOMIC_RELEASE);
}

/* Anyone: whether a mapping of `size` bytes holds a surface this header understands */
static inline int easempe_surface_valid(const easempe_surface *s, size_t size)
{
    return size >= sizeof *s && easempe_surface_load(&s->header.magic) == EASEMPE_SURFACE_MAGIC &&
           s->header.version_major == EASEMPE_SURFACE_VERSION_MAJOR && s->header.size >= sizeof *s &&
           s->ring.capacity == EASEMPE_SURFACE_EVENTS && s->ring.slot_size == sizeof(easempe_surface_event);
}

/* ---- Version 1.1: the controls, the held buttons, the display ---------------------------- */

/* Client: its buttons and knobs from c (everything after c->h; c->h is ignored). 1: changed */
static inline int easempe_surface_set_controls(easempe_surface *s, const easempe_surface_controls *c)
{
    const size_t start = offsetof(easempe_surface_controls, button_count);
    return easempe_surface_update(&s->controls.h, (char *)&s->controls + start, (const char *)c + start,
                                  offsetof(easempe_surface_controls, reserved) - start);
}

/* Host: a consistent copy of the controls in *out (out->h.seq its seq). 1: copied; 0: the client
 * was busy every time (try again at the next frame) */
static inline int easempe_surface_read_controls(const easempe_surface *s, easempe_surface_controls *out)
{
    const size_t start = offsetof(easempe_surface_controls, button_count);
    uint32_t seq;
    if (!easempe_surface_read(&s->controls.h, (const char *)&s->controls + start, (char *)out + start,
                              sizeof *out - start, &seq))
        return 0;
    out->h.magic = s->controls.h.magic;
    out->h.size = s->controls.h.size;
    out->h.seq = seq;
    out->h.reserved = 0;
    return 1;
}

/* Host: the held buttons (the bit mask), written by the host only (it owns the block) */
static inline uint32_t easempe_surface_buttons_held_mask(const easempe_surface *s)
{
    return __atomic_load_n(&s->buttons_held.buttons, __ATOMIC_ACQUIRE);
}

/* Host: the held buttons as a whole. 1: changed */
static inline int easempe_surface_set_buttons_held(easempe_surface *s, uint32_t mask)
{
    return easempe_surface_update(&s->buttons_held.h, &s->buttons_held.buttons, &mask, sizeof mask);
}

/* Client: a consistent copy of the held buttons. 1: read */
static inline int easempe_surface_read_buttons_held(const easempe_surface *s, uint32_t *mask)
{
    return easempe_surface_read(&s->buttons_held.h, &s->buttons_held.buttons, mask, sizeof *mask, NULL);
}

/* Host: button index down (1) or up (0): the held mask first, then EASEMPE_EV_BUTTON. touch:
 * the finger, EASEMPE_EV_NO_TOUCH. 1: pushed; 0: the ring was full (the mask is right anyway) */
static inline int easempe_surface_push_button(easempe_surface *s, unsigned index, int down, uint8_t touch,
                                              uint64_t time_ns)
{
    if (index >= EASEMPE_SURFACE_BUTTONS)
        return 0;
    uint32_t mask = easempe_surface_buttons_held_mask(s);
    mask = down ? (mask | (1u << index)) : (mask & ~(1u << index));
    easempe_surface_set_buttons_held(s, mask);
    easempe_surface_event ev;
    __builtin_memset(&ev, 0, sizeof ev);
    ev.time_ns = time_ns;
    ev.kind = EASEMPE_EV_BUTTON;
    ev.touch = touch;
    ev.x = (uint8_t)index;
    ev.value = down ? 1 : 0;
    return easempe_surface_push(s, &ev);
}

/* Host: knob index turned by steps (+ clockwise; fine: EASEMPE_EV_F_FINE). 1: pushed; 0: full */
static inline int easempe_surface_push_knob(easempe_surface *s, unsigned index, int32_t steps, int fine,
                                            uint8_t touch, uint64_t time_ns)
{
    if (index >= EASEMPE_SURFACE_KNOBS)
        return 0;
    easempe_surface_event ev;
    __builtin_memset(&ev, 0, sizeof ev);
    ev.time_ns = time_ns;
    ev.kind = EASEMPE_EV_KNOB;
    ev.touch = touch;
    ev.x = (uint8_t)index;
    ev.value = steps;
    ev.flags = fine ? (uint16_t)EASEMPE_EV_F_FINE : 0;
    return easempe_surface_push(s, &ev);
}

/* Host: EASEMPE_EV_RESET with the held buttons cleared first (the grid's held block is its
 * writer's: the host, or the engine while it has the ring). 1: pushed; 0: full */
static inline int easempe_surface_push_reset(easempe_surface *s, uint64_t time_ns)
{
    easempe_surface_set_buttons_held(s, 0);
    easempe_surface_event ev;
    __builtin_memset(&ev, 0, sizeof ev);
    ev.time_ns = time_ns;
    ev.kind = EASEMPE_EV_RESET;
    ev.touch = (uint8_t)EASEMPE_EV_NO_TOUCH;
    return easempe_surface_push(s, &ev);
}

/* Client: the display's descriptor (resources: NUL-terminated, cut to fit; NULL: none). 1: changed */
static inline int easempe_surface_set_display(easempe_surface *s, uint32_t format, uint32_t width, uint32_t height,
                                              const char *resources)
{
    easempe_surface_display d;
    __builtin_memset(&d, 0, sizeof d);
    d.format = format;
    d.width = width;
    d.height = height;
    for (size_t i = 0; resources && resources[i] && i + 1 < sizeof d.resources; i++)
        d.resources[i] = resources[i];
    return easempe_surface_update(&s->display.h, &s->display.format, &d.format,
                                  offsetof(easempe_surface_display, which) - offsetof(easempe_surface_display, format));
}

/* Host: a consistent copy of the descriptor (format, width, height, flags, resources) into
 * *out's same fields (out->h.seq its seq). 1: copied */
static inline int easempe_surface_read_display_info(const easempe_surface *s, easempe_surface_display *out)
{
    const size_t start = offsetof(easempe_surface_display, format);
    uint32_t seq;
    if (!easempe_surface_read(&s->display.h, &s->display.format, &out->format,
                              offsetof(easempe_surface_display, which) - start, &seq))
        return 0;
    out->h.seq = seq;
    return 1;
}

/* Client: publish a frame of length bytes (the only writer of the display). 1: published; 0:
 * longer than EASEMPE_SURFACE_DISPLAY_MAX */
static inline int easempe_surface_display_publish(easempe_surface *s, const void *data, uint32_t length)
{
    if (length > EASEMPE_SURFACE_DISPLAY_MAX)
        return 0;
    easempe_surface_display *d = &s->display;
    uint32_t i = __atomic_load_n(&d->which, __ATOMIC_RELAXED) ^ 1u; /* the buffer the host isn't told to read */
    uint32_t frame = __atomic_load_n(&d->frame, __ATOMIC_RELAXED) + 1u;
    if (frame == 0)
        frame = 1; /* 0 means "none yet" */
    easempe_surface_display_buffer *b = &d->buf[i];
    uint32_t g = __atomic_load_n(&b->generation, __ATOMIC_RELAXED);
    __atomic_store_n(&b->generation, g | 1u, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    __builtin_memcpy(s->display_data[i], data, length);
    __atomic_store_n(&b->length, length, __ATOMIC_RELAXED);
    __atomic_store_n(&b->frame, frame, __ATOMIC_RELAXED);
    __atomic_store_n(&b->generation, (g | 1u) + 1u, __ATOMIC_RELEASE);
    __atomic_store_n(&d->which, i, __ATOMIC_RELEASE);
    __atomic_store_n(&d->frame, frame, __ATOMIC_RELEASE);
    return 1;
}

/* Host: the latest frame's number (poll it: redraw when it moved; 0: none yet) */
static inline uint32_t easempe_surface_display_frame(const easempe_surface *s)
{
    return __atomic_load_n(&s->display.frame, __ATOMIC_ACQUIRE);
}

/* Host: a copy of the latest frame into out (cap bytes; EASEMPE_SURFACE_DISPLAY_MAX holds any).
 * 1: copied, *length and *frame set; 0: no frame yet, or the client overtook the copy every
 * time (try again at the next poll); -1: the frame is longer than cap */
static inline int easempe_surface_display_read(const easempe_surface *s, void *out, size_t cap, uint32_t *length,
                                               uint32_t *frame)
{
    const easempe_surface_display *d = &s->display;
    for (int tries = 0; tries < 64; tries++) {
        uint32_t i = __atomic_load_n(&d->which, __ATOMIC_ACQUIRE) & 1u;
        const easempe_surface_display_buffer *b = &d->buf[i];
        uint32_t g1 = __atomic_load_n(&b->generation, __ATOMIC_ACQUIRE);
        if (g1 & 1u)
            continue;
        if (g1 == 0)
            return 0; /* nothing published yet */
        uint32_t n = __atomic_load_n(&b->length, __ATOMIC_RELAXED);
        uint32_t f = __atomic_load_n(&b->frame, __ATOMIC_RELAXED);
        int fits = n <= EASEMPE_SURFACE_DISPLAY_MAX && n <= cap;
        if (fits)
            __builtin_memcpy(out, s->display_data[i], n);
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        if (__atomic_load_n(&b->generation, __ATOMIC_RELAXED) != g1)
            continue; /* overtaken: the client began the next frame in this buffer */
        if ((__atomic_load_n(&d->which, __ATOMIC_RELAXED) & 1u) != i)
            continue; /* which moved: a frame newer than this one is out (or this one isn't yet) */
        if (!fits)
            return -1;
        *length = n;
        *frame = f;
        return 1;
    }
    return 0;
}

#ifndef EASEMPE_SURFACE_NO_POSIX
/* ---- Files (POSIX) ------------------------------------------------------------------------ */
#ifdef __cplusplus
} /* the system headers outside extern "C" */
#endif
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <linux/futex.h>
#include <sys/syscall.h>
#endif
#ifdef __cplusplus
extern "C" {
#endif

static inline uint64_t easempe_surface_now_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000u + (uint64_t)t.tv_nsec;
}

static inline uint64_t easempe_surface_now_ms(void)
{
    return easempe_surface_now_ns() / 1000000u;
}

/* Renew a heartbeat word (the client's or the host's) */
static inline void easempe_surface_heartbeat(uint32_t *word)
{
    easempe_surface_store(word, easempe_surface_beat(easempe_surface_now_ms()));
}

/* The directory of the files ($EASEMPE_SURFACE_DIR, $XDG_RUNTIME_DIR/ease-mpe,
 * /tmp/ease-mpe-<uid>); created (0700) when create is set. 0 if it doesn't fit or can't be made */
static inline int easempe_surface_dir(char *out, size_t size, int create)
{
    const char *dir = getenv("EASEMPE_SURFACE_DIR");
    const char *run = getenv("XDG_RUNTIME_DIR");
    int n;
    if (dir && *dir)
        n = snprintf(out, size, "%s", dir);
    else if (run && *run)
        n = snprintf(out, size, "%s/ease-mpe", run);
    else
        n = snprintf(out, size, "/tmp/ease-mpe-%u", (unsigned)getuid());
    if (n <= 0 || (size_t)n >= size)
        return 0;
    if (create && mkdir(out, 0700) != 0 && errno != EEXIST)
        return 0;
    return 1;
}

/* <dir>/surface-<name>-<instance>.shm */
static inline int easempe_surface_path(char *out, size_t size, const char *name, unsigned instance, int create)
{
    char dir[512];
    if (!easempe_surface_dir(dir, sizeof dir, create))
        return 0;
    int n = snprintf(out, size, "%s/surface-%s-%u.shm", dir, name, instance);
    return n > 0 && (size_t)n < size;
}

/* Client: make the file at path (replacing an older one) and map it: written to path.tmp,
 * initialised, then renamed. NULL on failure (errno). Unmap with easempe_surface_unmap, remove
 * the file with unlink(path) when the client ends. */
static inline easempe_surface *easempe_surface_create(const char *path, const char *name, unsigned instance,
                                                      uint32_t features)
{
    char tmp[600];
    int n = snprintf(tmp, sizeof tmp, "%s.tmp", path);
    if (n <= 0 || (size_t)n >= sizeof tmp) {
        errno = ENAMETOOLONG;
        return NULL;
    }
    int fd = open(tmp, O_RDWR | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (fd < 0)
        return NULL;
    if (ftruncate(fd, (off_t)sizeof(easempe_surface)) != 0) {
        int e = errno;
        close(fd);
        unlink(tmp);
        errno = e;
        return NULL;
    }
    void *m = mmap(NULL, sizeof(easempe_surface), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (m == MAP_FAILED) {
        int e = errno;
        unlink(tmp);
        errno = e;
        return NULL;
    }
    easempe_surface *s = (easempe_surface *)m;
    uint32_t id = (uint32_t)(easempe_surface_now_ns() ^ ((uint64_t)getpid() << 20));
    easempe_surface_init(s, name, instance, id, (uint32_t)getpid(), features);
    easempe_surface_heartbeat(&s->header.client_heartbeat_ms);
    if (rename(tmp, path) != 0) {
        int e = errno;
        munmap(m, sizeof(easempe_surface));
        unlink(tmp);
        errno = e;
        return NULL;
    }
    return s;
}

/* Host: map a client's file and claim it (flock; one host per file). NULL on failure (errno:
 * EWOULDBLOCK another host has it, EPROTO not a surface of this major version). *fd keeps the
 * claim: easempe_surface_detach releases both. */
static inline easempe_surface *easempe_surface_attach(const char *path, int *fd)
{
    int f = open(path, O_RDWR | O_CLOEXEC);
    if (f < 0)
        return NULL;
    struct stat st;
    if (flock(f, LOCK_EX | LOCK_NB) != 0 || fstat(f, &st) != 0) {
        int e = errno;
        close(f);
        errno = e;
        return NULL;
    }
    if (st.st_size < (off_t)sizeof(easempe_surface)) {
        close(f);
        errno = EPROTO;
        return NULL;
    }
    void *m = mmap(NULL, sizeof(easempe_surface), PROT_READ | PROT_WRITE, MAP_SHARED, f, 0);
    if (m == MAP_FAILED) {
        int e = errno;
        close(f);
        errno = e;
        return NULL;
    }
    easempe_surface *s = (easempe_surface *)m;
    if (!easempe_surface_valid(s, (size_t)st.st_size)) {
        munmap(m, sizeof(easempe_surface));
        close(f);
        errno = EPROTO;
        return NULL;
    }
    *fd = f;
    return s;
}

static inline void easempe_surface_unmap(easempe_surface *s)
{
    if (s)
        munmap(s, sizeof(easempe_surface));
}

/* Host: let go (the host's words cleared, the claim released) */
static inline void easempe_surface_detach(easempe_surface *s, int fd)
{
    if (s) {
        easempe_surface_store(&s->header.host_flags, 0);
        easempe_surface_store(&s->header.host_heartbeat_ms, 0);
        easempe_surface_store(&s->header.host_pid, 0);
        easempe_surface_unmap(s);
    }
    if (fd >= 0)
        close(fd);
}

#ifdef __linux__
/* ---- Waking (Linux futex on the ring's head word) ------------------------------------------
 * Shared futexes (no FUTEX_PRIVATE_FLAG): the word is in memory mapped by two processes. */

static inline long easempe_surface_futex(uint32_t *word, int op, uint32_t value, const struct timespec *timeout)
{
#if defined(SYS_futex_time64)
    if (sizeof(time_t) > sizeof(long)) /* 32-bit with a 64-bit time_t (musl, _TIME_BITS=64) */
        return syscall(SYS_futex_time64, word, op, value, timeout, NULL, 0);
#endif
#if defined(SYS_futex)
    return syscall(SYS_futex, word, op, value, timeout, NULL, 0);
#else
    return syscall(SYS_futex_time64, word, op, value, timeout, NULL, 0);
#endif
}

/* Client: sleep until the ring has events, at most timeout_ms (< 0: no limit; a heartbeat's
 * length, 250 ms, keeps the client's own work going). 1: events are there; 0: none (the timeout,
 * a signal); -1: an error (errno). It sets waiting, checks the ring again (a push between the
 * check and the sleep changes head: the kernel then doesn't sleep), sleeps on head, clears
 * waiting. */
static inline int easempe_surface_wait(easempe_surface *s, int timeout_ms)
{
    uint32_t tail = __atomic_load_n(&s->ring.tail, __ATOMIC_RELAXED);
    __atomic_store_n(&s->ring.waiting, 1u, __ATOMIC_SEQ_CST);
    uint32_t head = __atomic_load_n(&s->ring.head, __ATOMIC_SEQ_CST);
    int result = 1, err = 0;
    if (head == tail) {
        struct timespec ts;
        ts.tv_sec = timeout_ms / 1000;
        ts.tv_nsec = (long)(timeout_ms % 1000) * 1000000L;
        if (easempe_surface_futex(&s->ring.head, FUTEX_WAIT, head, timeout_ms < 0 ? NULL : &ts) != 0 &&
            errno != EAGAIN && errno != EINTR && errno != ETIMEDOUT)
            err = errno;
        result = __atomic_load_n(&s->ring.head, __ATOMIC_ACQUIRE) != tail;
    }
    __atomic_store_n(&s->ring.waiting, 0u, __ATOMIC_RELEASE);
    if (err && !result) {
        errno = err;
        return -1;
    }
    return result;
}

/* Host: after its pushes (one wake for a touch frame's events): wake the client if it waits.
 * 0: nobody waits (a fence and a load, no syscall); 1: woken (or nobody was asleep yet); -1: an
 * error (errno). */
static inline int easempe_surface_wake(easempe_surface *s)
{
    __atomic_thread_fence(__ATOMIC_SEQ_CST); /* head's store before waiting's load (the client's mirror) */
    if (!__atomic_load_n(&s->ring.waiting, __ATOMIC_RELAXED))
        return 0;
    return easempe_surface_futex(&s->ring.head, FUTEX_WAKE, 1, NULL) >= 0 ? 1 : -1;
}
#endif /* __linux__ */
#endif /* EASEMPE_SURFACE_NO_POSIX */

#ifdef __cplusplus
} /* extern "C" */
#endif
#endif /* EASEMPE_SURFACE_H */
