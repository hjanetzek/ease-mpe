# The native realtime path: libeasempe

On zynthian (and standalone), touches normally travel compositor → Qt event loop → Python → MIDI,
with milliseconds of jitter and garbage-collector pauses. `libeasempe` moves the playing loop out
of Python:

```
touchscreen (evdev, read-only, no grab)                       Python (Instrument, the UI)
   │ input_event, kernel CLOCK_MONOTONIC stamps                  │ the cell table + settings (set_table)
   ▼                                                             │ enable / transform / release / reset
engine thread (SCHED_FIFO if allowed) ◀── command queue ◀───────┘ touches from scripts or QML (touch)
   │ protocol B slots → transform → hit test, glide, voices, MPE / channel mode
   ├─▶ byte sink (callback, with the event's time)
   ├─▶ monitor ring ─────────────────────────────────────────▶ the MIDI monitor (poll)
   ├─▶ seqlock state (touches, seq) ─────────────────────────▶ the UI at its frame rate (poll)
   ├─▶ sample ring (raw values per event, while sampling) ───▶ the touch debug view (poll)
   └─▶ SPSC ring ─▶ JACK process callback ─▶ "ease-mpe:mpe_out", frame-stamped
```

The playing model in C is a line-by-line port of `instrument.py`, `mpe_out.py` and `voices.py`.
No musical logic is duplicated: Python computes a flat table (each cell's float note and whether
it plays, each row's notes for the glide, the resolved channels) and pushes it. The parity tests
(`tests/test_native.py`) play the same touches through both and compare the MIDI bytes.

The header [`native/include/easempe.h`](../native/include/easempe.h) is the contract; this page
explains it.

## Building and installing

Dependencies: libc, pthreads, and libjack (pkg-config `jack`) for the JACK output. Without JACK
(`-Djack=disabled`) the library still builds, with the byte sink only.

| Distribution | JACK development package |
|---|---|
| Arch | `jack2` or `pipewire-jack` (both provide `jack.pc` and the headers) |
| Alpine / Nura | `jack-dev`, or `pipewire-jack` (with `pipewire-dev`) |
| Debian / Raspberry Pi OS (zynthian) | `libjack-jackd2-dev` |

```sh
meson setup native/build native        # from the repository root
ninja -C native/build                  # libeasempe.so.2.3.0, test_unit, test_surface, test_grid, test_headers, test_jack
meson test -C native/build             # the C tests (test_jack skips without a JACK server)
meson install -C native/build          # libdir/libeasempe.so.2 (soname), includedir/easempe.h,
                                       # includedir/easempe_surface.h, libdir/pkgconfig/easempe.pc
```

Options (`native/meson_options.txt`): `jack` (feature, default auto), `tests` (default true),
`install_data` (default false: also install `data/ease-mpe.desktop` to `share/applications` and
`data/ease-mpe.svg` to `share/icons/hicolor/scalable/apps`, for packages that build only with
meson). The library is warning-free with `-Wall -Wextra -Wpedantic` (meson `warning_level=3`,
the default). It is built with `-ffp-contract=off`: aarch64 compilers fuse `a * b + c` into one
instruction by default, which rounds differently from Python, and the parity tests compare
the bytes. The ABI version is `EASEMPE_ABI_VERSION` (2); the soname follows it
(`libeasempe.so.2`).

**ABI 2** (2026-12-20; ABI 1 was only on the user's own devices): the pad surfaces.
`easempe_table` gained `surface` (`EASEMPE_SURFACE_KEYGRID` / `_PADS`), `pad_count`, `pads`
(`easempe_pad`: centre, half axes, rotation, corner, shape, note) and `pad`
(`easempe_pad_settings`: aspect, curve, bend range, the velocity mode and its centre / edge
values, CC74 at the centre / edge, the angle CC, the bend mode), and reserved space;
`easempe_touch_state` gained `pad`, `distance`, `distance0`, `angle`; `easempe_state` gained
`device_input`. Added without a struct change (also in the last ABI 1 build):
`easempe_set_device_input`, and in `easempe_stats` (reserved space) `jack_server_realtime`,
`jack_sched_policy`, `jack_sched_priority`. `easempe_sizeof` knows "pad" and "pad_settings";
`native.py` checks every struct's size and the ABI version on loading.

Still ABI 2, in reserved space (2026-12-21; the sizes unchanged, `_Static_assert` in `model.c`):
the hit areas. `easempe_pad.hit` (`EASEMPE_PAD_HIT_FIELD` / `_BACKGROUND`) and
`easempe_pad_settings.hit_scale`, `hit_max`, `timbre_margin`. Zero in them (a table of ABI 2's
first build) means what that build did: a field, the drawn shapes (`hit_scale` below 1 is 1),
no reach (`hit_max` off), the edge's expression at the drawn edge (no margin; a rectangle's
expression distance is now its max norm, the same on the axes). Only where drawn pads overlapped does the
first build differ: it took the first pad in table order, now the nearest field wins and the
background comes last.

Still ABI 2, in reserved space and new functions (2026-12-21; the sizes unchanged, checked by
`_Static_assert` in `model.c` and by `native.py`): the expression mapping and the touch samples.
`easempe_table.expression` (a pointer to `easempe_expression`: the velocity's and Z's
`easempe_mapping`; NULL, as in a table of the earlier builds, keeps `settings.velocity_source`),
`easempe_touch_state.z`, `easempe_device_info.has_width_major` / `has_width_minor` /
`has_orientation` / `orientation_min` / `orientation_max`; the functions `easempe_touch_ex`
(`easempe_touch_input`: the minor axis and the event's time), `easempe_set_sampling`,
`easempe_read_samples` (`easempe_sample`), `easempe_samples_dropped`. `easempe_sizeof` knows
"mapping", "expression", "touch_input" and "sample".

Still ABI 2, in reserved space (2026-12-22; the sizes unchanged): the hands' microtonal fields.
`easempe_pad.detune` (the pad's former `reserved`): the field's pitch above `note` in
1/`EASEMPE_PAD_DETUNE_UNIT` (10000) semitone, at most one semitone either way (else the table is
refused). The note starts with that bend (`pitch = note + detune / 10000`, the bend value of
it), and a pad bend adds to it; 0 (a table of the earlier builds) is the plain note.

### Loading from Python

`ease_mpe/native.py` loads the library through ctypes, in this order:

1. `EASE_MPE_LIBRARY` (a path);
2. next to the package: `ease_mpe/libeasempe.so*` (a packager may copy it there; it is package
   data in `pyproject.toml` if present);
3. the development build of the source tree: `native/build/libeasempe.so`;
4. the system's: `ctypes.util.find_library("easempe")`, then `libeasempe.so.2`.

A library with another ABI version is skipped. `native.available()`, `native.load_error()`,
`native.library_path()` tell what happened. Without the library everything runs in Python as
before (the fallback); the native tests are skipped.

## The C API in short

```c
easempe_config c;
easempe_config_init(&c);
c.jack = 1;                       /* client "ease-mpe", port "mpe_out" */
c.device = "auto";                /* or "/dev/input/event5", or NULL (touches via easempe_touch) */
easempe *e = easempe_create(&c);
easempe_set_table(e, &table);     /* from Python: native.build_table(grid, settings) */
easempe_set_transform(e, &transform);
easempe_start(e);                 /* the engine thread, the device, JACK */
easempe_send_config(e);           /* Instrument.start(): MCM and bend ranges if send_config */
easempe_enable(e, 1);             /* the grid screen is shown and on top */
...                               /* the UI: easempe_state_seq / easempe_get_state per frame */
easempe_enable(e, 0);             /* hidden: every held note released */
easempe_destroy(e);               /* releases, stops, frees */
```

Everything takes and gives 0-based MIDI channels, `EASEMPE_NONE` (-1) for "no channel", grid
coordinates normalised to the grid (x from the left, y from the top) and CLOCK_MONOTONIC
microseconds. Functions return 0 or a negative errno. The structs carry no pointers the library
keeps: `set_table` copies.

**ABI growth.** Every struct a caller passes in starts with `size` (`easempe_config`,
`easempe_table`, `easempe_settings` inside it, `easempe_transform`); the `*_init` functions set
it, and a struct whose `size` differs from the library's is refused with `-EINVAL`. The
structs the library fills (`easempe_state` and its touches, `easempe_stats`,
`easempe_device_info`, `easempe_device_entry`) and the settings and transform carry reserved
space for later fields. `easempe_sizeof("table")` (and every other struct name without the
`easempe_` prefix) gives the library's sizes: `native.py` refuses a library whose layouts differ
from its ctypes structs. The ABI version is 2 (`EASEMPE_ABI_VERSION`, soname
`libeasempe.so.2`; "ABI 2" above lists the changes).

## Threads

- **The engine thread** owns the playing model, the evdev reader and the outputs' producer side.
  `easempe_start` asks for SCHED_FIFO (priority 60 by default, `rt_priority`; 0: don't ask); if
  that is refused it runs as a normal thread. `easempe_stats` says what it got: `realtime`,
  `sched_policy` (0 SCHED_OTHER, 1 SCHED_FIFO; -1 not running), `sched_priority`, and
  `rt_error`, the errno of the refusal (EPERM: the process may not use priority 60). It
  needs **`RLIMIT_RTPRIO` of at least 60** (or CAP_SYS_NICE; root has it, unless a systemd
  unit drops it): a limits entry such as `@audio - rtprio 95` in
  `/etc/security/limits.d/`, or `LimitRTPRIO=60` (or more) in the service's systemd unit.
  The app's status bar shows the result. It sleeps in `poll()` on the device and an eventfd.
- **Control calls** (`set_table`, `set_transform`, `enable`, `set_device_input`, `touch`, `send_config`,
  `release_all`, `reset`, `feed_events`) may come from any thread. They post a command to a
  queue (a mutex with priority inheritance, held only to copy the command) and wake the engine
  thread. Commands run in posting order, between two device frames, so a table swap is atomic
  for the playing model. `easempe_sync` waits until everything posted before it has run.
- **Without the engine thread** (before `easempe_start`, after `easempe_stop`) the commands wait
  until `easempe_sync` runs them on the caller's thread. The tests and the parity runs use this:
  no threads, fully deterministic.
- **The JACK process callback** is wait-free: no lock, no allocation, no syscall, no logging;
  it reads a lock-free single-producer single-consumer ring (`src/ring.h`) the engine thread
  fills and counts in relaxed atomics. Its thread is JACK's: realtime only if the process may use
  realtime priority (`RLIMIT_RTPRIO`, memlock). `easempe_stats` reports `jack_server_realtime`
  (`jack_is_realtime()`) and `jack_sched_policy` / `jack_sched_priority` (the process thread's
  `pthread_getschedparam` via `jack_client_thread_id`); the app's status bar warns when the
  callback isn't SCHED_FIFO/RR: it then misses cycles (jackd logs "client = ease-mpe was not
  finished", xruns).
- **The drawing state** is a sequence lock: the engine thread writes it without waiting, readers
  copy it and retry if it changed meanwhile. `easempe_state_seq` is one atomic load: the UI polls
  it at its frame rate and copies the state only when it moved.
- **The MIDI monitor** is another SPSC ring (1024 messages, one reader thread). When it is full,
  the monitor misses messages; the MIDI itself is not affected.
- **The touch samples** (the debug view, below) are a third SPSC ring, written only while
  sampling is on; a full ring drops the new samples (counted), never waits.
- The byte sink runs on the engine thread (or the `sync` caller's): keep it short. A Python sink
  through ctypes takes the GIL there, which is fine for tests and for a host's fallback, but not
  the realtime path; that is the JACK port.

## Timestamps and the JACK output

Each message carries the time of what caused it: the kernel's timestamp of the evdev frame
(`EVIOCSCLOCKID` sets CLOCK_MONOTONIC for our file handle only), or the time a command was
posted. JACK's clock, `jack_get_time()`, is not CLOCK_MONOTONIC everywhere: PipeWire's JACK
reads CLOCK_MONOTONIC, jack2 reads **CLOCK_MONOTONIC_RAW** (`linux/JackLinuxTime.c`), which runs
without NTP's frequency correction: the two drift apart by a few to tens of ppm and are
milliseconds to minutes apart (the Duet: 19 ms after 40 minutes; a desktop after six weeks: 228 s).
evdev can't stamp in CLOCK_MONOTONIC_RAW (`EVIOCSCLOCKID` takes REALTIME, MONOTONIC or BOOTTIME
only), so the process callback measures the offset instead of assuming it:

- every cycle it reads CLOCK_MONOTONIC, `jack_get_time()`, CLOCK_MONOTONIC back to back (the
  vDSO's clocks: no syscall, no lock, realtime-safe); a sample is the JACK time minus the two
  reads' midpoint, its window the reads' distance (40 ns on a desktop, 1-3 µs on the Duet);
- the narrowest sample of each 100 ms (`JACK_CLOCK_WINDOW_US`; a read pair split by an
  interrupt is wide and never wins) becomes the offset at the window's end, the first sample at
  once: at tens of ppm the offset in use is a few µs stale at most (a frame is 21 µs);
- `easempe_stats.jack_clock_offset_us` (`jack_get_time()` minus CLOCK_MONOTONIC) and
  `jack_clock_window_ns` (0: not measured yet) report it; the Python `NativeEngine.jack_info()`
  (and so `--dump` and `ease-mpe-ctl state`, under `"jack"`) has `clock_offset_us` (None
  before the first cycle), `late`, `off_clock` and `dropped`.

A message's time plus the offset is its JACK time, `jack_time_to_frames` its frame `F` (jack2
derives that from the same timer as `jack_get_cycle_times()`, so the cycle-times API gives
nothing more), and with `L = jack_last_frame_time()` (the start of this cycle) and `n` frames:

- a message of the previous period, `L - n <= F < L`, goes at offset `F - (L - n)`: exactly one
  period after it happened, so the latency is constant and the touch jitter inside a period is
  kept rather than quantised to cycles;
- a message older than that (late) goes at offset 0 (`stats.jack_late`);
- a message from this cycle's own period (`F >= L`) waits for the next cycle;
- a time two or more periods ahead can't be on the JACK clock: it goes at the cycle's last
  frame (`stats.jack_clock`);
- offsets never go backwards within a cycle (JACK MIDI needs them in order); when the port
  buffer is full, the rest waits for the next cycle.

Before the offset (b057810 and older), jack2 put every message off the clock (the Duet: all
89 of the test's messages at the cycle's end, bends up to 946 frames off one period; jack2's
dummy backend in a container on a desktop: 228 s off). Now both servers give the constant
latency.

The test (`native/tests/test_jack.c`) plays a glide in real time through a reader client: all
messages arrive in order, each bend one period after its evdev timestamp (its frame as the
reader's `jack_time_to_frames` maps the timestamp plus the test's own offset measurement at
once; within a period: a bend the engine thread passes on more than a period late goes at
offset 0, `late`), and the engine's offset matches the test's (±100 µs). It prints both
offsets, CLOCK_MONOTONIC_RAW's for comparison, and the reader's xruns. Measured: PipeWire's JACK
offset 0, 57-60 of 60 bends within ±1 frame; the Duet (jack2 1.9.22, ALSA, 256 frames, 48 kHz,
with zynthian and ease-mpe running) offset -19.6 ms = CLOCK_MONOTONIC_RAW's, 57-60 of 60 within
±1 frame, the rest late ones (the worst 119 frames, with an xrun); jack2's dummy backend in an
Alpine container offset -228 s, 58 of 60 within ±1 frame (the dummy's clock is the system's, it
behaves like a real card here).

### JACK names (a stable contract)

- The client name always starts with `ease-mpe`: by default exactly `ease-mpe`; with
  `easempe_config.jack_suffix` it is `ease-mpe-<suffix>`.
- If the name is taken, the library tries `<name>-2`, `<name>-3`, … up to `-9` itself (always
  with `JackUseExactName`, so JACK never renames it on its own). `easempe_stats.jack_client`
  gives the actual name. A taken name: `JackNameNotUnique` (PipeWire's JACK, jack1); jack2's
  library reports every refusal after reaching the server as `JackFailure | JackServerError`
  (it overwrites the `JackNameNotUnique` its server sent), so on such a refusal the library
  probes once without the exact name: if that opens (as `<name>-01`, closed again at once), the
  server works and the name was taken; if not, the server refused us (`-EIO`).
- The port is always `mpe_out`, a MIDI output; its `http://jackaudio.org/metadata/pretty-name`
  is "MPE keygrid" where the server supports metadata (failures are ignored).
- The library connects nothing by default (zynthian's autoconnect does). `easempe_connect(e,
  "port")` is there for the standalone app (`--jack-connect`).
- One JACK client per engine; the library lives in the host's process (loaded by the standalone
  app or by zynthian's screen through ctypes). It never starts a JACK server
  (`JackNoStartServer`); without one the engine runs on without JACK.

### Without a client: the error, the retries

- No client is never silent: `easempe_stats.jack_error` says why (0: a client): `-ENODEV` no
  server, `-EBUSY` every name taken (`ease-mpe…` to `-9`), `-EIO` the server refused it (or
  the port or the activation failed), `-ESHUTDOWN` the server went away, `-ENOTSUP` the library
  has no JACK built in. `easempe_stats.jack_status` holds the last refusal's `jack_status_t`
  bits; `easempe_jack_error_text(error, status, buf, size)` gives the text with the bits decoded
  ("server not running (status: failure, server failed)").
- **The watcher** (a thread `easempe-jack`, with `config.jack`): while there is no client, or
  the server shut it down, it tries again every `easempe_config.jack_retry_ms` (0: 5000;
  negative: never) and the new client replaces the old one between two of the engine's steps
  (a dead one is closed first: jack2 can't open a client while one is still open). That covers
  jackd starting after the app and a restarted jackd (zynthian's restarts). The new client's
  connections are new: the host connects again (the standalone app redoes `--jack-connect`;
  zynthian's autoconnect sees a new `ease-mpe…:mpe_out`). The watcher never touches the realtime
  path: the open runs on its own thread, the swap takes the engine's lock for a pointer store.
  jack2 logs each failed try to stderr ("jack server is not running or cannot be started").

## The table

`easempe_table` (built by `native.build_table(grid, settings)`):

- `columns` × `rows` uniform cells over the grid rect; per cell the float note of its centre
  and `playable` (visible and `0 <= round(note) <= 127`). The hit test is Python's:
  `col = floor(x * columns)`, `row = floor((1 - y) * rows)`, inside `0 <= x, y < 1`.
- For the glide, per row the notes at the virtual columns `key_min .. key_min + key_count - 1`
  (the centre of column c at c), filled by `Keygrid.note_at` over `[-columns - 2, 2 * columns +
  2]`, so on-screen glides never leave the window; beyond it the notes repeat with the scale's
  period (`period_keys` columns = `period` semitones: 1/1 chromatic, the scale's degrees and
  period in-key). The C glide is Python's `glide_curve` (the in-tune band, the steeper ramp) with
  the same floating point operations, Python's rounding (ties to even) and clamps.
- The settings, resolved by Python: the mode, the master (or none), the members in allocation
  order (`Settings.members()`), the MCM size (`Settings.mcm_size()`, or none), the channel of
  channel mode (or none: nothing playable), `send_config`, the three bend ranges, the velocity,
  snap, the in-tune band, the Y mode and drag range.

Not in C: `Instrument.velocity_curve` (a Python hook; the native engine doesn't call it), the
role colours and the lit cells (Python computes those from the touches it polls).

### Pads (drums, the handpan, the hands, the thunder layout)

With `surface` `EASEMPE_SURFACE_PADS` the touches play the `pads` instead of the cells (the
keygrid's fields are still filled and checked). Python lays the pads out (`ease_mpe/pads.py`:
the drum grid, the handpan's ding, ring and bottom fields, the shoulder as a background pad
covering the pan, the hands' fingertip fields with their detune; the hit scale and reach per
surface) in surface units, x `0..aspect`, y
`0..1`; C does the rest with the same formulas:

- the hit test: the touch at grid `(x, y)` is at `(x * aspect, y)`; per pad its frame
  (`lx = cos a dx + sin a dy`, `ly = -sin a dx + cos a dy`), the drawn shape test (ellipse,
  rectangle, rounded rectangle) and the hit distance `h` (an ellipse's `sqrt((lx/rx)^2 +
  (ly/ry)^2)`, a (rounded) rectangle's `max(|lx|/rx, |ly|/ry)`; 1 on the drawn edge). With
  `s = max(1, hit_scale)`, the active area of a field (`hit` `EASEMPE_PAD_HIT_FIELD`) is its drawn
  shape and, if `s > 1`, `h <= s`:
  1. of the fields whose active area holds the touch, the one with the smallest `h` (the first in
     table order on a tie): enlarged areas that overlap split the space between the fields by
     the weighted distance, Voronoi-like;
  2. else the first background pad (`EASEMPE_PAD_HIT_BACKGROUND`, the handpan's shoulder) whose
     drawn shape holds it;
  3. else, if `hit_max > s`, the field with the smallest `h` if `h <= hit_max` (just outside the
     pan's rim, beside the bottom notes, in the drum grid's outer gaps);
  4. else nothing.

  A silent pad (`note` `EASEMPE_NONE`) takes the touch and plays nothing. The note stays with
  the touch-down pad while the finger slides on (into a neighbour's area too);
- the strike: the distance `d = sqrt((lx/rx)^2 + (ly/ry)^2)` (normalised to the drawn shape,
  unclamped: the touch state's `distance`) and the expression's distance `e` to the shape
  enlarged by `m = timbre_margin` (surface units; Python: `pad_timbre_margin` times the shorter
  side), clamped to 1: an ellipse `min(sqrt((lx/(rx+m))^2 + (ly/(ry+m))^2), 1)`, a (rounded)
  rectangle `min(max(|lx|/(rx+m), |ly|/(ry+m)), 1)` (`pad_expression_distance`); `c = e^curve`;
  CC74 `round(timbre_centre + (timbre_edge - timbre_centre) c)` (within 0..127); the velocity
  from `c` (`velocity_centre .. velocity_edge`, within 1..127) or as on the keygrid (fixed,
  pressure, size); the angle `atan2(-ly/ry, lx/rx)` in `[0, 2 pi)` as `round(a / 2 pi * 127)` on
  `angle_cc`; the Note On's bend is the centre;
- moves: CC74 and the angle CC from the landing pad's frame (also outside it, `e` as at the
  strike); the bend (`bend_mode`) from the move since the touch-down in pad radii, clamped to
  ±1, times `bend_range` semitones: radial `e - e0`, vertical `(ly0 - ly) / ry`, horizontal
  `(lx - lx0) / rx`.

The angle CC goes out with the expression (after bend, CC74 and pressure, before the Note On;
repeats left out; no rest value). In channel mode it is channel-wide like the others.

### Polygon, controller and slide pads (`pad_extras`, the thunder layout)

`easempe_table.pad_extras` (NULL, or one `easempe_pad_extra` per pad) adds what doesn't fit
`easempe_pad`: the polygon's corners (`EASEMPE_PAD_POLYGON`, 3..`EASEMPE_PAD_MAX_VERTICES` (8)
x, y pairs in the pad's frame, convex, the frame's origin strictly inside: refused otherwise),
the action (`EASEMPE_PAD_NOTE`, `_XYZ`, `_BUTTON`, `_SLIDER`, `_MODIFIER`), the controllers'
channel and numbers (`cc[3]`), the preset (1..9) and the slide (`axis`, `along_min`,
`along_max`, `across`). The formulas (pads.py, the same operations; easempe.h has them):

- the polygon distance with margin m: over the edges, n = (y1 - y0, x0 - x1) and c = n · v0
  (both negated if c < 0), the largest `(n · p) / (c + m |n|)`; m 0 gives the hit distance h and
  the distance d (the drawn edge at 1; inside: h <= 1), m = `timbre_margin` the expression's
  distance e (clamped to 1): the margin added along the edges' normals;
- a slide pad (axis not 0, 0): e = `(ax lx + ay ly - along_min) / (along_max - along_min)`
  clamped to [0, 1]; the bend `slide_bend_range` (the pad settings' former `reserved1`) times
  the move across it since the strike, `((ax ly - ay lx) - (ax ly0 - ay lx0)) / across`, clamped
  to ±1 (`bend_mode` doesn't apply);
- an action other than a note: no note and no voice; the touch's note is `EASEMPE_NONE`, its
  timbre the controller's value (XYZ: Y; silent: -1), its extra (`easempe_touch_state.extra`, a
  former reserved field) XYZ's X. XYZ sends X = round(127 clamp((lx + rx) / 2 rx)), Y =
  round(127 clamp((ry - ly) / 2 ry)) and Z (the expression's z mapping, at the strike and, if
  z_continuous, on moves) on `cc[0..2]`, each when it differs from the touch's last, and Z 0 when
  it lifts (if it sent another); a button 127 and 0; a slider round(127 e). On `channel`
  (`EASEMPE_NONE`: nothing) and only while something is playable. A MODIFIER is silent.
- a pad with a preset struck while a MODIFIER pad is held: a silent touch (note and channel
  `EASEMPE_NONE`, timbre -1) that the host reads from the state to select the preset (C changes
  no settings; Python's `Instrument` applies it and sends the new table).

**The ABI stays 2.** The extras took the table's reserved space: `pad_extras` follows
`expression` and `reserved` shrank by one pointer (`int32_t reserved[6 - sizeof(void *) /
sizeof(int32_t)]`), so `sizeof(easempe_table)` is unchanged in every data model (64-bit 368,
armv7 360, i686 352; model.c asserts it, `pad_extras` aligned to the pointer size; the tests
check the four with clang's cross targets). `easempe_pad_extra` is 232 bytes everywhere (no
pointers; `easempe_sizeof("pad_extra")`). A caller of ABI 2's earlier builds leaves the reserved
space zero: no extras, as before. The pad settings' `slide_bend_range` and the touch state's
`extra` took reserved fields (sizes unchanged).

### Glide steps (`glide`, optional)

`easempe_table.glide` (NULL: continuous slides) points to an `easempe_glide` (ease_mpe/glide.py,
README "Glide steps"): `step_count` steps of a period (`steps[0]` 0, ascending, below `period`,
at most `EASEMPE_GLIDE_MAX_STEPS` 128; uniform grids are equal steps too), the origin
(`reference`, or with `relative` the touch-down pitch: `semitone`, `quarter`, `sixth`, `edo:N`),
`magnet` 0..1 and `slew_ms`. Python resolves the mode (the scale's tuned degrees, a tuning's
pitches, the EDO) into this list, so C knows no modes. On the keygrid the glide's pitch (after
the in-tune band) and on a pad its pitch while a bend is on (`bend_mode`, a slide pad's
`slide_bend_range`) go through `glide_quantize` (the step's interval, the magnet's curve: the
dead zone 0.2 (1 - magnet) of the interval, then `pow(u, 1 / (1 - magnet))`) and
`glide_follow` (the slew, advanced on the events' times as Z's low-pass); the formulas are in
easempe.h and glide.py, the same floating point operations in the same order: byte parity
(test_native.py's `GLIDE_VARIANTS` on every surface with explicit event times, and slew-free
variants in the fuzz). The touch-down pitch is not moved; the touch keeps the origin, the
nearest step, the played pitch, the slew's rate and its previous event's time (model.c
`model_touch.q_*`).

`glide` took the table's reserved space after `pad_extras` (`reserved[6 - 2 * sizeof(void *) /
sizeof(int32_t)]`): the table's sizes stay 368 / 360 / 352 (asserted; the clang cross-target
test checks the offset). `easempe_glide` is 1104 bytes everywhere (`easempe_sizeof("glide")`).
A caller of ABI 2's earlier builds leaves it NULL. Tunings need nothing in C: the tuned pitches
are the cells' and rows' float notes and the pads' `detune` (doc/ARCHITECTURE.md "Tunings").

### Expression mapping: velocity and Z (optional)

Off by default (the velocity fixed, no Z). `easempe_table.expression` points to an
`easempe_expression` (Python fills it from the settings, `ease_mpe/expression.py` has the same
formulas in the same order): two `easempe_mapping`s, `velocity` and `z`, each

1. a **source**: `EASEMPE_SOURCE_PRESSURE` (ABS_MT_PRESSURE), `_MAJOR` (ABS_MT_TOUCH_MAJOR),
   `_MINOR`, `_AREA` (major × minor; major × major without a minor) or `_NONE` (off); the raw
   value of the event (the slot's current values from the device; `easempe_touch_ex`'s
   `pressure` / `major` / `minor`); -1 is unknown: no value;
2. the **input range**: `level = clamp((raw - in_min) / (in_max - in_min), 0, 1)`;
3. Z only, the **smoothing**: `level += (1 - exp(-dt / smooth_ms)) * (new - level)` with `dt` the
   time since Z's last value (the events' timestamps: the kernel's, or `easempe_touch_input.time_us`);
   `smooth_ms` 0: the new level as it is; no time passed: unchanged;
4. the **curve** and the **output range**: `out_min + round(level^curve * (out_max - out_min))`
   (ties to even, as Python); `out_max < out_min` inverts.

The **velocity** is the touch-down event's (no value: `settings.velocity`; on pads with
`EASEMPE_PAD_VELOCITY_DISTANCE` the distance's). Curve 1 and the output 1..127 give exactly the
first mapping's `1 + round(f * 126)`, so `settings.velocity_source` (a table without an
expression) and the expression agree. **Z** follows the touch-down event (before the Note On,
with the initial expression) and, if `z_continuous`, every move of the touch (with the evdev
reader every frame in which the slot changed, also only its pressure or size); while the source
has no value Z keeps its last one (none yet: nothing). Its value goes to `z_target`:

- `EASEMPE_Z_PRESSURE`: the touch's channel pressure (the Note On's initial pressure, then the
  updates; repeats left out, as all expression values);
- `EASEMPE_Z_TIMBRE`: CC74 instead of Y's or the pad distance's;
- `EASEMPE_Z_CC`: `z_cc`, sent as the extra expression value (after bend, CC74, pressure; no rest
  value), the slot the pads' angle CC uses: a table with both is refused.

The touch state's `z` is the value (-1 none), `pressure` / `timbre` carry it where it went. The
parity tests cover every source and target, smoothing, strike only, channel mode, the keygrid and
the pads, injected touches with times and evdev replays with pressure and size ramps.

**Per device:** on the Duet MT_PRESSURE rises over about 0.3 s after landing and then follows
the finger continuously, smoother and lagging behind the contact area (research addendum, the
2026-12-21 note; an earlier note said it freezes): the first frame's value (the velocity) says
little there. The area (major × minor) reacts at once and works well as Z
(`area:z:50-90:curve=1.4:smooth=80` on the Duet). The touch debug view shows the strike's and the settled value
per finger (README "Touch debug and expression mapping"). A strike velocity from the settled
value would delay the Note On by that much; it is not done (the mapping stays generic).

## Touch samples (the debug view)

```c
easempe_set_sampling(e, 1);                       /* off by default: costs nothing then */
easempe_sample buf[256];
size_t n = easempe_read_samples(e, buf, 256);     /* one reader thread, at the UI's frame rate */
uint64_t lost = easempe_samples_dropped(e);       /* the ring was full */
```

While sampling is on, the engine records **every touch event** it sees into a lock-free SPSC
ring of `EASEMPE_SAMPLE_RING` (2048) samples: from the device every DOWN / MOVE / UP of a slot
(also those it ignores: while disabled, the device input off, fingers down before enabling;
`EASEMPE_SAMPLE_PLAYING` is clear then), and every `easempe_touch` / `easempe_touch_ex`. A sample
(`easempe_sample`) holds the time (the kernel's stamp, or the touch's), kind, id, the slot and the
raw position (`EASEMPE_SAMPLE_DEVICE`), the raw contact values with a flag each
(`EASEMPE_SAMPLE_PRESSURE`, `_MAJOR`, `_MINOR`, `_WIDTH_MAJOR`, `_WIDTH_MINOR`,
`_ORIENTATION`), the grid position (`EASEMPE_SAMPLE_POSITION`), and when the model holds the
touch after the event (`EASEMPE_SAMPLE_PLAYING`) its pad / cell, channel, note, velocity, bend,
CC74, channel pressure, Z and its smoothed level, the extra CC's value and the pads' distances.
The engine thread writes without waiting (a full ring drops and counts the new sample); turning
sampling off leaves the ring as it is. Python: `NativeEngine.set_sampling(on)`,
`read_samples()` (dicts, `None` where a flag is clear), `samples_dropped`;
`Instrument.set_sampling` / `read_samples` use them while attached (the Python path keeps its
own deque of the same dicts).

## The remote grid

```c
easempe_remote_grid g;
easempe_remote_grid_init(&g);                     /* 16 x 8, sliding, no z */
g.cols = 16; g.rows = 8;                          /* what the host shows (GridHost.shape) */
easempe_set_remote_grid(e, surface, sizeof(easempe_surface), &g);  /* the engine writes */
...
easempe_remote_grid_post(e, &ev);                 /* (2.2) a button, knob, ring, ring key; (2.3) a key */
easempe_remote_grid_release(e);                   /* hidden: every key up (EV_RESET) */
easempe_set_remote_grid(e, NULL, 0, NULL);        /* let go of the memory (its keys up) */
easempe_sync(e);                                  /* the acknowledgement: it no longer writes */
```

The engine writes a remote grid's key events (doc/CONTROL_SURFACE_PLAN.md, `easempe_surface.h`)
into the client's shared memory on its own thread (`src/remote_grid.c`): every touch (the
device's frames and `easempe_touch`) is hit-tested against `cols` x `rows` uniform keys over the
transform's grid rect and becomes EV_KEY (and, if the client asks, EV_KEY_MOVE) with the held
block written first, the touch's time (`time_us * 1000`), and one `easempe_surface_wake` per
touch frame or command batch that pushed. The rules are `ease_mpe/grid_host.py`'s, event for
event: the first finger down and the last one up, the lowest free finger number, sliding or
not, the edge key off the edge, a landing outside the rect (or while the client isn't alive:
`client_state`, its heartbeat) ignored, `events_wanted` read at every event for `fx` / `fy` /
`z`. `easempe_remote_grid.z` is z's mapping (source, `in_min` / `in_max`, `curve`,
`smooth_ms`; source NONE: no z); `z` is the smoothed level through the curve, 0..65535.

While a grid is set, the touches go only to it: the held notes are released when it is set and
nothing plays (no MIDI). The memory is validated with `easempe_surface_valid` (`-EPROTO`); the
same memory again changes the geometry and options and keeps the fingers; other memory or NULL
lets go of the old one first (its keys up). **One producer:** the engine is the ring's only
writer from the command until `set_remote_grid(NULL)` has run (`easempe_sync`); the host keeps
the memory mapped until then (`easempe_destroy` doesn't touch it). Samples of the touches the
grid took carry `EASEMPE_SAMPLE_GRID` (Python: `"grid"`), so a host follows them for its markers;
the samples of a touch the grid doesn't have (it landed outside the grid rect) carry no
`EASEMPE_SAMPLE_GRID`: those are the host's (2.2).
Python: `NativeEngine.set_remote_grid(address, length, cols, rows, slide, settings)`,
`remote_grid_release()`, `remote_grid_post(kind, x, value, touch, flags, time_ns, y=0)`;
`grid_host.GridHost.set_native(engine)` does the hand-over. An engine has one grid at a time: a
process hosting several clients' surfaces (zynthian: a `GridHost` per norns chain) gives it to the
one shown, `Instrument.set_grid_host(host)` (EMBEDDING.md "Several hosts"); switching lets go of
the old memory (its keys up) before the new one is set.

**The surface's other parts (2.2, the combined view).** A client may have buttons, knobs and an
arc next to its grid (norns' K1–K3, E1–E3, its rings). The host reads those touches itself (the
device's come back as samples outside the grid rect; `surface_parts.py` has the gestures) and
**posts** their events to the engine while it has the ring, so the ring keeps its one producer:
`easempe_remote_grid_post(e, &event)` queues an `easempe_surface_event` with the touches (in
order with them, `time_ns` as given) and the engine pushes it, woken with the batch's wake:

- `EASEMPE_EV_BUTTON` (x < 8, value 1 / 0): the held buttons first (`buttons_held`, as
  `easempe_surface_push_button` and `surface_shm.Host.button`: the engine keeps the mask, the
  host sends only the event);
- `EASEMPE_EV_ENC_KEY` (x < 4, value 1 / 0): the held block's `ring_keys` first (as
  `Host.ring_key`); the engine's key events keep the ring keys as they are;
- `EASEMPE_EV_KNOB` (x < 8), `EASEMPE_EV_ENC` (x < 4): as they are;
- (2.3) `EASEMPE_EV_KEY` (x < 32, y < 32, value 1 / 0): a key held without a finger (a
  controller's button mapped to it: `GridHost.post_key`). It is one more holder of the key besides
  the fingers: EV_KEY down for the first holder and up for the last (a finger and a post on one
  key: up when both let go), `EASEMPE_EV_NO_TOUCH`, no position or z (flags 0), `time_ns` as
  given, the held block first; a second post down (up) of the same key changes nothing; a post
  down outside the grid's `cols` x `rows` is dropped (its up still lets go);
- other kinds (KEY_MOVE is a finger's, RESET the release's) and indexes: `-EINVAL`; without a grid
  when the command runs it is dropped (the host posts only while the engine has the memory).

`easempe_remote_grid_release` and letting go of the memory also put the posted keys, ring keys and
buttons up: the held words cleared and EV_RESET when any key, ring key or button was held (as
`Host.reset`). `tests/test_surface_parts.py` checks the parity with the Python host (the ring's
slots, the held block and the held buttons byte for byte over a random sequence of buttons,
knobs, rings and ring keys), the order with the touches, and the device's touches outside the
grid reaching the parts; `tests/test_grid_threads.py` the posted keys' (the same events and held
block as the Python host's among random touches) and the engine writing while other threads post.

The structs and functions are additions: the ABI stays 2 (`easempe_sizeof("remote_grid")`);
`easempe_remote_grid_post` came with libeasempe 2.2.0, its EV_KEY with 2.3.0 (soname 2; a 2.2
library refuses a posted key with `-EINVAL`). `easempe_surface_event` is
tagged (`struct easempe_surface_event`) so `easempe.h` can declare it without including the
surface header. `easempe_remote_grid` is 112 bytes on every data model.

## The coordinate transform

`easempe_transform`, applied to each raw position:

1. normalise over the device's axis range: `u = (x - x_min) / (x_max - x_min)`, `v` likewise;
2. the calibration matrix, if `use_matrix` (as libinput's `LIBINPUT_CALIBRATION_MATRIX`, on
   the normalised position): `u' = m0 u + m1 v + m2`, `v' = m3 u + m4 v + m5`;
3. the rotation of the panel relative to the screen, clockwise: 0 `(u, v)`, 90 `(1 - v, u)`,
   180 `(1 - u, 1 - v)`, 270 `(v, 1 - u)` (90: the panel's top edge is the screen's right edge);
4. `flip_x`, `flip_y`;
5. screen pixels (`screen_width`, `screen_height`), then the grid:
   `((px - grid_x) / grid_width, (py - grid_y) / grid_height)`; without a grid rect the grid is
   the whole screen.

The host passes the grid's rect in screen coordinates. On Wayland a client doesn't know its
window's position, so the evdev path needs the window **fullscreen on the touch output** (then
window coordinates are screen coordinates); zynthian always is. The standalone window sends its
grid rect from QML (`setGridGeometry`) whenever it changes.

### Fullscreen (the standalone app, `ease_mpe/screenfit.py`)

A compositor may not honour the fullscreen request: niri opened the window as a 640 × 800 tile
on the Duet's 1280 × 800 output (zynthian's niri session opens other windows floating, and its
workspace helper toggles fullscreen on new windows, which undoes a fullscreen the app got
itself). The evdev touches are mapped to the whole screen, so the grid and the touches no longer
matched. With a touch device the app therefore compares its window with its screen (the size;
the position where Qt knows it) on every resize, move, screen change and fullscreen toggle,
after 0.4 s of quiet:

1. **covers the screen**: the device plays (as before);
2. **doesn't, and should be fullscreen** (`--fullscreen` or F11 on) **under niri**
   (`NIRI_SOCKET`): the app asks niri over its IPC socket (JSON lines, done in Python):
   `"Windows"` finds our window by PID (else the app id `ease-mpe`); `"Workspaces"` and
   `"Outputs"` give its output's logical size; only if niri sees the window smaller than that
   (niri's `FullscreenWindow` toggles) it sends `{"Action": {"FullscreenWindow": {"id": N}}}`.
   It checks again after a second, at most twice per mismatch;
3. meanwhile, and if that fails or isn't possible (another compositor, windowed on purpose):
   where Qt knows the window's position (X11, eglfs) the touches are **mapped through the
   window's geometry**; on Wayland the device's touches are switched off
   (`easempe_set_device_input(engine, 0)`; the engine keeps playing, fed by Qt's touch points
   through `easempe_touch`) — the **Qt touch fallback**. The status bar says which, e.g. "window
   not fullscreen (asked niri for fullscreen): Qt touch input, not evdev".

When the window covers the screen again, the device plays again (fingers already down wait
until they lift). Tests: `tests/test_screenfit.py` (a fake niri socket),
`tests/test_native.py` `ScreenFitBridgeTest`.

### The input gate (`ease_mpe/inputgate.py`, `Instrument.set_input_active`)

evdev has no notion of windows: without a grab the engine reads every touch, also those meant
for another window or another niri workspace (zynthian on workspace 1, ease-mpe fullscreen on
workspace 2: ease-mpe went on playing from zynthian's touches). So the device plays only while
the window is shown and active:

- **Qt:** the window's `active` and `visibility` (hidden or minimized: closed). Under niri,
  touching another window moves the focus there, so ease-mpe goes inactive.
- **niri** (`NIRI_SOCKET`): a background thread follows niri's IPC **event stream** (the request
  `"EventStream"`; `WorkspacesChanged`, `WorkspaceActivated`, `WindowsChanged`,
  `WindowOpenedOrChanged`, `WindowClosed`, `WindowFocusChanged`, `OverviewOpenedOrClosed`) and
  decides: our window (by PID, else the only one with the app id `ease-mpe`) has the focus, its
  workspace is the active one of its output, and the overview is closed. That also covers
  workspace switches by gesture or key, without a touch of ours, and an activation state a
  client may keep while its workspace is hidden.
- The two are **ANDed**: closed when either says so, with its reason ("window not active",
  "window hidden", "workspace not shown", "another window has the focus", "niri overview open").
  While niri can't tell (not running, the socket gone after a niri restart, our window not
  found) Qt alone decides; the thread connects again every second (to the same `NIRI_SOCKET`: a
  new niri also means a new Wayland connection, i.e. a new app).
- **Debounce:** closing waits 50 ms (activation flickers during a fullscreen toggle must not cut
  the notes); opening is immediate.

What closing does (`Instrument.set_input_active(False, reason)`, also the host API, EMBEDDING.md):
`easempe_enable(engine, 0)` first (every held note ends: its Note Off, then the rest values,
"What is sent"; new device touches are ignored), then `easempe_set_device_input(engine, 0)`
(the remote grid's device touches go up as key events; the grid is also hidden, Main.qml, which
sends `EV_RESET` if a key was still held; nothing more reaches its ring). The hands' calibration
loses its device touches (a CANCEL each) and gets none while closed, and the touch debug view's
samples leave out the device's downs and moves (ups pass). Opening: device input on, then
enabled; fingers down meanwhile are ignored until they lift (by the engine, and by the samples
for the calibration and the debug view). The status line shows "Input paused (reason)". The gate
holds the engine back only while the device's touches are wanted: in the Qt touch fallback
(screen fit `MODE_QT`) the compositor routes Qt's touches and the gate changes nothing; without
a touch device the app doesn't start it.

`--no-input-gate`: the gate stays open (a kiosk where the app is the only window). Tests:
`tests/test_inputgate.py` (a fake niri event stream with focus and workspace sequences and a
restart; the debounce; the engine: the release with the rest values, nothing while closed, a
finger across the reopening; the samples, the calibration, the remote grid; the window offscreen).

### Starting it from SSH (`ease-mpe-session`)

A program started from an SSH shell dies with the session unless detached, lacks the session's
Wayland environment, and on Nura gets no realtime priority (the SSH login has `RLIMIT_RTPRIO`
0, the kiosk session and the user's systemd manager `LimitRTPRIO=95`): JACK's callback and the
engine then run without SCHED_FIFO and JACK logs xruns. `ease-mpe-session` (also `python3 -m
ease_mpe.session`) starts ease-mpe in the running session, logs to
`~/.local/state/ease-mpe/session.log` and keeps a pid file for `--stop` / `--replace`:

```
ease-mpe-session --status        # the session's sockets, what each way gets (evdev access, RTPRIO)
ease-mpe-session --jack-connect AMYX_Modal_Synth-01:midi_in -- --native-device auto --rotation 90 --fullscreen
ease-mpe-session --stop
ease-mpe-ctl settings            # the running instance's settings (it gets --control auto)
```

It finds `XDG_RUNTIME_DIR` (`/run/user/UID`), the Wayland display and niri's socket
(`niri.<display>.<pid>.sock`), and starts through (`--via`):

- `niri`: niri's IPC `Spawn`: a child of the compositor with its environment and limits;
- `systemd`: `systemd-run --user --unit=ease-mpe-session -p LimitRTPRIO=95` with the
  environment passed in;
- `setsid`: a new session of the calling shell's process (its groups and limits).

`auto` takes niri when it has what is needed, then systemd, then setsid: the first with access
to the touchscreen (when `--native-device` is given) and realtime, else the first with the access.
It warns about a missing realtime priority or device access. **Groups are set at login:** on
the Duet the user was added to `input` after the kiosk session and the user manager started, so
only the SSH login could read `/dev/input` (and only it had no realtime); a new session (or
the udev rule below) gives both.

## Enable, release, reset: what is sent

Evdev bypasses the compositor: the engine also sees touches meant for other screens, menus or
dialogs. So it plays only while **enabled**, and the host enables it only while the grid screen
is visible and on top.

| When | What goes out |
|---|---|
| a finger lifts | its Note Off (velocity 64) on its channel; the channel's bend stays (the release tail keeps its pitch). Channel mode: the Note Off only when no other touch holds the same note; if it was the latest touch, the next latest held touch's bend / CC74 / pressure (or the rest values) where they differ |
| `easempe_enable(0)`, `easempe_release_all`, `easempe_stop`, `easempe_destroy` (Python: `release_all`, `stop`, a settings change, hiding the screen) | per held touch in touch-down order its Note Off as above; then, on every channel that had a sounding note (in Note On order), the rest values — pitch bend 8192 (`En 00 40`), CC74 64 (`Bn 4A 40`), channel pressure 0 (`Dn 00`) — each only where it differs from the last value sent on that channel |
| `easempe_set_table` (settings, scale, layout, channels) | the same release, on the old table and mode; then the new table with fresh voices (the allocation order starts over) and no memory of the values sent. **Held notes are released, never carried over** (the safe choice: a layout or channel change under a held finger would otherwise leave a note whose cell, channel or pitch no longer exists) |
| `easempe_reset` | the release, then CC123 All Notes Off (`Bn 7B 00`) on every channel notes play on: each MPE member in allocation order, or the channel-mode channel; nothing when nothing is playable |
| `easempe_send_config` (Python: `start()`) | forgets the last values sent; if `send_config`: MPE: RPN 6 (MCM) on the master if the zone is standard, RPN 0 (bend range) on every member and on the master (none without a master); channel mode: RPN 0 on the channel. Each RPN as CC101, CC100, CC6 (CC38), then the null RPN (CC101 127, CC100 127) |
| a touch lands | pitch bend, CC74 and channel pressure with its initial values on its channel (always, even when unchanged), then the Note On; with every member busy, the oldest note's Note Off first (stolen: its touch stays silent until it lifts) |

Touches down when the engine is enabled (or when the device is opened) are ignored until they
lift: a finger that was pressing a button on another screen does not start a note mid-air.
Touches that arrive while disabled are ignored the same way. The Python path sends the same
bytes in every case (the parity tests check it).

## Device discovery, hotplug, permissions

- `config.device`: an evdev path, `"auto"`, or NULL (no device: touches only through
  `easempe_touch` and the replay `easempe_feed_events`). `"auto"` takes the first
  `/dev/input/event*` (by number) with `INPUT_PROP_DIRECT`, `ABS_MT_SLOT` and
  `ABS_MT_POSITION_X/Y`, and without `BTN_TOOL_PEN` / `BTN_STYLUS` (not a pen, not a touchpad).
  `easempe_find_device` gives that path without an engine.
- **A choice:** `easempe_list_devices(entries, max)` lists every device with multitouch
  positions, by event number: path, name, ranges and resolution, slots, the axes present
  (`has_pressure`, `has_major`, `has_minor` and their ranges), `direct` (a touchscreen, not a
  touchpad), `pen`, `protocol_b` (has slots) and `usable` (what "auto" picks from). Python:
  `native.list_devices()` (dicts). zynthian shows the usable ones and passes the chosen path as
  `config.device`. Listing opens each `/dev/input/event*` read-only for its capabilities.
- The device is opened **read-only, without EVIOCGRAB**: the compositor and Qt still get every
  touch (to draw, and for the rest of the UI). The QML touch area over the grid must be off
  while the engine reads the device (`KeyGrid.inputEnabled: false`; the standalone binds it to
  `ease.nativeInput`), else every touch plays twice.
- Multitouch protocol B only (slots and tracking ids; every current touchscreen driver). Each
  `SYN_REPORT` ends a frame: first the lifts (in slot order), then the landings and moves. A
  tracking id replaced within one frame is a lift and a landing. `ABS_MT_PRESSURE` and
  `ABS_MT_TOUCH_MAJOR/MINOR` are kept per touch (`raw_pressure`, `raw_major`, `raw_minor` in the
  state, -1 where the device has none) and feed the expression mapping; `ABS_MT_WIDTH_MAJOR/MINOR`
  and `ABS_MT_ORIENTATION` are read for the touch samples only. A frame in which only these
  change is a move.
- `SYN_DROPPED` (the kernel's buffer overflowed): the events up to the next `SYN_REPORT` are
  dropped, then the slots are read back from the device (`EVIOCGMTSLOTS`) and the differences
  reported (raw ioctls; libevdev isn't needed for this). In a replay there is no device to read
  back from, so the frame after the drop simply continues.
- Hotplug: on ENODEV (or any read error) the device is closed, its touches end (Note Offs), and
  the engine retries every second (no udev needed); `"auto"` searches again each time.
- **Permissions.** The device nodes belong to root:input (mode 0660). zynthian runs as root. For
  a desktop user, either the `input` group (simple, but that reads every keyboard too) or a
  narrower udev rule giving the seat's user access to touchscreens only:

  ```
  # /etc/udev/rules.d/70-ease-mpe-touchscreen.rules
  SUBSYSTEM=="input", KERNEL=="event*", ENV{ID_INPUT_TOUCHSCREEN}=="1", TAG+="uaccess"
  ```

  For packagers: this is a choice for the system, not something the package should install by
  default (it lets the logged-in user read the touchscreen, including what is typed on an
  on-screen keyboard). Document it, or ship it disabled. SCHED_FIFO needs `RLIMIT_RTPRIO` >= 60
  (see "Threads"); without it the engine runs as a normal thread.

## Python: the binding and the switch

`ease_mpe.native.NativeEngine(jack=False, jack_suffix=None, device=None, sink=None,
rt_priority=60, jack_retry_ms=0)` wraps an engine: `start`, `stop`, `close`, `set_table(grid, settings)`,
`set_transform(rotation=, flip_x=, flip_y=, matrix=, screen=(w, h), grid_rect=(x, y, w, h))`,
`enable`, `send_config`, `release_all`, `reset`, `touch(kind, id, x, y, pressure=None,
size=None, minor=None, time_us=None)` (`easempe_touch_ex`), `set_sampling(on)`, `read_samples()`,
`samples_dropped`, `sync`, `seq`,
`state()`, `read_monitor()`, `stats()`, `device_info()`, `connect(port)`; for the replay
`set_device_info(native.device_info(...))` and `feed_events([(sec, usec, type, code, value),
...])`; `set_device_input(on)` (the Qt touch fallback); `native.map_point(transform, info, x, y)` is the C transform; `native.list_devices()`,
`native.find_device()` the devices; `stats()` adds `sched` ("SCHED_FIFO", "SCHED_OTHER",
"none"), `rt_error_text` and `jack_error_text`. `jack_info()` (None without `jack`): `active`,
`client`, `error`, `error_text`, and `text` for a status line ("JACK ease-mpe:mpe_out", or the
warning "JACK: no output: server not running (status: failure, server failed)");
`native.jack_error_text(error, status)` is the library's text. `Instrument.jack_info()` is the
attached engine's, and `dump_state()` (`--dump`, `ease-mpe-ctl state`) has it as `"jack"`.

**The instrument switches** with `Instrument.attach_native(engine, send_config=True)` and back
with `detach_native()`:

- while attached, the engine plays: `touch(event)` forwards to it (scripted touches, the
  control socket, the mouse or QML touches when no device is read); every settings change
  (`apply_settings`, `apply_channel_mode`, `from_dict`) releases the held notes and pushes the
  new table; `start()`, `release_all()`, `reset()` go to the engine (and wait for it);
- `poll()` takes the engine's changes: the touches (`touches_info()`, `lit()` read the engine's
  state) and its messages into the MIDI log and `monitor`. The bridge's 16 ms timer calls it;
  a host without the bridge calls it at its frame rate;
- detached (or without the library), everything is the Python path as before.

The QML side (the bridge): `nativeInput` (true while the engine reads a device and plays its
touches, false in the Qt touch fallback: bind
`KeyGrid.inputEnabled: !bridge.nativeInput`), `setGridGeometry(x, y, w, h, screenW, screenH)`,
`setScreenActive(bool)` (enables the engine). The standalone window enables it while it is
visible and active (with a device) or visible (without one).

**The standalone app:**

```
ease-mpe --native                         # the C model, MIDI through ALSA (the sink) as before
ease-mpe --native-device auto --fullscreen --rotation 90   # the evdev reader (Duet in landscape)
ease-mpe --jack [--jack-suffix S] [--jack-connect PORT]    # MIDI on ease-mpe[-S]:mpe_out instead
```

`--flip-x`, `--flip-y`, `--calibration "a b c d e f"` complete the transform. The status bar
says which library, whether the thread got SCHED_FIFO, the device and the JACK client. With
`--jack` it follows the JACK output every second: without a client the line starts with the
warning "JACK: no output: <reason> (retrying)"; when the library's watcher gets a client (jackd
started, restarted, a name came free) the line names it and `--jack-connect` connects again.

## zynthian

The screen (zynqt, the qt6-port session) owns one engine:

```python
from ease_mpe import native

if native.available():
    self.engine = native.NativeEngine(jack=True, device="auto")   # client "ease-mpe", port "mpe_out"
    self.engine.start()
    self.instrument.attach_native(self.engine, send_config=False)   # zynthian configures the synth

def show(self, chain):
    self.instrument.from_dict(state)
    self.instrument.apply_channel_mode(self.chain_manager.mpe_input_mode(chain), send_config=False)
    self.engine.set_transform(rotation=..., screen=(w, h), grid_rect=(x, y, w, h))
    self.engine.enable(True)        # only while the grid screen is on top

def hide(self, chain):
    self.engine.enable(False)       # releases everything (see "What is sent")

def focus_changed(self, shown):     # the grid shown in zynthian's window, which has the focus
    self.instrument.set_input_active(shown, "zynthian: grid not in front")
```

- **The input gate** ("The input gate"): evdev reads past the compositor, so when another window
  or workspace is shown, `Instrument.set_input_active(False, reason)` holds the device's touches
  back (the held notes end; fingers down meanwhile are ignored until they lift).

- **The port** is an MPE input device for zynthian, routed like a hardware controller in MULTI
  mode (the channels are kept): zynthian's side (the electra-engine session) adds a device entry
  matching `ease-mpe` + `mpe_out` and autoconnects it.
- **The channels:** `mpe_input_mode(chain)` gives the 0-based dict; `apply_channel_mode` does
  the `shared` filtering in Python and pushes the result (mode, master or none, members,
  channel or none) as a new table, the same atomic swap as any settings change. A target chain
  change releases the held notes. The library knows nothing about zynthian.
- **No UI events:** the notes don't go through `ui_send_*` any more (that remains the fallback
  without the library: the Python path with `ZynCoreMidiOut`, or a byte sink calling
  `ui_send_midi_event`).
- **Threads:** the engine thread is the library's; the Qt thread polls `instrument.poll()` (the
  bridge does) and draws.

## Tests

- `native/tests/test_unit.c` (`meson test`, no framework): the ring (also two threads), voice
  allocation, the encoders and rounding, the in-tune mapping and the period rule, the release
  and reset bytes, the transform, the JACK placement, the capability match, the expression
  mapping (sources, levels, curves, Z's smoothing, strike only, CC74, a CC, bad expressions), the
  sample ring (device frames while disabled, injected touches with their time, a full ring), and an evdev replay
  through the engine with the Duet's characteristics (10 slots, 7200 × 11520 at 53 units/mm,
  pressure 0..127): disabled and pre-enable touches ignored, two fingers in one frame, a glide,
  `SYN_DROPPED`, a tracking id replaced, enable/disable, a table swap, the threaded engine.
- `native/tests/test_jack.c`: only with a reachable JACK server (exit 77 = skipped otherwise; it
  never starts one; the no-server part runs first, also without one): no server (a
  `JACK_DEFAULT_SERVER` / `PIPEWIRE_REMOTE` nobody runs: the error, the watcher's vain tries,
  the engine plays on), every name taken (`-EBUSY`, then the watcher takes the name that comes
  free), unique client names (also the `-2` fallback), the pretty name, a real-time replay into
  a reader client: all events, in order, at one period's latency. The names, the errors and the
  watcher are checked against PipeWire's JACK and jack2 1.9.22 (Alpine, `jackd -d dummy`, also
  a jackd killed and restarted); the latency part also against jack2 on the Duet (ALSA) and
  jack2's dummy backend: it failed there until the clock offset (jack2's CLOCK_MONOTONIC_RAW).
- `test_unit.c` also checks the name search against a stub server: PipeWire's and jack2's
  refusals, no server, a server that refuses everyone, every name taken; and the error texts.
- `tests/test_native.py` (skipped without the library): **parity** of the MIDI bytes and of the
  touches between a Python `Instrument` and one with the engine attached: the pads (16 drum and
  handpan variants, also drawn-only, wide hit areas, a distance clamp, filled and portrait: every
  pad struck at its centre, edge, in its enlarged zone, outside and slid; the pan's rim from just
  inside to outside all around; slides from every field into its neighbour's area; a fuzz with
  aspect and settings changes; the app headless and offscreen), scripted touches,
  stealing, channel mode, settings changes, 21 setting variants (in-key, 17-TET,
  Bohlen-Pierce, hidden cells, small grids, notes beyond 127, master none, upper zone, channel
  none, ...) and a seeded fuzz of thousands of touches; the expression mapping (13 variants:
  every source and Z target, curves, inverted ranges, smoothing over the events' times, strike
  only, channel mode, keygrid and pads; contact values changing alone, unknown, equal times); the
  evdev replay against the Python model in portrait, landscape with a bar, flipped and
  calibrated, and with pressure / size / minor ramps (frames of only them, width and
  orientation) into Z; the sample ring; the standalone app headless and offscreen with and
  without `--native` (identical MIDI and dump; also with the debug view shown and a Z mapping).
  A JACK output that can't open (no server): `jack_info`, the dump's `"jack"`, the app's
  "JACK: no output" line, the engine playing on; the status line following the JACK state (a
  client that comes gets `--jack-connect` again).

- `native/tests/test_grid.c`: the remote grid: device frames as key events and the held
  block, nothing played, the hand-over (EV_RESET, then silence), the posted events (in order
  with the touches, the held buttons and ring keys, the release, the arguments, the samples of
  a touch outside the grid rect without the GRID flag), the arguments, a stopped
  client, and the latency from a fed frame to a client asleep in `easempe_surface_wait` (printed:
  median 12 µs, p99 69 µs on the development machine, SCHED_OTHER).
- `tests/test_grid_native.py`: the remote grid's parity with `grid_host.GridHost`: the rings'
  slots and held blocks byte for byte (EV_RESET's time aside) over scripted and seeded random
  touch sequences (sizes 16 x 8 to 32 x 32 and 5 x 3, slide on and off, every `events_wanted`, z
  off, from pressure and smoothed, from the area), an overflowing ring and a multi-slot evdev
  replay; the hand-over (one writer at a time, a lapse, an exited client, a restart, the engine
  thread).

## Limits and open points

- Checked on the Duet (2026-12-20): `--rotation 90` matches under niri's output transform 90
  (scale 1.5, logical 1280 × 800); the feel of the timing still to judge with realtime
  priority (started from SSH there was none, see "Starting it from SSH").
- The keygrid and the pads (drums, handpan, hands, the thunder layout with its controller pads);
  faders and other elements (phase 2) will extend the table.
- The velocity and Z from the contact values are optional (`--map`); they help only where the
  panel reports a usable signal (on the Duet the contact area as Z; its pressure is smoothed and
lags behind the area). A change of the
  mapping is a table swap like any other: the held notes end.
- A table swap releases every held note. Keeping the voices whose cells still map to the same
  note and channel (e.g. a colour or Y-mode change) is a possible later improvement.
- Protocol A (no slots) and single-touch devices aren't supported by the reader.
