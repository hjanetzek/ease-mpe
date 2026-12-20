# ease-mpe

A touchscreen MPE instrument and touch controller for Linux (PySide6/QML): isomorphic grids,
keyboards and drum pads with visual feedback and Erae-like modes, and touch versions of the
controllers DrivenByMoss supports.

It is also a library: the Qt-free core (instrument, settings, MIDI output interface) and the QML
module `EaseMpe` can be embedded in a host such as the zynthian Qt6 UI; see
[doc/EMBEDDING.md](doc/EMBEDDING.md).

Status: phase 1 (the MPE keygrid) works; see [doc/STATUS.md](doc/STATUS.md),
[doc/PLAN.md](doc/PLAN.md), [doc/ARCHITECTURE.md](doc/ARCHITECTURE.md) and the research in
[doc/research/](doc/research/TOUCH_MPE_RESEARCH.md).

Needs python3 (3.10 or newer) and PySide6 (6.5 or newer) for the window; MIDI goes through the
ALSA sequencer (libasound, via ctypes). No other packages. The core runs without PySide6.
Optionally, the C library `libeasempe` (below) plays in its own realtime thread: the touchscreen
through evdev, MIDI on a JACK port.

## Installing

From the checkout nothing needs installing (`./run.sh`). As a package (setuptools, see
`pyproject.toml`):

    python3 -m build --wheel --no-isolation     # then install the wheel with your tool
    pip install --no-deps .                      # or directly

This installs the package `ease_mpe` with its QML files and the commands `ease-mpe` and
`ease-mpe-touch-probe`. `data/ease-mpe.desktop` and `data/ease-mpe.svg` are for distribution
packages (to `share/applications` and `share/icons/hicolor/scalable/apps`).

## The native realtime path (optional)

`libeasempe` (C, in `native/`) reads the touchscreen through evdev on its own high-priority
thread and runs the playing model in C on a table computed by Python, sending MIDI to a JACK
MIDI port (`ease-mpe:mpe_out`, frame-stamped) or back to Python's output. Design, API, the JACK
names, permissions and the zynthian integration: [doc/NATIVE.md](doc/NATIVE.md).

    meson setup native/build native && ninja -C native/build    # libeasempe.so.1
    meson test -C native/build                                   # the C tests
    meson install -C native/build                                # lib, easempe.h, easempe.pc

It needs libc, pthreads and libjack (pkg-config `jack`; Arch: `jack2` or `pipewire-jack`;
Alpine / Nura: `jack-dev` or `pipewire-jack`; Debian: `libjack-jackd2-dev`); `-Djack=disabled`
builds it without JACK. Python finds it through `EASE_MPE_LIBRARY`, next to the package, in
`native/build/` of the checkout, or installed (`libeasempe.so.1`); without it everything runs in
Python as before.

    ./run.sh --native                              # the C model, MIDI through ALSA as usual
    ./run.sh --native-device auto --fullscreen --rotation 90    # play from evdev (fullscreen!)
    ./run.sh --jack --jack-connect "Surge XT:midi_in"           # MIDI on the JACK port

## Playing

    ./run.sh                       # or: python3 -m ease_mpe, or ease-mpe when installed
    ./run.sh --fullscreen --connect "Surge XT"
    ./run.sh --help

The keygrid fills the window: 12 columns × 6 rows by default, a semitone per column, rows a fourth
apart (`--row-offset 5`), C3 at the bottom left. Cells are coloured by their role in the scale:
blue the tonic, grey in the scale, dark outside it (`--hide-outside` hides them). A finger lights
its cell (yellow) and every other cell with the same note (darker yellow), and shows a ring, the
line from its touch-down point, a bar for the bend and the bend and CC74 values.

- **X: pitch bend.** Slide sideways to bend; one cell width is one cell's interval, so a glide
  lands exactly on the neighbour's note. The note starts in tune wherever the finger lands
  (snap), and vibrato is relative to the touch-down point. A band of `--in-tune` cell widths
  around each cell centre (default 0.3) plays the exact note, so a resting finger and a glide that
  stops near a centre stay in tune. `--no-snap`: the pitch follows the absolute X position.
