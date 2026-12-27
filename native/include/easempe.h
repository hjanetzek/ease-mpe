/* libeasempe: the native realtime path of ease-mpe.
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * The library reads a touchscreen through evdev on its own high-priority thread, runs the
 * playing model of ease-mpe (the Python Instrument: hit test, glide with snap and the in-tune
 * band, Y -> CC74, MPE voice allocation or channel mode) on a flat cell table that Python
 * computes, and sends the MIDI to a JACK MIDI port (frame-stamped) and/or a byte sink.
 * doc/NATIVE.md describes the design; this header is the contract.
 *
 * Conventions (as in the Python API):
 * - MIDI channels are 0-based (0..15); EASEMPE_NONE (-1) is "no channel".
 * - Grid coordinates are normalised to the grid: x 0..1 from the left, y 0..1 from the top.
 * - Cells and rows: column 0 at the left, row 0 at the bottom.
 * - Times are CLOCK_MONOTONIC in microseconds (as jack_get_time() on Linux).
 * - Functions returning int give 0 on success and a negative errno value on failure.
 *
 * Threads: every function may be called from any thread unless noted. The control functions
 * (set_table, enable, touch, ...) post a command to the engine thread and return at once; the
 * commands run in the order they were posted, interleaved with the device's touches.
 * easempe_sync() waits until everything posted before it has run. Before easempe_start() (or
 * after easempe_stop()) there is no engine thread: the commands wait until easempe_sync() runs
 * them on the caller's thread (deterministic tests, no threads at all).
 */
#ifndef EASEMPE_H
#define EASEMPE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#pragma GCC visibility push(default)
#endif

/* The ABI version: bumped on any incompatible change of the structs or functions below. */
#define EASEMPE_ABI_VERSION 2  /* 2: the pad surfaces (easempe_pad, the table's pads, touch distance) */

#define EASEMPE_NONE (-1)
#define EASEMPE_MAX_TOUCHES 32  /* touches held at once (more are ignored) */
#define EASEMPE_MAX_COLUMNS 64
#define EASEMPE_MAX_ROWS 32
#define EASEMPE_MAX_KEYS 1024   /* easempe_table.key_count */
#define EASEMPE_MAX_PADS 256    /* easempe_table.pad_count */

/* JACK naming (a stable contract, doc/NATIVE.md "JACK"): the client is "ease-mpe", or
 * "ease-mpe-<suffix>" with easempe_config.jack_suffix; taken names get "-2", "-3", ...
 * The port is always "mpe_out", pretty name "MPE keygrid". */
#define EASEMPE_JACK_CLIENT "ease-mpe"
#define EASEMPE_JACK_PORT "mpe_out"
#define EASEMPE_JACK_PRETTY_NAME "MPE keygrid"

typedef struct easempe easempe;

enum easempe_mode { EASEMPE_MODE_MPE = 0, EASEMPE_MODE_CHANNEL = 1 };
enum easempe_y_mode { EASEMPE_Y_DRAG = 0, EASEMPE_Y_ABSOLUTE = 1 };
enum easempe_touch_kind { EASEMPE_DOWN = 0, EASEMPE_MOVE = 1, EASEMPE_UP = 2, EASEMPE_CANCEL = 3 };
/* Where the Note On velocity comes from: the fixed velocity, or the touch's first frame's
 * ABS_MT_PRESSURE or ABS_MT_TOUCH_MAJOR mapped from [velocity_in_min, velocity_in_max] to 1..127
 * (the fixed velocity when the touch has no such value). */
enum easempe_velocity_source { EASEMPE_VELOCITY_FIXED = 0, EASEMPE_VELOCITY_PRESSURE = 1, EASEMPE_VELOCITY_SIZE = 2 };
/* What the table plays: the keygrid (cells, row notes) or pads (drums, the handpan). */
enum easempe_surface_kind { EASEMPE_SURFACE_KEYGRID = 0, EASEMPE_SURFACE_PADS = 1 };
/* EASEMPE_PAD_POLYGON: the corners in the pad's easempe_pad_extra (the table's pad_extras) */
enum easempe_pad_shape { EASEMPE_PAD_RECT = 0, EASEMPE_PAD_ELLIPSE = 1, EASEMPE_PAD_ROUNDED = 2, EASEMPE_PAD_POLYGON = 3 };
/* What a touch on a pad does (easempe_pad_extra.action; without pad_extras: a note) */
enum easempe_pad_action {
    EASEMPE_PAD_NOTE = 0,       /* its note */
    EASEMPE_PAD_XYZ = 1,        /* no note: X, Y and Z as the controllers cc[0..2] */
    EASEMPE_PAD_BUTTON = 2,     /* no note: cc[0] 127 at the touch-down, 0 when it lifts */
    EASEMPE_PAD_SLIDER = 3,     /* no note: cc[0] from the position along the axis, 0..127 */
    EASEMPE_PAD_MODIFIER = 4    /* silent; held, a touch on a pad with a preset selects it */
};
/* A pad's part in the hit test (easempe_pad.hit): a field, or the background (the handpan's
 * shoulder), which only gets what no field's active area holds */
enum easempe_pad_hit { EASEMPE_PAD_HIT_FIELD = 0, EASEMPE_PAD_HIT_BACKGROUND = 1 };
/* Pitch bend on a pad from the move since the touch-down (in pad radii, clamped to [-1, 1]) */
enum easempe_pad_bend {
    EASEMPE_PAD_BEND_OFF = 0, EASEMPE_PAD_BEND_RADIAL = 1, EASEMPE_PAD_BEND_VERTICAL = 2, EASEMPE_PAD_BEND_HORIZONTAL = 3
};
/* The Note On velocity on a pad: as easempe_settings.velocity_source, or from the distance */
enum easempe_pad_velocity { EASEMPE_PAD_VELOCITY_TOUCH = 0, EASEMPE_PAD_VELOCITY_DISTANCE = 1 };
/* A contact value an expression mapping reads (easempe_mapping.source): ABS_MT_PRESSURE,
 * ABS_MT_TOUCH_MAJOR, ABS_MT_TOUCH_MINOR, or the area major * minor (major * major without a
 * minor). The first three match enum easempe_velocity_source. */
