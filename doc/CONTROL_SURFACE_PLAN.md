# Remote control surfaces: plan

Status 2026-12-26: phases 1, 2 and 3 done. The shared memory header
([`native/include/easempe_surface.h`](../native/include/easempe_surface.h)), its tests and a
Python reference of the protocol ([`ease_mpe/surface_shm.py`](../ease_mpe/surface_shm.py)) exist;
ease-mpe hosts the remote grid (`--mode grid`: `ease_mpe/grid_host.py`, `qt_surface.py`,
`RemoteGrid.qml`) with a reference client (`ease_mpe/grid_demo.py`); with the native engine its
thread writes the key events (phase 3: `easempe_set_remote_grid`, §5 "The hand-over"). Status
2026-12-27: the layout **1.1** (§10: buttons, knobs and a display, appended after 1.0) is in the
header, the Python reference and the tests; **the combined view and the arc (phase 4) are done**
(branch `norns-view`): `--mode grid` shows a client's grid, screen, buttons, knobs and arc on one
screen (§2 "Both on one screen", §5, §10), with the native engine writing the other parts'
events posted to it (libeasempe 2.2.0, `easempe_remote_grid_post`). Next: the Duet with a real
norns; zynthian (phase 5). The user's decisions on §9 are in §9.

## 1. Goal and roles

ease-mpe becomes a **general touch control surface**, with MIDI/MPE as one of its consumers. Next
to its *model-driven* surfaces (the keygrid, the pads: ease-mpe knows what a touch means and sends
MIDI), it gets *client-driven* ones:

- **the remote grid**: a monome-like grid of keys with varibright LEDs;
- **the remote arc**: up to four monome-arc-like rings;
- (1.1, §10) **buttons, knobs and a display**: a device's own controls and screen (norns' K1–K3,
  E1–E3 and its 128 × 64 OLED).

The split of the work:

| | ease-mpe (the host) | the client |
|---|---|---|
| draws the surface, labels, groups | yes | — |
| reads the touches, hit test, gestures | yes | — |
| what a key or a ring does | — | yes |
| the LEDs, the labels | shows them | owns them |
| physical devices (monome over libmonome/serialosc) | — | yes (norns keeps them) |