- **Y: CC74 (timbre).** `--y-mode drag` (default): 64 at touch-down, up/down from there (64 steps
  per cell height, `--y-drag-range`); `--y-mode absolute`: the position in the cell, 0 at the
  bottom, 127 at the top.
- Velocity is fixed (`--velocity`); with the evdev reader it can come from the landing's pressure
  or contact size where the panel reports one (`--velocity-source pressure|size`,
  `--velocity-in-min/max`; doc/NATIVE.md). There is no aftertouch yet (most touch panels have no
  usable pressure, see the research).

The bar at the top holds the settings: scale, tonic, layout (chromatic, or in-key: a column per
scale degree), the row offset in semitones or scale steps, the Y mode, the octave, the MIDI mode,
out-of-scale cells shown or hidden, snap. On narrow windows its controls wrap into more rows; on
small ones (480×320) it lies over the grid while open. Key **S** (or the gear) folds it, **F2** shows the MIDI monitor,
**F11** toggles fullscreen, **Ctrl+M** sends the MPE configuration again. The mouse plays as one
finger.

## Connecting a synth

ease-mpe is the ALSA sequencer client `ease-mpe` with the output port `MPE out`. At the start it
sends the MPE configuration (lower zone: master channel 1, members 2..16, RPN 6) and the pitch
bend ranges (±48 on the members, ±2 on the master); then every note goes out on its own member
channel with its pitch bend, CC74 and channel pressure 0 before the Note On.

Connect it in one of these ways:

- `--connect PORT` at the start (a port or client name such as `"Surge XT"`, or `client:port`;
  repeatable);
- `aconnect`: `aconnect -l` lists the ports, then e.g. `aconnect ease-mpe:0 'Surge XT':0`;
- in the synth's MIDI settings: enable the input `ease-mpe` / `MPE out` (the JUCE standalones
  such as Surge XT and Vital list the ALSA ports there; with PipeWire also in a patchbay like
  qpwgraph).

In the synth, switch MPE on (Surge XT: the main menu's MPE settings; Vital: "MPE enabled" in its
settings). Both take the bend range from the RPN.

A synth connected after ease-mpe started has missed the configuration: press Ctrl+M (or send the
control command `config`). If the pitch is off by a factor, set the synth's MPE bend range to 48
by hand.

The channels (1-based on the command line):

- `--zone upper` (master 16, members below it), `--master CH` (or `none`: no master channel,
  nothing sent on one), `--members N`, `--member-channels 2-9,11` (explicit),
  `--exclude-channels 16` (never a member);
- `--mode channel --channel CH` (`none`: nothing playable, no MIDI): for synths without MPE, plain notes on one channel; the most
  recently touched note's bend, CC74 and pressure go out channel-wide (±`--channel-bend-range`,
  default 2), and when it ends the previous held note's;
- `--no-config`: no MCM / bend range RPNs (the synth is configured otherwise).

## Automated runs (headless, offscreen)

As the DrivenByMoss controller simulators:

    # No Qt at all: the model and the MIDI
    python3 -m ease_mpe --no-gui --monitor --touch "down id=1 cell=0,0" \
        --touch "glide id=1 cell=1,0 ms=200" --touch "up id=1" --quit-when-done

    # The window offscreen, a screenshot and the state while the fingers are down
    QT_QPA_PLATFORM=offscreen python3 -m ease_mpe --no-alsa --size 1280x800 \
        --touch "down id=1 cell=2,1" --touch "glide id=1 cell=3,1 fx=0.3 ms=100" \
        --quit-when-done --screenshot /tmp/grid.png --dump /tmp/grid.json

**Scripted touches** (`--touch ACTION`, repeatable, run one after another, `--touch-gap` apart,
the first after `--touch-delay`):

    down id=N (x=X y=Y | cell=C,R [fx=FX] [fy=FY])     a finger lands
    move id=N (x=X y=Y | cell=C,R [fx=FX] [fy=FY])     it moves
    up id=N                                              it lifts
    glide id=N (x=X y=Y | cell=...) [ms=300] [steps=10]  moves there in steps
    tap (x=X y=Y | cell=...) [id=N] [ms=200]             down, hold, up
    wait MS                                              a pause (300, 300ms, 0.3s)