enum easempe_source {
    EASEMPE_SOURCE_NONE = 0, EASEMPE_SOURCE_PRESSURE = 1, EASEMPE_SOURCE_MAJOR = 2, EASEMPE_SOURCE_MINOR = 3,
    EASEMPE_SOURCE_AREA = 4
};
/* Where Z goes (easempe_expression.z_target): channel pressure, CC74 (instead of Y / the pad
 * distance), or the controller z_cc (the extra expression value, as the pads' angle CC) */
enum easempe_z_target { EASEMPE_Z_PRESSURE = 0, EASEMPE_Z_TIMBRE = 1, EASEMPE_Z_CC = 2 };

/* ABI growth: the structs a caller passes in start with `size` (sizeof, as this header has it;
 * set by the *_init functions or the caller) and are refused with -EINVAL when it differs; the
 * structs the library fills have reserved space. */

/* ---- The table: everything the playing model needs, computed by Python ------------------ */

/* The settings of the expression and the MIDI channels (ease_mpe.settings.Settings, resolved). */
typedef struct easempe_settings {
    uint32_t size;              /* sizeof(easempe_settings) */
    int32_t mode;               /* EASEMPE_MODE_MPE or EASEMPE_MODE_CHANNEL */
    int32_t master;             /* MPE master channel, or EASEMPE_NONE (nothing sent on one) */
    int32_t members[16];        /* MPE member channels in allocation order (Settings.members()) */
    int32_t member_count;       /* 1..16 entries of members used */
    int32_t mcm_size;           /* the MCM's member count (Settings.mcm_size()), EASEMPE_NONE: no MCM */
    int32_t channel;            /* channel mode: the channel; EASEMPE_NONE: nothing playable */
    int32_t send_config;        /* easempe_send_config() sends the MCM / bend ranges */
    int32_t bend_range;         /* MPE members, semitones */
    int32_t master_bend_range;  /* MPE master */
    int32_t channel_bend_range; /* channel mode */
    int32_t velocity;           /* the fixed Note On velocity, 1..127 */
    int32_t snap;               /* the note starts in tune; X relative to the touch-down point */
    double in_tune;             /* the in-tune band, fraction of the cell width, 0..0.9 */
    int32_t y_mode;             /* EASEMPE_Y_DRAG or EASEMPE_Y_ABSOLUTE */
    int32_t velocity_source;    /* enum easempe_velocity_source (default fixed) */
    double y_drag_range;        /* drag: cell heights for 64 steps of CC74, > 0 */
    double velocity_in_min;     /* the raw value for velocity 1 */
    double velocity_in_max;     /* the raw value for velocity 127 (> velocity_in_min) */
    int32_t reserved[8];        /* 0 */
} easempe_settings;

typedef struct easempe_cell {
    double note;                /* the cell centre's float note (the Note On is its rounding) */
    int32_t playable;           /* visible and 0 <= round(note) <= 127 */
    int32_t reserved;
} easempe_cell;

/* A keygrid: columns x rows uniform cells over the grid rect, the hit test
 * col = floor(x * columns), row = floor((1 - y) * rows). The glide interpolates along the landing
 * cell's row between the notes at the virtual columns (the centre of column c at c):
 * row_notes[row * key_count + i] is the note at virtual column key_min + i. Beyond that window
 * the notes repeat with the period: note(k + period_keys) = note(k) + period (a chromatic row:
 * period_keys 1, period 1; an in-key row: the scale's degrees and period).
 * Python fills the window over [-columns - 2, 2 * columns + 2], so on-screen glides never need
 * the period rule. */
/* A pad (ease_mpe.pads.Pad) in surface units: x 0..aspect from the left, y 0..1 from the top
 * (aspect = the surface's width / height in pixels; a touch at grid (x, y) is at (x * aspect, y)).
 * Its frame: dx = px - cx, dy = py - cy; lx = cos(angle) dx + sin(angle) dy,
 * ly = -sin(angle) dx + cos(angle) dy. Inside (drawn): an ellipse (lx/rx)^2 + (ly/ry)^2 <= 1, a
 * rectangle |lx| <= rx and |ly| <= ry, a rounded rectangle without its corners beyond `corner`.
 * The hit distance h: an ellipse's sqrt((lx/rx)^2 + (ly/ry)^2), a (rounded) rectangle's
 * max(|lx|/rx, |ly|/ry). The hit test (pads.py "hit test"), s = max(1, hit_scale):
 * 1. of the fields that hold the point (drawn, or h <= s if s > 1) the smallest h, the first on a
 *    tie; 2. else the first background pad holding it (drawn); 3. else the field with the smallest
 *    h if hit_max > s and h <= hit_max; 4. else none. */
typedef struct easempe_pad {
    double cx, cy;              /* the centre */
    double rx, ry;              /* the half axes in the pad's frame, > 0 */
    double angle;               /* the frame's rotation, radians, clockwise on the screen */
    double corner;              /* EASEMPE_PAD_ROUNDED: the corner radius, <= min(rx, ry) */
    int32_t shape;              /* enum easempe_pad_shape */
    int32_t note;               /* 0..127, EASEMPE_NONE: silent (a touch there plays nothing) */
    int32_t hit;                /* enum easempe_pad_hit (0: a field) */
    int32_t detune;             /* the pitch above note in 1/EASEMPE_PAD_DETUNE_UNIT semitone, at most one
                                 * semitone either way: the note starts with that bend (the hands'
                                 * microtonal scales; took the reserved field of ABI 2's first build) */
} easempe_pad;
#define EASEMPE_PAD_DETUNE_UNIT 10000