The first client is **norns** (norns-ease: matron's virtual grid and arc). Later ones: zynseq,
Anton, anything that can map a file and poll a ring. Later still, ease-mpe runs as a library
inside zynthian (EMBEDDING.md), and the same surfaces are zynthian's.

## 2. The surfaces

### Remote grid

- **Size:** what the client has (`grid_wanted_cols × rows`), up to 32 × 32 (the header's limit;
  every monome and norns' virtual grid fit in 16 × 16; the room is for zynseq-like clients). The
  host's user may ask for a size (`grid_request_cols/rows`: norns' 8×8 / 16×8 / 16×16 switch); the
  client follows if it can. **The negotiation as built (phase 2):** the host always writes its
  offer in `grid_request_*`: the user's size (`grid_size` 8x8, 16x8, 16x16) or, with `auto`, the
  client's `grid_wanted_*` echoed back (so a client sees "the host shows what I want"). The host
  shows the grid block's `cols × rows` (what the client actually draws), before the first block
  `grid_wanted_*`, else the request, else 16 × 8. A client that follows a request updates
  `grid_wanted_*` and its block; one that can't keeps its size and the host shows that.
- **Keys:** one EV_KEY down when the first finger lands on a key, up when the last one leaves it
  (several fingers on several keys at once: real multi-touch; two on one key: one down, one up).
  `touch` says which finger (0 for the first finger down, the lowest free number for the next).
  **Sliding is the default** (the user's decision, §9): a moving finger releases its key and
  presses the one it enters (painting steps in a sequencer, runs). The option *no sliding*
  (`grid_slide` off) makes a finger keep its key until it lifts (like a pressed button; no
  accidental steps when the finger rolls); it may suit small screens. A finger that slides off
  the grid's edge keeps the edge key; a touch that lands outside the key area is ignored.
- **Extras per touch** (only if the client sets `events_wanted`): the position inside the key
  (`fx`, `fy`, 0..65535), the contact (`z`: area or pressure from the expression mapping's source)
  on EV_KEY (`WANT_KEY_POS`) and while the key is held, EV_KEY_MOVE (`WANT_KEY_MOVE`). norns
  takes neither. EV_KEY_MOVE (phase 2's decision): only when asked, at most one per touch event,
  for a finger's moves within the key it holds; without sliding also when it has left the key
  (still that key, `fx`/`fy` clamped to it). `z` is the Z mapping's level through its curve
  (`z_source`, `z_in_*`, `z_curve`; `EV_F_Z` only when the source has a value), 0..65535.
- **LEDs:** levels 0–15 per key and the global intensity 0–15, drawn as monome-like varibright
  pads: a warm white (themeable) whose brightness is `level / 15 × intensity / 15` through a
  perceptual curve, level 0 still a faint pad outline so the keys are visible on a dark grid.
- **Labels** (the client's, replacing norns-ease's `.labels` file): a name per key (≤ 8 bytes of
  UTF-8, drawn small inside the pad, over the LED), a title (the page, focus, held modifiers: a
  line above the grid), the script's name and where the names come from (the script itself or an
  overlay), and up to 32 **groups**: named rectangles of keys, drawn as an outline with the name on
  its border (`OUTLINE`) or as a tinted area (`REGION`). Inside a group a key shows only what
  differs (the grid_labels convention).
- **Layout options:** fill the window (keys stretched), square keys (letterboxed, the default),
  rotate to fit (a 16 × 8 grid on a portrait screen turned by 90°). This rotation is the host's
  drawing only: the events always carry the client's coordinates (x from the left, y from the top,
  as its device has them). **The monome rotation** (`grid:rotation()` in norns) is a client
  concern: libmonome turns the coordinates before the virtual serial device, so the shm carries
  device coordinates and the host never knows about it.
- **Hit areas:** the gaps between keys belong to the nearest key (as the pads' `hit_max` does), so
  a quick finger that lands between two keys still presses one.

### Remote arc

- **Rings:** 1–4 rings of 64 LEDs (0 at the top, clockwise), levels 0–15, intensity, and a **dot**
  per ring (where the knob points, in turns; the client keeps it, as norns-ease's `sn_arc_follow`
  does today; < 0: none).
- **Turning:** a circular drag around a ring's centre turns it: one full turn of the finger around
  the centre is one turn of the knob, `EASEMPE_SURFACE_TICKS_PER_TURN` = 1024 ticks (norns'
  SN_ARC_ENC unit, so matron's conversion stays). The host accumulates the angle per touch and
  emits whole ticks (EV_ENC, value ± ticks, + clockwise), at most one event per touch frame and
  ring. **Fine:** while a second finger rests anywhere on the arc's background (or an on-screen
  *fine* key is held), the ticks are 1/8, flagged `EV_F_FINE`. A vertical drag over the ring (for
  small rings) turns too: one ring height = 1/4 turn, up clockwise.
- **Key per ring:** a tap in the ring's centre disc (inside 45 % of its radius): EV_ENC_KEY down /
  up. A touch that starts in the centre stays the key and doesn't turn.
- **As built (phase 4, `surface_parts.py`):** as above; the vertical drag is for small rings
  (radius under 40 px), larger ones turn only by the circular drag (a vertical drag on a ring's
  side would turn it the other way round on the other side). The fine finger: one resting on the
  arc's area (not on a ring) or a second one on the same ring (the first one turns it). The
  fractions are kept per finger (no tick lost), at most one EV_ENC per ring per touch frame.
- **Labels:** a name per ring (≤ 16 bytes), drawn under it.

### Both on one screen

One host page per client, showing what the client offers (`features`, `grid_wanted_*`,
`arc_wanted_rings`): the grid, the arc, or both. With both: the arc's rings in a column right of
the grid in landscape when the width left over is at least a quarter of the screen, otherwise in
a row under it; a switch shows either one full size. Separate pages (a grid page, an arc page) are
the same components placed by a host (zynthian's own layout); the QML items are independent:
`RemoteGrid` and `RemoteArc` take a surface object each.

**As built (the combined view, with 1.1's screen, buttons and knobs):** `RemoteSurface.qml` shows
every part the client offers (F_GRID, F_DISPLAY, F_BUTTONS / F_KNOBS, F_ARC with rings), placed by
`ease_mpe/surface_layout.py` (Qt-free, so the same rects place the items and hit-test the
touches, also the native engine's): the screen with the controls in norns' order (E1 and K1 left
of it, E2 E3 over K2 K3 right of it) form a **strip**, on top of the grid or left of it; the rings
go into the strip, in a column right of the grid or in a row under it. Every arrangement is
tried and the one whose grid keys are the largest wins; the strip takes a share of the view
(27 % of the height on top, 30 % of the width at the side) even when the grid could use it, and
grows into what the grid can't use (a 16 × 16 grid on a landscape screen: a side strip with a
large screen); minimums (a 52 px control cell, a 64 px screen, a 96 px ring) shrink only for
views too small for them. 1280 × 800 with a 16 × 8 grid: the strip on top, the screen 388 × 194,
the knobs 76 px, the rings 139 px, keys of 65 px. Portrait stacks them (strip, grid, rings). The
user's switches (the bar's Screen, Controls, Arc; `grid_screen`, `grid_controls`, `grid_arc`)
hide a part (it lets go of what it holds; the client keeps it plugged, only `*_VISIBLE` clears).
A separate `RemoteArc` item for a host's own pages is not built: a host places the same parts
through the layout's rects.

### What is reused

- the touch pipeline (Qt touch points, or the evdev engine), the coordinate transform and the
  screen fit;
- the pads' hit test ideas (the nearest key in the gaps) and the expression mapping (`z_source`,
  ranges, curves) for `z`;
- not the hands calibration, the voices or the MIDI paths.

## 3. The shared memory (the main deliverable)

[`native/include/easempe_surface.h`](../native/include/easempe_surface.h) is the contract; this
section explains it. It is C11 and C++11 (`extern "C"`), header-only, and has a ctypes mirror in
`ease_mpe/surface_shm.py`.

### The file, naming, discovery

- **One file per client instance:** `<dir>/surface-<client>-<instance>.shm`, e.g.
  `surface-norns-0.shm`, where `<dir>` is `$EASEMPE_SURFACE_DIR`, else `$XDG_RUNTIME_DIR/ease-mpe`
  (mode 0700), else `/tmp/ease-mpe-<uid>`. The file is 0600 and 280192 bytes (1.0's 17472
  and the 1.1 blocks of §10).
- **The client creates it:** `easempe_surface_create()` writes `<path>.tmp`, initialises it (the
  magic last) and renames it into place, so nobody maps a half-made file. A restarted client makes
  a new file (a new inode and `client_id`); the client removes it when it ends.
- **The host discovers by scanning** the directory for `surface-*.shm` (once a second, or on
  inotify) and keeps those with the right magic, major version and a fresh client heartbeat
  (`surface_shm.scan()`). No registry file: one would need its own locking and go stale when a
  client dies; the directory *is* the registry.
- **One host per file:** the host claims it with `flock(LOCK_EX | LOCK_NB)` on the file
  (`easempe_surface_attach()`); a second ease-mpe gets `EWOULDBLOCK` and shows the surface as
  taken. The kernel releases the claim when the host dies.

### Presence (replaces "plug by repeating")

Today a host keeps norns' virtual grid plugged by repeating SN_GRID_PLUG about every second, and
it lapses after 3 s. Now each side writes a **heartbeat** word: CLOCK_MONOTONIC in ms, the low 32
bits (never 0), renewed every 250 ms (`EASEMPE_SURFACE_HEARTBEAT_MS`). A heartbeat older than
`EASEMPE_SURFACE_LAPSE_MS` (2000 ms) or 0 means that side is gone; the comparison is wrap-safe.

- the client writes `client_heartbeat_ms`, `client_state` (starting, ready, stopped), what it has
  (`grid_wanted_cols/rows`, `arc_wanted_rings`) and what it takes (`events_wanted`);
- `client_state` **STARTING**: the client runs; its controls may not respond yet. Hosts keep the surface
  usable (grid and arc plugged, shown and played) and may show the controls (buttons, knobs) as disabled.
  **READY**: everything responds. **STOPPED** (or a lapse): the client is gone;
- the host writes `host_pid`, `host_id` (new at every attach), `host_heartbeat_ms` and
  `host_flags`: `GRID_PLUGGED` (it offers the grid: the client plugs its virtual device),
  `GRID_VISIBLE` (and shows it now), the same for the arc; and the size requests;
- **the client plugs** its virtual grid while the host is alive and `GRID_PLUGGED` is set;
  **the host shows** the grid while the client is alive and has one. Either lapsing unplugs, on
  both sides, with no messages.
- **A client's process gone** counts at once: the host checks `kill(client_pid, 0)` at every
  presence tick, and ESRCH is a lapse right away (every key up, `GRID_VISIBLE` cleared, the native
  engine detached), not 2 s later. norns-run SIGTERMs the whole tree, so norns has no exit handler
  and its file keeps `READY` and its last heartbeat until the restart replaces it. Only the dead
  side is shortened: a reused pid can make a dead client look alive, so the heartbeat stays what
  says "alive"; EPERM (another user's process) and a pid of 0 count as alive.
- A **new `host_id`** tells the client a host (re)attached: it releases what it holds (the host
  also starts with EV_RESET).

The heartbeats are 32-bit ms, not 64-bit ns, on purpose: a single aligned 32-bit store is one
access on every target and from Python, where a 64-bit word may tear on armv7. The events carry
full 64-bit ns times; they are protected by the ring.

### The blocks

Every block starts with `{magic, size, seq, reserved}`. **seq is a sequence lock:** the writer makes
it odd, writes, makes it even; a reader copies and keeps the copy only if seq was even and
unchanged. **seq moves only on a change** (`easempe_surface_update` compares first), so seq / 2 is
the block's frame: a reader polls one word per display frame and copies only when it moved.

| Offset | Block | Size | Writer | Contents |
|---:|---|---:|---|---|
| 0 | header | 256 | client 0–127, host 128–255 | magic "ESRF", version major/minor, size, features, client pid/id/instance/name/title, heartbeats, state, wanted/requested sizes, host flags |
| 256 | grid | 1088 | client | cols, rows, intensity, flags, `level[32][32]` [y][x] |
| 1344 | arc | 384 | client | rings, intensity, flags, `level[4][64]`, `dot[4]` (float turns) |
| 1728 | labels | 9216 | client | cols, rows, group count, script kind, script[32], title[64], ring names [4][16], 32 groups {x1 y1 x2 y2 style name[16]}, `key[32][32][8]` |
| 10944 | held | 192 | host | the held keys (a bit per key per row), the held ring keys |
| 11136 | ring | 192 | host: dropped, head; client: tail, waiting | magic, size, capacity, slot size, dropped, head (own cache line), tail and waiting (own cache line) |
| 11328 | events | 256 × 24 | host | the slots |
| 17472 | controls, buttons held, display, frames | | | version 1.1: §10 |
| **280192** | | | | total (1.0 ended at 17472) |

The event (24 bytes): `u64 time_ns` (CLOCK_MONOTONIC: the evdev time of the touch), `u8 kind`,
`u8 touch` (the finger, 0xff none), `u8 x, y` (key; the ring in x), `i32 value`, `u16 fx, fy, z`,
`u16 flags` (`POS`, `Z`, `FINE`). Kinds: `KEY` (1 down, 0 up), `KEY_MOVE`, `ENC` (ticks), `ENC_KEY`,
`RESET` (every key and ring key up).

### The event ring

Single producer (the host), single consumer (the client), lock-free, as `native/src/ring.h`: a
power-of-two slot array (256), `head` (the host's) and `tail` (the client's) run freely as
32-bit counters and are masked; each side reads the other's word with acquire and publishes its
own with release. **Overflow:** a full ring drops the new event and counts it in `dropped`. The
**held block** is written before every key event, so it is right even when the event was dropped:
a client that sees `dropped` move makes its keys match `held` (a lost key-up can't leave a stuck
key). 256 slots are some seconds of frantic playing at a client that polls every 10 ms, so this is
the exception.

**Waking instead of polling** (Linux). The client may sleep until events come:
`easempe_surface_wait(s, timeout_ms)` sets the ring's `waiting` word (a seq_cst store), checks
head ≠ tail again, and sleeps with `FUTEX_WAIT` on the **ring's head word**, expecting the head it
saw; a push in between changes head, so the kernel doesn't sleep (no lost wakeup). It returns 1
(events), 0 (the timeout or a signal) or -1 (errno) and clears `waiting`. The host, after the
pushes of a touch frame, calls `easempe_surface_wake(s)`: a full fence (head's store before
`waiting`'s load, the mirror of the client's order), and `FUTEX_WAKE` (one waiter) only if
`waiting` is set, so it costs a load when nobody sleeps. The futexes are **shared** (no
`FUTEX_PRIVATE_FLAG`): the word is mapped by two processes. The timeout should be heartbeat-sized
(250 ms), so a client also renews its heartbeat and notices a lapsed host while nothing is played.
32-bit systems with a 64-bit `time_t` (musl, `_TIME_BITS=64`) use `SYS_futex_time64`. Measured
on the development machine: a sleeping thread is running again about 8 µs after the push.
Python: `Client.wait()` and `Host.wake()` do the same through `libc.syscall` (SYS_futex: x86_64
202, aarch64 98, armv7 and i686 240; `surface_shm.FUTEX`); elsewhere `wake` does nothing and
the client's timeout bounds the latency. The helpers are Linux only (`__linux__`) and left out
with `EASEMPE_SURFACE_NO_POSIX`; polling the ring stays possible (a client that has its own loop,
such as a game-loop UI, just pops).

`waiting` took reserved space in the ring's client line (offset 132 of the ring, 11268 in the
file): every other offset and the total size are unchanged, and the version stays **1.0**, since
nothing has been released yet (from the first release on, such an addition counts a minor).

Who writes the ring: exactly one producer at a time. With the native engine and a live client
its thread writes every event, also those of Qt touches, the mouse and scripts (the host posts
them to it with `easempe_touch`); without it (or while the client is lapsed) the Python host
does. The hand-over between the two is §5's.

### Atomics, C and C++

The words are plain `uint32_t` fields accessed with the GCC/Clang `__atomic` builtins
(`easempe_surface_load/store`, the fences inside the helpers), as norns-ease's `noodles_shm.h`
does. They work alike in C and C++ on the same memory and keep the layout a plain struct.
`<stdatomic.h>`'s `_Atomic` isn't C++ before C++23 and `std::atomic<uint32_t>` isn't a layout
contract with C, so neither is used in the structs.

**Python** reads and writes the words with ctypes (one aligned load or store each) and gets the
fences from libatomic's `atomic_thread_fence` (`surface_shm.FENCE == "libatomic"`). Without
libatomic the protocol is right on x86 and between threads of one process, not across processes
on ARM: the production writer on the Duet is the engine's (phase 3) or uses libatomic.

### Versioning and layout rules

- `version_major` (1) changes with any incompatible change; a host and a client of different
  majors don't talk (the user's no-compatibility rule: no translation code). `version_minor`
  counts additions: new fields in reserved space (zero = not set) or new blocks at the end (a
  feature bit, a larger `size`). Each block carries its size; the ring its capacity and slot size.
- **Which files a side accepts** (`easempe_surface_valid`, `Host.attach`): the same major and a
  file (and `header.size`) at least its own `sizeof(easempe_surface)`. A later minor's larger
  file is fine (the additions it doesn't know are left alone); an earlier minor's smaller file is
  refused with `EPROTO`. So a 1.1 host doesn't attach 1.0 clients: both sides are developed
  together, and there is no code for "this file has no display".
- Fixed-width fields only, no pointers, natural alignment, the 64-bit field only at 8-byte
  offsets, every offset explicit: the file is identical on x86_64, i686, aarch64 and armv7. The
  header `_Static_assert`s every block's size and offset (in C and C++); `native/tests/` checks
  them on the build machine and `tests/test_surface_shm.py` with clang's four cross targets and
  against the ctypes mirror field by field.
- Native byte order: both sides are on one computer.

## 4. The in-process API

**One code path: the same layout in any memory.** A client in the same process (zynseq inside
zynthian, with ease-mpe as zynthian's library) uses the same struct in an anonymous mapping or a
memfd instead of a file; the protocol (seqlocks, the ring, presence) is identical, so there's one
implementation and one set of tests. A separate C API (`easempe_surface_set_levels`,
`…_poll_events`) would be a second protocol to keep equal to the shm one for no gain: the header's
inline helpers *are* the API.

- **C/C++:** the header's helpers: `easempe_surface_init` (on any zeroed memory),
  `easempe_surface_update` / `_read` / `_seq` (blocks), `_push` / `_pop` / `_flush` (events),
  `_alive` / `_heartbeat` (presence), `_wait` / `_wake` (Linux); the file helpers `_create` / `_attach` / `_detach` are only
  for the shared file.
- **Python:** `surface_shm.Client` / `Host` on a file today; phase 2 adds `from_address(addr)`
  for memory a host hands over (an anonymous `mmap` or a C library's buffer).
- **libeasempe** (phase 3): `easempe_set_remote_grid(e, memory, length, grid)`: the engine thread
  writes a grid's key events straight into the ring (doc/NATIVE.md "The remote grid"). As built,
  the grid is its own small struct (cols, rows, slide, z's mapping), not pads in the table: the
  keys are uniform over the grid rect, so the hit test is two multiplications, and the table
  (the MIDI model's) stays as it is. Thin exported wrappers of the header's helpers (real fences
  for ctypes without libatomic) were not needed: the production writer is the engine.

## 5. Rendering and threads

- **Drawing:** the QML items (`RemoteGrid`, `RemoteArc`) poll the blocks' `seq` and copy and
  redraw only when it moved. One atomic load per block per poll when nothing changes. **As built
  (phase 2):** the poll is the bridge's 16 ms timer (`SurfaceBridge.tick`), not a
  `FrameAnimation`: a running FrameAnimation makes the scene graph render every frame whether or
  not anything changed (a full-screen redraw at 60 Hz on the Duet's Mali); the timer costs one
  load per block and redraws only on a change, at most once per tick, for up to 16 ms of added
  latency (about what a vsync-aligned poll would add too). The LEDs are **one texture**
  (`qt_surface.GridLevels`: a texel per key, an indexed image whose colour table is the
  varibright ramp at the block's intensity, scaled with nearest filtering) under a static mask
  (`RemoteGrid.qml`: the gaps and rounded corners in the background colour, a faint edge per key;
  a cached layer, rebuilt only on a resize). A change of all 256 keys is one copy of the block,
  one 16 × 16 texture upload and one redraw: measured offscreen at 1920 × 1200 with a 16 × 16
  grid changing at 30 Hz, the UI thread's tick takes 0.09 ms (median; 0.17 ms p95) and the window
  redraws once per change (146 redraws for 147 changes), none without one. The labels and groups
  are Repeaters over lists rebuilt only on the labels' frame. (A `Repeater` of key items bound to
  a level model was the alternative: a binding update per changed key per frame through Python.)
- **Touches, native (phase 3, as built):** the engine's thread hit-tests the touch frame and
  writes EV_KEY / EV_KEY_MOVE to the ring (the held block first, the evdev time in `time_ns`),
  then wakes the client once per frame (`native/src/remote_grid.c`, the rules of `grid_host.py`
  event for event). Measured on the development machine (`native/tests/test_grid.c`, 400 frames
  fed to a running engine thread without SCHED_FIFO, a client thread asleep in
  `easempe_surface_wait`): from the frame's time to the client running again, median 12 µs, p90
  21 µs, p99 69 µs, max 0.1 ms; no Python on the path.
- **The display, the rings (the combined view):** the display's `frame` is polled at the same
  tick; a moved frame is copied (`Host.read_display`) only while the display is shown, and
  `SurfaceDisplay` (`qt_surface.py`) renders it into one texture only on a new frame or a resize:
  norns' display list through norns-ease's `norns_host.display.render` at the item's device
  pixels (sharp at any size; imported at use time, ease-mpe doesn't depend on it), GRAY8 /
  ARGB32 as their own pixels, scaled nearest. Measured offscreen on the development machine with
  a fake norns publishing at 30 Hz: one render per frame, render and upload 0.7 ms (median) at
  390 × 195, the bridge's tick 0.08 ms; the renderer alone 0.3 ms for a simple frame and 1.3 ms
  for a dense one (317 ops), mostly Python per op, little per pixel. A ring is a
  `QQuickPaintedItem` (`RingLevels`) painted again only when the arc block changed.
- **The other parts' touches:** one touch area over the whole view gives every touch to the host
  normalised to the key area; a touch landing on the keys is the grid's, one landing elsewhere
  the other parts' (buttons, knobs, rings: `surface_parts.Parts`, in the view's pixels through
  the layout's key rect), and its moves and lift follow it there. With the native engine its
  device touches outside the grid rect come back as samples without `EASEMPE_SAMPLE_GRID` and
  take the same way; the parts' events go to the engine (`easempe_remote_grid_post`) while it
  has the ring, so it stays the one producer (below).
- **Touches, Python (the fallback and phase 2):** Qt touch points → the bridge → `Host.key()` and
  `Host.wake()` on the Qt thread. Slower (the Qt event loop, the GIL) but the same events. As
  built: the touches go through the instrument (`Instrument.touch` → `Instrument.grid_sink` →
  `GridHost.touch`), so scripted touches (`--touch`, the control socket) press keys too; nothing
  plays meanwhile. The control socket addresses the surface in its own terms (README "Control
  socket": `cell` the client's key, `button` / `knob` / `ring` / `ring_key` by 0-based index
  through `GridHost.press` / `turn`, the parts' writer; `dump`'s `remote_surface`; the replies'
  `time_ns` for latency checks). The client is woken once per event-loop pass after the touches (a zero timer),
  not per touch point. In phase 2 the native engine's device touches came this way too (from its
  sample ring, at `Instrument.poll`'s 16 ms); phase 3 writes them in the engine's thread.
- **The hand-over (one producer):** `GridHost.set_native(engine)` (the instrument calls it
  whenever its engine on the remote grid changes: `Instrument.grid_native`). The engine writes
  while there is one and a claimed client is alive; to give it the writing, the host releases
  its own keys (EV_RESET), flushes, and posts `easempe_set_remote_grid(memory, …)`: commands run
  in order, so the engine's first write comes after the host's last. To take it back (no
  engine, the client lapsed or its process gone, a restarted client or another one, the grid
  off) the host posts `easempe_set_remote_grid(NULL)` (the engine's keys up: the held block
  cleared, EV_RESET if it held any) and waits with `easempe_sync`, the acknowledgement: after it
  the engine doesn't touch the memory, so the host may write again, or unmap it. A config
  change (the shape, the slide, z) on the same memory keeps the fingers. Meanwhile the host's
  own touches (mouse, Qt, scripts) go to the engine (`easempe_touch`), and the samples the
  engine took (`EASEMPE_SAMPLE_GRID`) only move the host's markers; samples around a hand-over
  are taken by the side whose flag they carry. `tests/test_grid_native.py` checks it: no host
  write while the engine has the memory, the engine silent after the sync, a lapse, an exited
  client, a restart, the grid hidden and off, the engine thread while the host ticks.
  **The other parts (2.2):** while the engine has the ring the host posts its buttons', knobs',
  rings' and ring keys' events (`easempe_remote_grid_post`, queued with the touches, pushed in
  order, woken with the batch). The engine keeps the held words as the host's helpers do: the
  held buttons before EV_BUTTON, the held block's `ring_keys` before EV_ENC_KEY (the posted
  command carries only the event; the Python host's `Host.button` / `ring_key` do the same, and
  `tests/test_surface_parts.py` compares the two byte for byte). The engine's release and its
  letting go clear them too (EV_RESET when anything was held), and the host forgets its parts'
  held state with them. The engine takes the ring only from a client with a grid (F_GRID): for
  one without, the host writes everything.
- **Presence:** the host renews its heartbeat from its UI loop (250 ms); it is hidden-tolerant:
  2 s of a stalled UI thread (GC, a page load) don't unplug the client's grid.
- **The client** sleeps in `easempe_surface_wait` (a thread of its own, e.g. next to matron's
  virtual devices; 250 ms timeout for its heartbeat) or polls the ring from its own loop, and
  writes the blocks whenever its LEDs or labels change; it never waits for the host's drawing.

## 6. Sync with norns-ease

The header lives in ease-mpe (`native/include/easempe_surface.h`) and is installed with the
library (`meson install`: `includedir/easempe_surface.h`; `pkg-config --cflags easempe` finds
it). norns-ease uses it in one of two ways:

1. **Copy and test:** norns-ease keeps a copy at `plugin/easempe_surface.h` and a ctest compares it
   byte for byte with ease-mpe's when the repository is next to it (`../ease-mpe` or
   `EASEMPE_DIR`), skipping otherwise; its CI builds without ease-mpe. This is the zyncoder /
   zynthian-ui pattern (a master copy and a byte-identical copy checked by a test).
2. **Installed header (recommended):** norns-ease's `linux/CMakeLists.txt` finds `easempe` with
   `pkg_check_modules` and includes `<easempe_surface.h>`; no copy. ease-mpe is packaged for Arch
   and Nura (Nura's `-dev` subpackage has the headers), so the norns-ease builds on those systems
   and the Duet get the header the running ease-mpe was built with. Its CI installs ease-mpe's
   header (a `meson setup -Djack=disabled -Dtests=false` and `meson install` of the checkout,
   seconds), or builds the surface code only when `easempe_surface.h` is found
   (`check_include_file`); the former keeps the code always compiled.

Recommendation: **2**. There is no second copy to drift, the version that matters is the one
installed next to the running ease-mpe, and the layout asserts in the header itself fail the
norns-ease build if anything were off. Copy-and-test only adds a check whose failure means
"copy it again".

## 7. Migration for norns

In norns-ease (the norns-noodles session's work, after phase 2):

- **stays:** the virtual grid and arc behind a pty speaking the monome serial protocol
  (`vgrid_device.c`, `vgrid_proto.c`), so libmonome, matron and the scripts see real devices; the
  physical monome devices (libmonome/serialosc).
- **new in `headless_devices.cc`:** create `surface-norns-<NORNS_INSTANCE>.shm` at start
  (features grid, arc, labels), renew the heartbeat from the lapse thread, plug the virtual grid
  while the host is alive with `GRID_PLUGGED` (size: `grid_request_*` if set, else the current
  one; `grid_wanted_*` says it back), the same for the arc; a thread sleeping in
  `easempe_surface_wait` takes the events (EV_KEY → `vgrid_key`,
  EV_ENC → `vgrid_enc` and the dot, EV_ENC_KEY → `vgrid_enc_key`, EV_RESET and a new `host_id` →
  every key up, `dropped` moved → match `held`); `grid_changed` / `arc_changed` write the grid
  and arc blocks instead of the noodles shm's.
- **the grid_labels mod** writes the labels block (through a small Lua binding in matron) instead
  of the `.labels` file; groups become 0-based.
- **removed (no compatibility):** SN_GRID_PLUG, SN_GRID_KEY, SN_ARC_PLUG, SN_ARC_ENC, SN_ARC_KEY
  in `remote_protocol.h` and their UDP handling; the GRID and ARC blocks of `noodles_shm.h` and
  their feature bits (a new NSHM version, since the later blocks move); the `.labels` file.
  The Noodles window (`sdl_window.cc`, `vpanes.cc`) keeps its own panes.
- zynthian's norns widget stops drawing the grid itself: ease-mpe's surface shows it.

## 8. Phases

1. **The header and its tests** (this round): `easempe_surface.h`, `native/tests/test_surface.c`
   (layout, seqlocks, the ring, two threads, the file's creation, claim and presence, the futex
   wake between threads and across a fork, the timeout; meson),
   `ease_mpe/surface_shm.py` (the ctypes mirror and the reference client and host) with
   `tests/test_surface_shm.py` (the mirror against the C offsets, the clang cross targets in C and
   C++, the protocol in one process and in threads, a C client against the Python host, the wake
   of a Python and of a C client by the Python host).
2. **ease-mpe's remote grid (done 2026-12-26):** `RemoteGrid.qml` (varibright pads, labels,
   groups, the waiting state; square keys letterboxed: the other layout options, stretched and
   rotated, are left for later), `grid_host.GridHost` (Qt-free: the scan, the claim, presence,
   the size offer, the blocks when their seq moved, touches → key events with and without
   sliding, the held block), `qt_surface.SurfaceBridge` and `GridLevels` (the LED texture), the
   app's `--mode grid` with `--grid-client NAME[-N]|auto`, `--grid-slide/--no-grid-slide`,
   `--grid-labels/--no-grid-labels`, `--grid-size` (saved; state version 11) and the bar's
   client chooser, status, title, Slide, Labels and Size; headless too (`--no-gui --mode grid`:
   plugged, not visible, scripted touches); the test client `ease-mpe-grid-demo` (a step
   sequencer with a running playhead, labels, groups, `wait()`); tests: `tests/test_grid.py`
   (host and client in one process and in threads, a restarted client, the lapse, the size,
   touches with and without sliding against the held block, no MIDI, the native engine's device
   touches, grid_demo as a process with a headless host) and `tests/test_gui_grid.py`
   (offscreen: the window, mouse and touch presses, the redraw count, labels and groups, the
   waiting state, an app run with grid_demo).
3. **The native ring writer (done 2026-12-26):** `easempe_set_remote_grid` /
   `easempe_remote_grid_release` (a struct of its own, `easempe_remote_grid`, not the table's
   pads; ABI 2 kept), `native/src/remote_grid.c` on the engine thread (EV_KEY / EV_KEY_MOVE with
   the evdev time, the held block, one wake per frame; nothing plays meanwhile),
   `EASEMPE_SAMPLE_GRID`, the hand-over in `GridHost.set_native` (§5), the exited client's
   immediate lapse (§3); tests: `native/tests/test_grid.c` (device frames, the hand-over, the
   arguments, the latency) and `tests/test_grid_native.py` (the parity: the rings' slots and the
   held blocks byte for byte over scripted and random sequences, 48 random variants of size,
   slide, events wanted and z, an overflowing ring and the evdev replay with several slots; the
   hand-over).
4. **The arc (done 2026-12-27, with the combined view):** the rings in `RemoteSurface.qml`
   (`RingLevels`), the gestures (circular drag, fine, centre key; a vertical drag for small rings)
   in Python (`surface_parts.py`); the engine writes them posted (`easempe_remote_grid_post`), it
   doesn't hit-test the rings itself (the host reads those touches from its samples: the rings
   need no µs latency, and one gesture implementation serves the mouse, Qt touches and the
   device).
5. **zynthian:** the surfaces in zynthian's QML (the norns widget's grid replaced), the in-process
   memory (`from_address`) for zynseq and others.
6. **Layout 1.1 (the header done 2026-12-27, §10):** buttons, knobs and a display in the header,
   `surface_shm.py` and the tests; **the norns view done 2026-12-27** (the combined view, §2,
   §5, §10 "Order").

## 9. Decisions (the user's, 2026-12-26)

1. **Sliding is the default** (step painting, runs): a finger sliding onto another key releases
   the old one and presses the new one. "No sliding" (a finger keeps its key until it lifts) is
   an option (`grid_slide`, `--no-grid-slide`, the bar's "Slide"), perhaps for small screens.
   Done in phase 2.
2. **Fine turning on the arc:** a second finger resting on the arc's background, as proposed
   (phase 4).
3. **Several hosts:** one ease-mpe per client file (the `flock`), as designed.

## 10. Version 1.1: buttons, knobs, a display

norns has more than a grid and an arc: three keys (K1–K3), three endless encoders (E1–E3) and a
128 × 64 screen. Version 1.1 carries them, so ease-mpe can show a whole norns: its screen drawn
by the host, its keys and encoders as touch controls. The blocks are **appended after 1.0's
layout** (every 1.0 offset is unchanged); `EASEMPE_SURFACE_VERSION_MINOR` is 1 and the file is
280192 bytes. A 1.1 side refuses a 1.0 file (§3 "Versioning").

### Layout

| Offset | Block | Size | Writer | Contents |
|---:|---|---:|---|---|
| 17472 | controls | 256 | client | `button_count`, `knob_count` (≤ 8 each), flags, `button[8][8]` and `knob[8][8]` names (NUL-padded: "K1", "E1"), `u16 knob_steps[8]` (steps per turn for the drawing, 0: the host's default), `u8 button_flags[8]` (`BUTTON_MODIFIER`), `u8 button_led[8]` (0–15, `NO_LED` 0xff), 64 reserved |
| 17728 | buttons held | 64 | host | `buttons`: bit n while button n is held |
| 17792 | display | 256 | client | the descriptor (seq-locked): `format`, `width`, `height`, flags, `resources[128]`; then `which` (160), `frame` (164), `buf[2]` (192) {length, generation, frame} |
| 18048 | display data | 2 × 131072 | client | the two frame buffers (`EASEMPE_SURFACE_DISPLAY_MAX` each) |
| **280192** | | | | total |

Every block starts with `{magic, size, seq, reserved}` as in 1.0 ("CTRL", "BTNS", "DISP"; the
display's size counts its frame buffers). The header's `_Static_assert`s pin every new offset; the
clang cross targets (x86_64, aarch64, armv7, i686) and the ctypes mirror are checked as for 1.0.

Feature bits (the client's offer): `F_BUTTONS`, `F_KNOBS`, `F_DISPLAY`. Host flags, as the grid's
and the arc's: `BUTTONS_PLUGGED` / `_VISIBLE`, `KNOBS_PLUGGED` / `_VISIBLE`, `DISPLAY_PLUGGED`
(the host shows the client's display) / `DISPLAY_VISIBLE` (and it is on screen now). Without
`DISPLAY_VISIBLE` the client may skip publishing frames (it publishes one when the bit comes back).

### The controls

The client writes the controls block (`easempe_surface_set_controls`, `Client.set_controls`)
whenever its buttons or knobs change (norns: once, "K1".."K3", "E1".."E3", K1 a modifier, no LEDs);
the host reads it on a seq change (`easempe_surface_read_controls`, `Host.read_controls`) and
draws a button per name and a knob per name. A **modifier** button stays usable while other
buttons are held (norns' K1, held while K2 or K3 is pressed): the host must not lock it out when
another button is down, nor the others while it is. `button_led` is a light per button (0–15), `NO_LED` (the
init's value) for none. `knob_steps` is only a drawing hint (the ticks of the host's knob).

### Buttons and knobs: the events

- `EV_BUTTON` (6): `x` the button (0-based), `value` 1 down / 0 up, `touch` the finger.
- `EV_KNOB` (7): `x` the knob, `value` signed steps (1 per detent, + clockwise; norns' encoder
  delta), `EV_F_FINE` when turned with the fine modifier (already scaled).
- They are not the arc's `ENC` / `ENC_KEY`, and the buttons are not grid keys: their own events
  and their own held block.
- **The held buttons:** the host writes the `buttons held` mask **before every EV_BUTTON**
  (`easempe_surface_push_button`, `Host.button`), so it is right even when the ring was full: a
  client that sees `dropped` move makes its buttons match it (`easempe_surface_read_buttons_held`,
  `read_buttons_held`). Knobs need none (steps are relative).
- **EV_RESET** also means every button is up; the host clears the mask before it
  (`easempe_surface_push_reset`, `Host.reset`). The grid's held block stays its writer's (the
  host, or the engine while it has the ring).

### The display

The descriptor (`easempe_surface_set_display`, `Client.set_display`) says what the frames are:

| `format` | | the bytes |
|---:|---|---|
| 1 | `DISPLAY_NORNS_ND` | norns' display list "ND" v1: the ops of a frame (norns-ease `linux/display-list.md`; the renderer `linux/python/norns_display.py`). The header carries the bytes and the number, not the ops. |
| 2 | `DISPLAY_GRAY8` | pixels, a byte each, rows of `width` bytes |
| 3 | `DISPLAY_ARGB32` | pixels, a native-endian `uint32` each, premultiplied (cairo's ARGB32), rows of `4 × width` bytes |

`width` × `height` are the client's pixels (norns: 128 × 64); `resources` (128 bytes,
NUL-terminated) is the client's resource directory, where the host finds the fonts of an ND
frame's TEXT ops (norns: `/usr/share/norns/resources`).

**The frames: a double buffer, one writer.** Each of the two buffers has its own lock word
(`generation`, odd while written) and its `length` and `frame` number; `which` names the buffer
with the latest frame and `frame` (in the block) counts the frames published (0: none yet).

- **The client** (`easempe_surface_display_publish`, `Client.publish_display`) writes the buffer
  `which` does **not** name: its generation odd, the bytes, `length`, `frame`, its generation even
  (release); then `which` (release), then `frame` (release). It never writes the buffer the host
  is told to read.
- **The host** polls `frame` (`easempe_surface_display_frame`) and, when it moved, reads
  (`easempe_surface_display_read`, `Host.read_display`): `which` (acquire), that buffer's
  generation (acquire; odd: retry; 0: nothing yet), `length` and `frame`, the bytes; then it keeps
  the copy only if the generation **and** `which` are unchanged, else it tries again (64 times,
  then "try at the next poll").
- **The race window:** a host that read `which` and is still copying when the client has
  published the next frame (into the other buffer) and begun the one after (into this buffer)
  sees the generation move and retries with the new `which`. A frame is at most 128 KiB, a copy
  some µs; norns publishes at most at its screen rate, so a retry is rare. The check of `which` keeps the frames in order: without it, a host whose `which` is a
  flip behind can take a newer frame that is complete but not yet published and then, at the next
  read, the older published one.
- `native/tests/test_surface.c` checks it with a client thread publishing 200000 frames of
  varying length (every byte of frame k a value of k mod 16, so frames k and k + 2, which share a
  buffer, differ in every byte and in length) and a host thread copying the latest one over and
  over: no torn and no backwards frame is accepted (without the generation check the same test
  finds torn copies); `tests/test_surface_shm.py` does the same through the Python reference.

### Who writes what (1.1)

| | client | host |
|---|---|---|
| controls block | writes | reads (seq) |
| buttons held | reads (after `dropped` moved, on RESET) | writes before every EV_BUTTON, clears before EV_RESET |
| display descriptor, frames | writes (publish) | reads (polls `frame`) |
| EV_BUTTON, EV_KNOB | takes | pushes |
| BUTTONS/KNOBS/DISPLAY_PLUGGED/_VISIBLE | reads | writes |

With the native engine on the ring (§5 "The hand-over") only the engine pushes events: the host's
button and knob events are **posted to the engine** (`easempe_remote_grid_post`, libeasempe
2.2.0); the engine writes the held buttons before each EV_BUTTON itself, as
`easempe_surface_push_button` does.

### The norns view (as built)

- **K1–K3:** a touch presses (EV_BUTTON 1, the held mask first), the last finger's lift releases;
  several at once (K1 held, K2 with a second finger); a finger sliding off keeps its button. The
  client's `button_led` shows as a light. Greyed while the client is STARTING; the events go
  anyway (norns drops them itself until it is ready).
- **E1–E3:** a circular drag around the knob, one turn of the finger one turn of the knob,
  `knob_steps` detents to the turn (24 when the client gives none), + clockwise (EV_KNOB); a finger
  landing in the knob's centre (inside 35 % of its radius) drags vertically instead (up
  clockwise, the knob's height a quarter turn). **Fine:** while another finger rests on the
  controls' strip (not on a button: K1 held with E2 is norns' alternate function, not fine) or a
  second one on the same knob, a quarter of the steps, EV_F_FINE; the fractions are kept, no step
  is lost. At most one EV_KNOB per knob per touch frame.
- **The display:** §5 "The display, the rings"; dimmed while STARTING; "norns_host not installed"
  where norns-ease's renderer isn't importable.

### Order

1. **This step (done):** the header, `surface_shm.py`, the tests and this section.
2. **ease-mpe's norns view (done 2026-12-27):** the display drawn by norns' renderer
   (`norns_host.display`), the buttons and knobs as touch controls (a tap for a button, a circular
   drag for a knob, fine with a second finger as on the arc), next to the grid; and phase 4 (the
   arc).
3. ease-mpe only **attaches**: a separate launcher starts norns; ease-mpe finds its file as
   today (§3 "The file, naming, discovery").