x/y are normalised to the grid (x from the left, y from the top); `cell=C,R` is a cell (0-based,
row 0 at the bottom) with fx/fy the point inside it (0..1, fy from the bottom; default the centre).

`--quit-when-done` quits once the actions have run (taking `--screenshot` first);
`--quit-after S` quits after S seconds. `--midi-out-file PATH` writes every message sent as a
hex line (also with `--no-alsa`). `--client-name` gives a test instance its own ALSA name.

### State dump

`--dump PATH` writes the state as JSON at the end (before the held notes are released) and on
SIGUSR1: the settings, the zone, the cells (rows top first, `"NAME:role"`, `*` held, `+` sounding,
`""` hidden), the touches (cell, channel, note, pitch, bend, CC74, positions) and the last 64 MIDI
messages.

### Control socket

`--control PATH` listens on a Unix socket for JSON lines, one request per line and one response
line each (`{"ok": true, ...}` or `{"ok": false, "error": ...}`); a command answers when it is
done:

    {"cmd": "down", "id": 1, "cell": [0, 0]}        {"cmd": "move", "id": 1, "x": 0.2, "y": 0.9}
    {"cmd": "glide", "id": 1, "cell": [1, 0], "ms": 300, "steps": 10}
    {"cmd": "up", "id": 1}       {"cmd": "tap", "cell": [3, 2], "ms": 200}     {"cmd": "wait", "ms": 100}
    {"cmd": "set", "scale": "dorian", "tonic": "D", "layout": "in-key", "row_offset": 3, "row_unit": "steps"}
    {"cmd": "settings"}  {"cmd": "dump"}  {"cmd": "screenshot", "path": "/tmp/s.png"}
    {"cmd": "config"}  {"cmd": "release_all"}  {"cmd": "help"}  {"cmd": "quit"}

An optional `"req"` is echoed in the response (`"id"` is the touch id).

## Tests

    python3 -m unittest discover -s tests -t .
    meson test -C native/build        # the C tests, when the library is built

With the library built, `tests/test_native.py` compares the MIDI of the Python and the native
path byte by byte (scripted touches, a fuzz, evdev replays, the app); without it they are
skipped. The GUI tests run offscreen (the test sets QT_QPA_PLATFORM=offscreen); the ALSA test is skipped
without a usable sequencer; `tests/test_no_qt.py` checks that the core imports with PySide6
blocked. The tests need no config and no writable home.

## Tools

`ease-mpe-session` (or `python3 -m ease_mpe.session`) starts ease-mpe in the running graphical
session from another shell (SSH): detached, with the session's Wayland/niri environment, through
niri's spawn, a `systemd-run --user` unit or setsid, logging to a file; `--status` shows which
way gets the touchscreen and realtime priority, `--stop` ends it (doc/NATIVE.md "Starting it
from SSH"):

    ease-mpe-session --jack-connect "Surge XT:midi_in" -- --native-device auto --rotation 90 --fullscreen

With `--native-device` the window must cover the screen: if the compositor didn't make it
fullscreen, the app asks niri (its IPC), else maps the touches through the window or falls back
to Qt's touch input, with a note in the status line (doc/NATIVE.md "Fullscreen").

`ease-mpe-touch-probe` (or `python3 -m ease_mpe.touch_probe`) measures what a touchscreen reports
through evdev (rate, pressure, contact size, jitter); see its `--help`.

`examples/embed_minimal.py`: a minimal host embedding the keygrid (doc/EMBEDDING.md);
`examples/zyncore_midi_out.py`: the MIDI output adapter for zynthian's lib_zyncore (a stub).

## License

GPL-3.0-or-later (COPYING). The run scaffolding, the ALSA client and the QML window are adapted
from the DrivenByMoss controller simulators (drivenbymoss-rust, same author); the musical model
follows ideas of EigenD and MEC (GPL-3), see the research.