/* A pad's polygon, action and slide (pads.py Pad.vertices, action, ccs, cc_channel, preset,
 * axis): easempe_table.pad_extras[i] for pad i (NULL: none, every pad a note with the
 * distance from its centre).
 * - EASEMPE_PAD_POLYGON: the corners (x, y pairs) in the pad's frame, convex, the frame's origin
 *   strictly inside; rx / ry are the half extents of their bounding box. The polygon distance of
 *   (lx, ly) with margin m: over the edges (x0, y0) -> (x1, y1) with n = (y1 - y0, x0 - x1) and
 *   c = n . (x0, y0) (both negated if c < 0: n outward), the largest (n . (lx, ly)) / (c + m |n|):
 *   the smallest factor the polygon, its edges moved out by m along their normals, is scaled by
 *   about the origin to hold the point. The hit distance h and the distance d are it with m 0
 *   (inside: h <= 1), the expression's distance e it with m = timbre_margin, clamped to 1.
 * - slide (axis[0] != 0 or axis[1] != 0): the expression's distance e is the position along the
 *   axis, (ax lx + ay ly - along_min) / (along_max - along_min) clamped to [0, 1], and the bend
 *   comes from the move across it, ((ax ly - ay lx) - (ax ly0 - ay lx0)) / across clamped to
 *   [-1, 1] times easempe_pad_settings.slide_bend_range (bend_mode doesn't apply).
 * - action (enum easempe_pad_action): anything but a note plays no note; its touch has note
 *   EASEMPE_NONE, pitch 0, velocity 0, bend 8192, timbre the controller's value (XYZ: Y;
 *   silent: -1), extra XYZ's X (else -1), channel the controllers' channel (silent:
 *   EASEMPE_NONE). XYZ: X = round(127 clamp((lx + rx) / (2 rx))), Y = round(127 clamp((ry - ly) /
 *   (2 ry))) and Z (the expression's z mapping, as a note's Z: at the strike, on moves if
 *   z_continuous; none without a z source) sent in that order, each when it differs from the
 *   touch's last; when it lifts Z 0 if it sent a Z other than 0. BUTTON: 127, 0 when it lifts.
 *   SLIDER: round(127 e) when it changes. Nothing goes out while nothing is playable.
 * - preset 1..9: a touch landing here while a MODIFIER pad is held is silent (note EASEMPE_NONE,
 *   channel EASEMPE_NONE): the host reads it in the state and selects the preset. */
#define EASEMPE_PAD_MAX_VERTICES 8
typedef struct easempe_pad_extra {
    int32_t action;             /* enum easempe_pad_action */
    int32_t channel;            /* the controllers' channel 0..15, EASEMPE_NONE: none sent */
    int32_t cc[3];              /* XYZ: x, y, z; BUTTON / SLIDER: cc[0]; 0..127, EASEMPE_NONE: not sent */
    int32_t preset;             /* 1..9: selected with a MODIFIER held; 0: none */
    int32_t vertex_count;       /* EASEMPE_PAD_POLYGON: 3..EASEMPE_PAD_MAX_VERTICES */
    int32_t reserved0;
    double axis[2];             /* the slide: the unit direction from the near end to the far end; 0, 0: none */
    double along_min, along_max;  /* the ends' projections on it (along_max > along_min) */
    double across;              /* the half width across it (> 0): the bend's unit */
    double vertices[2 * EASEMPE_PAD_MAX_VERTICES];  /* the polygon's corners, x, y pairs */
    int32_t reserved[8];
} easempe_pad_extra;

/* The pads' hit test and expression (ease_mpe.settings: the pad_* settings; pads.py "Expression"):
 * the distance d from the centre ((lx/rx)^2 + (ly/ry)^2 under the root, 1 on the drawn edge,
 * unclamped); the expression's distance e with m = timbre_margin: an ellipse
 * min(sqrt((lx/(rx+m))^2 + (ly/(ry+m))^2), 1), a (rounded) rectangle
 * min(max(|lx|/(rx+m), |ly|/(ry+m)), 1): 1 (the edge's expression) m outside the drawn shape;
 * c = e^curve. hit_scale, hit_max and timbre_margin took reserved space of ABI 2's first build:
 * 0 there means no enlargement, no nearest-field reach, the edge's expression at the drawn edge. */
typedef struct easempe_pad_settings {
    double aspect;              /* the surface's width / height, > 0 */
    double curve;               /* > 0 */
    double bend_range;          /* semitones per pad radius of a move */
    int32_t velocity_mode;      /* enum easempe_pad_velocity */
    int32_t velocity_centre, velocity_edge;  /* 1..127 */
    int32_t timbre_centre, timbre_edge;      /* CC74 at e 0 and e 1, 0..127 */
    int32_t angle_cc;           /* the angle's controller (0..127), EASEMPE_NONE: off */
    int32_t bend_mode;          /* enum easempe_pad_bend */
    int32_t reserved0;
    double hit_scale;           /* the fields' active areas: h <= hit_scale (>= 0; below 1: 1) */
    double hit_max;             /* outside them and the background: the nearest field with
                                 * h <= hit_max (>= 0; off unless above max(1, hit_scale)) */
    double timbre_margin;       /* the expression's margin around the drawn shapes, surface
                                 * units (>= 0) */
    double slide_bend_range;    /* the slide pads' bend across them: semitones per half width
                                 * (0: off; took reserved space) */
} easempe_pad_settings;

/* An expression mapping (ease_mpe/expression.py; doc/NATIVE.md "Expression mapping"): the source's
 * raw value r (unknown: no value) -> level = clamp((r - in_min) / (in_max - in_min), 0, 1) ->
 * (Z: the low-pass, level += (1 - exp(-dt_ms / smooth_ms)) * (new - level) over the events'
 * times, smooth_ms 0 off) -> out_min + round(level^curve * (out_max - out_min)), ties to even. */
