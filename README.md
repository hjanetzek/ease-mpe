# ease-mpe

A touchscreen MPE instrument and touch controller for Linux (PySide6/QML): isomorphic grids,
keyboards and drum pads with visual feedback and Erae-like modes, and touch versions of the
controllers DrivenByMoss supports.

Status: phase 1 (the MPE keygrid) works; see [doc/STATUS.md](doc/STATUS.md),
[doc/PLAN.md](doc/PLAN.md), [doc/ARCHITECTURE.md](doc/ARCHITECTURE.md) and the research in
[doc/research/](doc/research/TOUCH_MPE_RESEARCH.md).

Needs python3 (3.10 or newer) and PySide6; MIDI goes through the ALSA sequencer (libasound, via
ctypes). No other packages.

## Playing

    ./run.sh                       # or: python3 -m ease_mpe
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
- Velocity is fixed (`--velocity`); there is no pressure yet (most touch panels have none, see the
  research).

The bar at the top holds the settings: scale, tonic, layout (chromatic, or in-key: a column per
scale degree), the row offset in semitones or scale steps, the Y mode, the octave, out-of-scale
cells shown or hidden, snap. Key **S** (or the gear) folds it, **F2** shows the MIDI monitor,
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

The GUI tests run offscreen (the test sets QT_QPA_PLATFORM=offscreen); the ALSA test is skipped
without a sequencer.

## Tools

`tools/touch_probe.py` measures what a touchscreen reports through evdev (rate, pressure, contact
size, jitter); see its `--help`.

## License

GPL-3.0-or-later (COPYING). The run scaffolding, the ALSA client and the QML window are adapted
from the DrivenByMoss controller simulators (drivenbymoss-rust, same author); the musical model
follows ideas of EigenD and MEC (GPL-3), see the research.