typedef struct easempe_mapping {
    int32_t source;             /* enum easempe_source; EASEMPE_SOURCE_NONE: off */
    int32_t out_min, out_max;   /* the velocity 1..127, Z 0..127 (out_max < out_min inverts) */
    int32_t reserved0;
    double in_min, in_max;      /* the raw values for out_min and out_max, in_max > in_min */
    double curve;               /* > 0 */
    double smooth_ms;           /* Z: the low-pass's time constant (>= 0); the velocity: 0 */
    double reserved[2];
} easempe_mapping;

/* The expression of the contact values (easempe_table.expression; NULL: only
 * easempe_settings.velocity_source, as ABI 2's first builds). */
typedef struct easempe_expression {
    uint32_t size;              /* sizeof(easempe_expression) */
    int32_t z_target;           /* enum easempe_z_target */
    int32_t z_cc;               /* EASEMPE_Z_CC: the controller, 0..127 (not with the pads' angle_cc) */
    int32_t z_continuous;       /* 1: Z follows every event of the touch; 0: the strike's value only */
    easempe_mapping velocity;   /* the Note On velocity (replaces settings.velocity_source); source
                                 * NONE or no value: settings.velocity */
    easempe_mapping z;          /* Z at the strike (before the Note On) and while held; source NONE: off */
    int32_t reserved[8];
} easempe_expression;

/* Glide steps (ease_mpe/glide.py; easempe_table.glide, NULL: continuous): a slide's pitch p (the
 * keygrid's glide after the in-tune band; a pad's pitch while its bend is on: bend_mode, or a
 * slide pad's slide_bend_range) goes to a grid of steps. The origin o is `reference`, or the
 * touch-down pitch if `relative`. rel = p - o, k = floor(rel / period), r = rel - k period (r >=
 * period: r -= period, k++; r < 0: r = 0); i the last step with steps[i] <= r (i >= 0), lo =
 * steps[i], hi = steps[i + 1] (i the last: period), t = (r - lo) / (hi - lo); the pitch
 * o + k period + lo + f(t) (hi - lo), the nearest step k n + i + (t >= 0.5). f with the magnet m:
 * m >= 1: t < 0.5 ? 0 : 1; m <= 0: t; else x = min(t, 1 - t) (t <= 0.5: t), z = 0.2 (1 - m), if
 * x > z: x = z + (0.5 - z) pow((x - z) / (0.5 - z), 1 / (1 - m)); f = t <= 0.5 ? x : 1 - x.
 * The slew: at the touch-down out = the pitch, its nearest step, rate 0. At a move (dt the ms
 * since the touch's previous event): a new nearest step sets rate = |target - out| / slew_ms
 * (slew_ms 0: rate 0); with rate > 0 out moves towards the target by rate dt (reaching it: out =
 * target, rate 0), else out = target. The bend is out - note. The touch-down pitch is not moved. */
#define EASEMPE_GLIDE_MAX_STEPS 128
typedef struct easempe_glide {
    uint32_t size;              /* sizeof(easempe_glide) */
    int32_t step_count;         /* n: 1..EASEMPE_GLIDE_MAX_STEPS */
    int32_t relative;           /* 1: the origin is the touch-down pitch; 0: reference */
    int32_t reserved0;
    double reference;           /* the origin's pitch (MIDI note, float) unless relative */
    double period;              /* semitones, > 0 */
    double magnet;              /* 0..1 */
    double slew_ms;             /* 0..1000 */
    double steps[EASEMPE_GLIDE_MAX_STEPS];  /* steps[0] = 0, ascending, < period */
    int32_t reserved[8];
} easempe_glide;

typedef struct easempe_table {
    uint32_t size;              /* sizeof(easempe_table) */
    int32_t columns;            /* 1..EASEMPE_MAX_COLUMNS */
    int32_t rows;               /* 1..EASEMPE_MAX_ROWS */
    int32_t key_min;
    int32_t key_count;          /* >= period_keys, <= EASEMPE_MAX_KEYS */
    int32_t period_keys;        /* >= 1 */
    double period;
    const easempe_cell *cells;  /* columns * rows, row-major, row 0 at the bottom */
    const double *row_notes;    /* rows * key_count */
    easempe_settings settings;
    int32_t surface;            /* enum easempe_surface_kind; the keygrid's fields are checked either way */
    int32_t pad_count;          /* EASEMPE_SURFACE_PADS: 1..EASEMPE_MAX_PADS */
    const easempe_pad *pads;    /* hit-tested in this order: the first pad containing the point */
    easempe_pad_settings pad;
    const easempe_expression *expression;  /* NULL: none (took reserved space of ABI 2's first build) */
    const easempe_pad_extra *pad_extras;   /* EASEMPE_SURFACE_PADS: NULL, or pad_count entries (took
                                            * reserved space: the sizes stay per data model) */
    const easempe_glide *glide;            /* NULL: no glide steps (took reserved space) */
    int32_t reserved[6 - 2 * sizeof(void *) / sizeof(int32_t)];
} easempe_table;

/* ---- Coordinates --------------------------------------------------------------------------- */

/* Device -> screen -> grid. The raw position is normalised over the device's axis range
 * (u = (x - x_min) / (x_max - x_min), v likewise, v from the top), then:
 *   1. the calibration matrix, if use_matrix (libinput's LIBINPUT_CALIBRATION_MATRIX on the
 *      normalised position: u' = m0 u + m1 v + m2, v' = m3 u + m4 v + m5);
 *   2. the rotation, clockwise, of the panel relative to the screen:
 *        0: (u, v)   90: (1 - v, u)   180: (1 - u, 1 - v)   270: (v, 1 - u)
 *      (90: the panel's top edge is the screen's right edge);
 *   3. flip_x / flip_y: 1 - x, 1 - y;
 *   4. screen pixels: times screen_width / screen_height;
 *   5. the grid: ((px - grid_x) / grid_width, (py - grid_y) / grid_height).
 * grid_width or grid_height <= 0: the grid is the whole screen. On Wayland the host passes the
 * grid's rect in screen coordinates (fullscreen: its rect in the window). */
typedef struct easempe_transform {
    uint32_t size;              /* sizeof(easempe_transform); easempe_transform_init sets it */
    int32_t rotation;           /* 0, 90, 180, 270 */
    int32_t flip_x;
    int32_t flip_y;
    int32_t use_matrix;
    double matrix[6];
    double screen_width, screen_height;
    double grid_x, grid_y, grid_width, grid_height;
    int32_t reserved[8];        /* 0 */
} easempe_transform;

/* What the touch device reports (EVIOCGABS); set by the reader when it opens the device, or by
 * the host for a replay (easempe_set_device_info). */
typedef struct easempe_device_info {
    int32_t x_min, x_max, y_min, y_max;
    int32_t x_resolution, y_resolution;    /* units per mm, 0 unknown */
    int32_t slots;                         /* ABS_MT_SLOT max + 1 */
    int32_t pressure_min, pressure_max;    /* both 0: no ABS_MT_PRESSURE */
    int32_t major_max, minor_max;          /* ABS_MT_TOUCH_MAJOR / MINOR maxima */
    int32_t has_pressure;                  /* ABS_MT_PRESSURE present (a velocity source) */
    int32_t has_major;                     /* ABS_MT_TOUCH_MAJOR present (a velocity source) */
    int32_t has_minor;
    int32_t has_width_major;               /* ABS_MT_WIDTH_MAJOR / MINOR, ABS_MT_ORIENTATION present */
    int32_t has_width_minor;
    int32_t has_orientation;
    int32_t orientation_min, orientation_max;
    int32_t reserved[3];
    char path[256];
    char name[128];
} easempe_device_info;

/* A candidate device (easempe_list_devices): every /dev/input/event* with multitouch positions. */
typedef struct easempe_device_entry {
    easempe_device_info info;  /* path, name, ranges, slots, the axes present */
    int32_t direct;            /* INPUT_PROP_DIRECT: a touchscreen (not a touchpad) */
    int32_t pen;               /* reports a pen or stylus */
    int32_t protocol_b;        /* has ABS_MT_SLOT (the reader needs it) */
    int32_t usable;            /* direct, protocol B, not a pen: what "auto" picks from */
    int32_t reserved[8];
} easempe_device_entry;

/* One evdev event for a replay: struct input_event with fixed-size fields (the kernel's layout
 * differs between 32- and 64-bit time_t). The time is CLOCK_MONOTONIC. */
typedef struct easempe_input_event {
    int64_t sec;
    int64_t usec;
    uint16_t type;
    uint16_t code;
    int32_t value;
} easempe_input_event;

/* ---- The engine ---------------------------------------------------------------------------- */

/* A byte sink: one complete MIDI message per call (status first, no running status), on the
 * engine thread (or the easempe_sync caller's before easempe_start), with the event's time. */
typedef void (*easempe_sink_fn)(void *user, uint64_t time_us, const uint8_t *data, uint32_t len);

typedef struct easempe_config {
    uint32_t size;              /* sizeof(easempe_config); easempe_config_init sets it */
    int32_t jack;               /* open a JACK client and its port on easempe_start */
    const char *jack_suffix;    /* NULL or "": client "ease-mpe"; else "ease-mpe-<suffix>" */
    const char *device;         /* NULL: no device (touches via easempe_touch / feed_events);
                                   "auto": the first direct multitouch device that isn't a pen;
                                   else an evdev path such as "/dev/input/event5" */
    easempe_sink_fn sink;       /* NULL: none */
    void *sink_user;
    int32_t rt_priority;        /* SCHED_FIFO priority of the engine thread (default 60);
                                   0: don't ask for SCHED_FIFO */
    int32_t jack_retry_ms;      /* with jack: while the client is missing (no server, every name
                                   taken, the server shut down) try again every this many ms;
                                   0: the default, 5000; negative: never (took the reserved field) */
} easempe_config;

/* A touch as the UI draws it (ease_mpe.Instrument.touches_info()). */
typedef struct easempe_touch_state {
    int32_t id;                 /* the tracking id (device) or the caller's id (easempe_touch) */
    int32_t col, row;           /* the landing cell; pads: (the pad, 0) */
    int32_t pad;                /* pads: the landing pad's index, else -1 */
    int32_t channel;            /* 0-based, EASEMPE_NONE when nothing is playable */
    int32_t note;               /* the Note On's note */
    int32_t velocity;
    int32_t bend;               /* 14 bit, 8192 centre */
    int32_t timbre;             /* CC74 */
    int32_t pressure;           /* channel pressure sent (0: no Z yet) */
    int32_t stolen;             /* its voice was stolen: silent until it lifts */
    int32_t from_device;        /* 1: evdev, 0: easempe_touch */
    int32_t raw_pressure;       /* ABS_MT_PRESSURE at the last event, -1 unknown */
    int32_t raw_major;          /* ABS_MT_TOUCH_MAJOR, -1 unknown */
    int32_t raw_minor;          /* ABS_MT_TOUCH_MINOR, -1 unknown */
    int32_t z;                  /* Z's value (easempe_expression), -1 none */
    int32_t extra;              /* the extra controller's value (the pads' angle CC, Z's CC, an XYZ
                                 * pad's X), -1 none (took reserved space) */
    int32_t reserved[1];
    double pitch;               /* the float note sounding */
    double x, y;                /* the position, grid-normalised */
    double x0, y0;              /* the touch-down position */
    double distance, distance0; /* pads: the distance d from the pad centre (in its drawn radii,
                                 * unclamped) now and at the strike */
    double angle;               /* pads: the angle around the centre, radians, 0..2 pi */
    uint64_t down_time_us;
} easempe_touch_state;

typedef struct easempe_state {
    uint64_t seq;               /* bumped on every change of the touches */
    int32_t enabled;
    int32_t playable;           /* 0: channel mode without a channel (no MIDI) */
    int32_t device_open;
    int32_t device_input;       /* easempe_set_device_input */
    int32_t touch_count;
    easempe_touch_state touches[EASEMPE_MAX_TOUCHES];  /* in touch-down order */
} easempe_state;

typedef struct easempe_stats {
    int32_t running;            /* the engine thread runs */
    int32_t realtime;           /* it got SCHED_FIFO */
    int32_t jack_active;
    int32_t device_open;
    uint64_t events_read;       /* evdev events read or fed */
    uint64_t syn_dropped;       /* SYN_DROPPED seen (resynced) */
    uint64_t midi_sent;         /* messages produced */
    uint64_t jack_dropped;      /* lost: the JACK ring or the port buffer was full */
    uint64_t jack_late;         /* placed at offset 0 because they came too late */
    uint64_t jack_clock;        /* placed at the cycle's end: the timestamp was off the JACK clock */
    int32_t sched_policy;       /* the engine thread's: SCHED_OTHER 0, SCHED_FIFO 1 (SCHED_RR 2); -1 not running */
    int32_t sched_priority;     /* its priority (0 for SCHED_OTHER) */
    int32_t rt_error;           /* why SCHED_FIFO was refused (an errno, EPERM: no RLIMIT_RTPRIO);
                                   0: granted or not asked */
    int32_t jack_server_realtime;  /* jack_is_realtime(): the server runs realtime */
    int32_t jack_sched_policy;  /* JACK's process thread for our client: as sched_policy (-1 unknown);
                                   not SCHED_FIFO/RR: the callback misses cycles (xruns) */
    int32_t jack_sched_priority;
    int32_t jack_error;         /* with config.jack: why there is no client (0: none): -ENODEV no
                                   server, -EBUSY every name taken, -EIO refused, -ESHUTDOWN the
                                   server went away, -ENOTSUP no JACK built in; easempe_jack_error_text */
    uint32_t jack_status;       /* the last refusal's jack_status_t bits (0: none) */
    int64_t jack_clock_offset_us;  /* jack_get_time() - CLOCK_MONOTONIC, measured each JACK cycle: the
                                   evdev timestamps go to JACK's clock with it (jack2: its
                                   CLOCK_MONOTONIC_RAW, PipeWire's JACK: about 0); took reserved space */
    uint32_t jack_clock_window_ns; /* the measurement's read window (its uncertainty); 0: not measured
                                   (no client, or no cycle yet) */
    int32_t reserved[1];
    char jack_client[64];       /* the client's actual name */
} easempe_stats;

/* A touch for easempe_touch_ex: easempe_touch with the minor axis and the event's time. */
typedef struct easempe_touch_input {
    uint32_t size;              /* sizeof(easempe_touch_input) */
    int32_t kind;               /* enum easempe_touch_kind */
    int32_t id;
    int32_t pressure, major, minor;  /* raw contact values, -1 unknown */
    double x, y;                /* grid-normalised */
    uint64_t time_us;           /* CLOCK_MONOTONIC; 0: when posted */
    int32_t reserved[4];
} easempe_touch_input;

/* A touch sample for a debug view (easempe_read_samples): every touch event the engine sees,
 * from the device (also those ignored while disabled) or easempe_touch, with its raw values and
 * the playing model's touch after it. */
enum easempe_sample_flags {
    EASEMPE_SAMPLE_PRESSURE = 1 << 0,     /* pressure valid */
    EASEMPE_SAMPLE_MAJOR = 1 << 1,        /* touch_major valid */
    EASEMPE_SAMPLE_MINOR = 1 << 2,
    EASEMPE_SAMPLE_WIDTH_MAJOR = 1 << 3,
    EASEMPE_SAMPLE_WIDTH_MINOR = 1 << 4,
    EASEMPE_SAMPLE_ORIENTATION = 1 << 5,
    EASEMPE_SAMPLE_DEVICE = 1 << 6,       /* from the evdev device (slot, raw_x, raw_y valid) */
    EASEMPE_SAMPLE_PLAYING = 1 << 7,      /* the model holds the touch: the fields below are valid */
    EASEMPE_SAMPLE_POSITION = 1 << 8,     /* x, y valid (the transform had a device range) */
    EASEMPE_SAMPLE_GRID = 1 << 9,         /* the remote grid took it (easempe_set_remote_grid): the
                                           * engine, not the host, wrote its key events; a touch
                                           * the grid doesn't have (it landed outside the grid
                                           * rect) has it not: the host's other parts take it */
};
typedef struct easempe_sample {
    uint64_t time_us;
    int32_t kind;               /* EASEMPE_DOWN / MOVE / UP */
    int32_t id;
    int32_t slot;               /* the evdev slot, -1 */
    uint32_t flags;             /* enum easempe_sample_flags */
    int32_t raw_x, raw_y;       /* device units */
    int32_t pressure, touch_major, touch_minor, width_major, width_minor, orientation;
    double x, y;                /* grid-normalised */
    /* EASEMPE_SAMPLE_PLAYING: the model's touch after the event */
    int32_t pad, col, row, channel, note, velocity, bend, timbre;
    int32_t channel_pressure;   /* the touch's channel pressure (Z's when that is its target) */
    int32_t z;                  /* Z's value, -1 none */
    int32_t extra;              /* the extra controller's value (pad angle, Z's CC), -1 none */
    int32_t reserved0;
    double distance;            /* pads: d, in the drawn radii */
    double expression;          /* pads: e, the expression's distance (0..1) */
    double z_level;             /* Z's smoothed level 0..1, -1 none */
    int32_t reserved[4];
} easempe_sample;

typedef struct easempe_midi_message {
    uint64_t time_us;
    uint32_t len;               /* 1..3 */
    uint8_t data[4];
} easempe_midi_message;

uint32_t easempe_abi_version(void);
/* sizeof a struct of this header by its name without "easempe_" ("table", "settings", "state",
 * ...), 0 if unknown: for bindings (ctypes, cffi) to check their layouts. */
size_t easempe_sizeof(const char *name);
const char *easempe_version(void);

void easempe_config_init(easempe_config *config);
void easempe_transform_init(easempe_transform *transform);  /* identity, the grid = the screen */

/* Create an engine: disabled, an empty table (nothing playable until easempe_set_table). */
easempe *easempe_create(const easempe_config *config);
/* Stop and free; held notes are released first (as easempe_enable(0)). */
void easempe_destroy(easempe *engine);

/* Start the engine thread (SCHED_FIFO if allowed, else a normal thread; easempe_stats.realtime
 * says which), the device (opened on the thread, retried every second while it is missing) and
 * the JACK client if config.jack (no server or no free name: the engine runs without JACK,
 * stats.jack_active 0 and stats.jack_error why; a watcher thread tries again every
 * config.jack_retry_ms, also after the server shut down, and the new client replaces the old:
 * connect it again, the connections went with the old). Connects nothing. 0, or a negative
 * errno if the thread can't start. */
int easempe_start(easempe *engine);
/* Release the held notes (sent while the outputs still run), stop the thread, close the device
 * and JACK; the engine can be started again. */
void easempe_stop(easempe *engine);

/* The table and the settings, copied (the caller's memory may go after the call). Applied
 * atomically between two touch events: held notes are released first (as release_all), then
 * the voices and the expression memory start afresh (as Python's apply_settings). It sends no
 * configuration: call easempe_send_config after a change of the channels (as Python does). */
int easempe_set_table(easempe *engine, const easempe_table *table);
int easempe_set_transform(easempe *engine, const easempe_transform *transform);

/* Play only while the grid is visible and on top. Disabling releases every held note
 * (release_all); touches already down when enabled are ignored until they lift. */
int easempe_enable(easempe *engine, int enabled);

/* Whether the device's touches play (default 1). Off: the device's held touches are released
 * and its touches ignored, the device stays open; easempe_touch still plays (a host falls back to
 * its own touch input, e.g. when the window doesn't cover the screen). On again: fingers already
 * down are ignored until they lift. */
int easempe_set_device_input(easempe *engine, int on);

/* Python's Instrument.start(): forgets the last expression values sent; if send_config, the MCM
 * (RPN 6 on the master) and the bend ranges (RPN 0), see doc/NATIVE.md "What is sent". */
int easempe_send_config(easempe *engine);
/* A Note Off per held note, then the rest values on their channels (doc/NATIVE.md). */
int easempe_release_all(easempe *engine);
/* release_all, then CC123 (All Notes Off) on every channel notes play on. */
int easempe_reset(easempe *engine);

/* A touch in grid coordinates (the scripted touches, the parity tests, a host's own source), with
 * its raw pressure and contact size for the velocity (-1: unknown). Ignored while disabled. */
int easempe_touch(easempe *engine, int kind, int32_t id, double x, double y, int32_t pressure, int32_t size);

/* easempe_touch with the minor axis and the event's time (Z's smoothing runs on these times):
 * -EINVAL for a wrong size or kind. */
int easempe_touch_ex(easempe *engine, const easempe_touch_input *touch);

/* The replay path: device info, then evdev events as the device would deliver them. */
int easempe_set_device_info(easempe *engine, const easempe_device_info *info);
int easempe_feed_events(easempe *engine, const easempe_input_event *events, size_t count);

/* Wait until every command posted before this call has run (on the caller's thread when the
 * engine thread doesn't run). Not from the sink callback. */
int easempe_sync(easempe *engine);

/* The touches for drawing: lock-free (a sequence lock; the engine thread never waits).
 * easempe_state_seq is cheap: poll it at the frame rate, copy the state when it changed. */
uint64_t easempe_state_seq(easempe *engine);
int easempe_get_state(easempe *engine, easempe_state *state);

/* Touch samples for a debug view (off by default; costs nothing then). On: every touch event
 * is recorded into a lock-free ring of EASEMPE_SAMPLE_RING samples (the engine thread never
 * waits; when the reader falls behind, new samples are dropped and counted). Off: the ring is
 * left as it is (read it empty). One reader thread only; read at the UI's frame rate. */
#define EASEMPE_SAMPLE_RING 2048
int easempe_set_sampling(easempe *engine, int on);
size_t easempe_read_samples(easempe *engine, easempe_sample *out, size_t max);
uint64_t easempe_samples_dropped(easempe *engine);

/* The messages sent, for a MIDI monitor (a ring of 1024; one reader thread only). */
size_t easempe_read_monitor(easempe *engine, easempe_midi_message *out, size_t max);

int easempe_get_stats(easempe *engine, easempe_stats *stats);
/* 0 and the info while a device is open, -ENODEV otherwise. */
int easempe_get_device_info(easempe *engine, easempe_device_info *info);

/* The text of easempe_stats.jack_error with jack_status's bits decoded ("server not running
 * (status: failure, server failed)"; "" for 0) into buf (NUL-terminated if size > 0). Returns
 * the length it needs, as snprintf. */
size_t easempe_jack_error_text(int32_t error, uint32_t status, char *buf, size_t size);

/* Connect our JACK port to a destination port (the standalone use; zynthian's autoconnect does
 * its own). -ENOTCONN without a JACK client. */
int easempe_connect(easempe *engine, const char *destination_port);

/* ---- The remote grid (doc/CONTROL_SURFACE_PLAN.md, phase 3) -----------------------------------
 * The engine writes a remote grid's key events (easempe_surface.h) straight into its shared
 * memory, on the engine thread, at the time of the touch: the touches (the device's and
 * easempe_touch's) hit-test the keys, cols x rows uniform keys over the grid rect (the
 * transform's), key (floor(x * cols), floor(y * rows)) clamped to the edge keys, y from the top.
 * The rules are ease_mpe/grid_host.py's, event for event (the parity tests):
 * - a key goes down when the first finger lands on it, up when the last one leaves it; a touch
 *   gets the lowest finger number not in use (event.touch); a touch landing outside the grid
 *   rect (or while the client isn't alive) is ignored, and so are its moves;
 * - slide: a finger moving onto another key releases its key and presses the new one; without it
 *   a finger keeps its key until it lifts; a finger off the rect's edge keeps the edge key;
 * - the client's header.events_wanted, read at every event: WANT_KEY_POS / WANT_KEY_MOVE give
 *   fx, fy (the finger in the key, clamped) and z (EV_F_Z: z's level through its curve, 0..65535,
 *   once its source had a value; smoothed as easempe_mapping) on EV_KEY; WANT_KEY_MOVE an
 *   EV_KEY_MOVE per move of a finger that keeps its key;
 * - the held block before every key event; the event's time the touch's (us * 1000); one
 *   easempe_surface_wake per touch frame (a SYN_REPORT) or command batch that pushed.
 * While a grid is set, the touches go only to it: nothing plays (the held notes are released
 * when it is set), no MIDI is produced.
 *
 * One producer: the event ring has exactly one writer. While the engine has a grid, it is the
 * only one: the host stops writing before it sets the grid, and writes again only after
 * easempe_set_remote_grid(engine, NULL, 0, NULL) followed by easempe_sync (the acknowledgement:
 * after it the engine doesn't touch the memory). The host's own touch input (mouse, Qt touches,
 * scripts) goes to easempe_touch meanwhile. The memory must stay mapped until then. */
typedef struct easempe_remote_grid {
    uint32_t size;              /* sizeof(easempe_remote_grid); easempe_remote_grid_init sets it */
    int32_t cols, rows;         /* 1..32: the keys shown (the grid block's size, grid_host's shape) */
    int32_t slide;              /* 1: sliding (the default), 0: a finger keeps its key */
    easempe_mapping z;          /* z's source, range, curve and smoothing (out_min / out_max unused;
                                 * source NONE: no z) */
    int32_t reserved[8];
} easempe_remote_grid;

void easempe_remote_grid_init(easempe_remote_grid *grid);  /* 16 x 8, sliding, no z */
/* Write a grid's key events into the surface memory at `surface` (`length` bytes, a mapping of
 * easempe_surface; easempe_surface_valid, else -EPROTO; -EINVAL for a wrong grid). The same
 * memory again: the grid's geometry and options change, the fingers keep their keys. Other
 * memory (or NULL: none): the engine lets go of the old one first: the held keys up (the held
 * block cleared, an EV_RESET if it held any, a wake), its touches forgotten; touches down at the
 * change are ignored until they lift. */
int easempe_set_remote_grid(easempe *engine, void *surface, size_t length, const easempe_remote_grid *grid);
/* Every key, ring key and button up (the held blocks cleared, EV_RESET if any was held, also a
 * posted key, ring key or button), the touches forgotten: the host hid the grid or lost its client. */
int easempe_remote_grid_release(easempe *engine);
/* (2.2) The host's events for the surface's other parts (its buttons, knobs, arc rings: the host
 * reads those touches itself) written by the engine while it has the grid, so the ring keeps one
 * producer: `event` (easempe_surface.h) is queued with the touches and pushed in order, its
 * time_ns as given; the client is woken with the batch's wake. EASEMPE_EV_BUTTON (x < 8, value 1
 * or 0): the held buttons (easempe_surface_buttons_held) updated first, as
 * easempe_surface_push_button; EASEMPE_EV_ENC_KEY (x < 4, value 1 or 0): the held block's
 * ring_keys first; EASEMPE_EV_KNOB (x < 8), EASEMPE_EV_ENC (x < 4) as they are. (2.3)
 * EASEMPE_EV_KEY (x < 32, y < 32, value 1 or 0): a key held without a finger (a controller's
 * button mapped to it): it counts as one more finger on the key, so the key is down while a
 * finger or the post holds it, one event down for the first holder and one up for the last
 * (EASEMPE_EV_NO_TOUCH, no position or z: flags 0), the held block before it; a second post down
 * (up) of the same key changes nothing, a post down outside the grid's cols x rows is dropped.
 * Other kinds (KEY_MOVE, RESET) or indexes: -EINVAL. Without a grid when it runs, it is dropped
 * (the host posts only while the engine has its memory). easempe_remote_grid_release and the
 * grid's end also release the posted keys, ring keys and buttons. */
struct easempe_surface_event;
int easempe_remote_grid_post(easempe *engine, const struct easempe_surface_event *event);

/* Pure helpers (no engine). */
/* The grid position of a raw device position: 0, or -EINVAL for a degenerate range. */
int easempe_map_point(const easempe_transform *transform, const easempe_device_info *info,
                      double raw_x, double raw_y, double *x, double *y);
/* The multitouch devices (ABS_MT_POSITION_X/Y), by event number: fills up to max entries and
 * returns how many there are (may be more than max), or a negative errno. Opens each
 * /dev/input/event* read-only for its capabilities (unreadable ones are left out). */
int easempe_list_devices(easempe_device_entry *entries, size_t max);
/* The first usable one (what "auto" opens): 0 and its path, -ENODEV if there is none. */
int easempe_find_device(char *path, size_t size);

#if defined(__GNUC__)
#pragma GCC visibility pop
#endif

#ifdef __cplusplus
}
#endif

#endif
