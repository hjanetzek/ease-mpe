# ease-mpe

A touchscreen MPE instrument and touch controller for Linux (PySide6/QML): isomorphic grids,
keyboards and drum pads with visual feedback and Erae-like modes, a handpan, two-hand layouts,
the thunder layout (after the Buchla Thunder overlay for the Sensel Morph), a remote
monome-like grid for other programs, with norns' screen, keys, encoders and arc beside it
(norns, sequencers; "Remote grid"), and touch versions of
the controllers DrivenByMoss supports.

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

    meson setup native/build native && ninja -C native/build    # libeasempe.so.2
    meson test -C native/build                                   # the C tests
    meson install -C native/build                                # lib, easempe.h, easempe_surface.h, easempe.pc

It needs libc, pthreads and libjack (pkg-config `jack`; Arch: `jack2` or `pipewire-jack`;
Alpine / Nura: `jack-dev` or `pipewire-jack`; Debian: `libjack-jackd2-dev`); `-Djack=disabled`
builds it without JACK. Python finds it through `EASE_MPE_LIBRARY`, next to the package, in
`native/build/` of the checkout, or installed (`libeasempe.so.2`); without it everything runs in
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
  or contact size where the panel reports one, and a contact value can be played as Z (channel
  pressure, CC74 or a CC) while the finger is down: `--map`, below ("Touch debug and expression
  mapping"). Both are off by default (most touch panels have no usable pressure, see the
  research).

### Drums and handpan

`--mode` (or "Play" in the settings bar) chooses what is played: `keygrid` (above), `drums`,
`handpan` or `hands` (below). On the pad surfaces **the distance from the pad centre** is the expression: 0 at
the centre, 1 at the edge (normalised to an ellipse on oblong pads). It sends CC74 (centre 0,
edge 127; `--pad-timbre-centre/-edge` swap or narrow it, `--pad-curve` bends it: distance **
curve), on the strike and as the finger moves on (per note in MPE mode). Options:
`--pad-velocity distance` (centre loud, edge soft: `--pad-velocity-centre 127`,
`--pad-velocity-edge 40`), `--pad-angle-cc CC` (the angle around the centre, a turn = 0..127),
`--pad-bend radial|vertical|horizontal` with `--pad-bend-range` semitones per pad radius moved
(default off: no bend on pads). A strike sends a ripple from the finger as wide as its distance;
a dashed ellipse around the pad centre shows the distance while the finger stays.

**Expression rings** (all surfaces; "Rings" in the settings bar, `--no-touch-rings` off): around
each finger a ring per dimension its channel sends, its radius the value (0..127; at most two
pad radii, on the keygrid a cell), on a faint circle at the largest: Z (magenta, with the
expression mapping on: "Z", "Z→CC74", "Z→CC2"), CC74 (green, unless Z sends it), the extra CC
(violet: the pads' angle), the bend as an orange arc on that circle from the top (clockwise up;
a half turn is `--pad-bend-range` on the pads, 2 semitones on the keygrid; only while bending),
and at the strike the velocity as a red ring that fades. "Values" (`--no-touch-ring-labels`)
shows or hides the numbers next to the rings. Both are saved with the settings and change
nothing that is played (held notes stay).

**The hit areas are larger than the drawn pads**, so that strikes on the edges aren't lost: a
pad plays within its drawn radii times the hit scale (`--handpan-hit-scale 1.35`,
`--drum-hit-scale 1.25`; 1: only the drawn shape). Where enlarged areas meet, the touch goes to
the pad it is nearest to in that pad's radii (bigger fields reach further; the space between
them is split fairly, as in a weighted Voronoi diagram). The edge's CC74 and velocity come a
fixed margin outside every drawn pad (`--pad-timbre-margin 0.025`, a part of the window's shorter
side: about 3 mm on a 10" screen; 0: at the drawn edge), the same for big and small pads, and
stay there further out; `--pad-curve 1` shapes the way from the centre to there (`e ** curve`:
below 1 the timbre rises early, above 1 late). Both are in the settings bar ("Curve",
"Margin"). The note
stays with the pad the finger landed on while it slides on, also into a neighbour's area.

- **drums**: a grid of pads, `--drum-columns 4 --drum-rows 4`, `--drum-gap 0.08`,
  `--drum-shape rounded|round|square`; the notes from `--drum-base 36` (GM: Kick, Side Stick,
  Snare, Clap, ...) to the right and upwards, or `--drum-notes "36 38 42 46"`. Pads show the GM
  name and the note.
- **handpan**: a dark pan as large as the window's smaller side allows, the ding in the middle
  and the tone fields around it in the handpan's zigzag (the scale goes up alternating left and
  right from the bottom, the field nearest you is the lowest), lower notes bigger, their outer
  edges on one circle near the rim. `--handpan-scale "D Kurd"` (also "D Celtic
  Minor", "D Integral", "D Hijaz", "F Pygmy", "D Amara", "F Equinox", "D Kurd 12" with three
  bottom notes) or your own: `--handpan-scale "D3 | A3 Bb3 C4 D4 E4 F4 G4 A4 | F3 G3"` (the ding
  | 3..12 ring notes from low to high | up to 8 bottom notes, drawn big beside the pan where there
  is room, on an arc close to its rim: left and right, in a portrait window below and above;
  else as an outer ring). `--handpan-transpose N`. `--handpan-slap 39`: the shoulder (the pan
  outside the fields' active areas) plays that note (default: silent). The circle keeps its
  shape in any window; `--handpan-fill` (or "Fill" in the settings bar) stretches it into a
  slight ellipse (up to 1.22:1) to use more of a wide or tall window.

  Where a touch goes on the handpan: into the field whose active area (`--handpan-hit-scale`,
  "Hit" in the settings bar) holds it, the nearest one where areas overlap; else, inside the
  pan, the shoulder's slap if set; else (also just outside the rim, around the bottom notes) the
  nearest field within `--handpan-hit-max 1.8` of its radii (at most the hit scale: off); else
  nothing. `--handpan-show-hit` ("Areas" in the settings bar) outlines the active areas, a hint
  for tuning them (the outline of each field's area reached from its centre).

The scripted touches take `cell=C,R` as the drum pad in column C, row R (0, 0 at the bottom
left), on the handpan `cell=I,0` as field I (0 the ding, then the ring from the lowest), and on
the hands `cell=I,0` as field I = row × 10 + hand × 5 + finger (hand 0 left, 1 right; finger 0
the thumb .. 4 the little finger), fx/fy inside the pad's box.

### Hands

`--mode hands` ("Play: hands") lays out an ergonomic keyboard shaped like two hands: per row a
cluster of five elliptical fields for each hand, where the fingertips of a relaxed hand rest:
index, middle and ring finger on an arc with the middle finger highest, the little finger lower
and a little further out, the thumb lower and further in (towards the other hand). The two hands
are turned towards each other like two relaxed hands on a table (`--hands-rotate 20` degrees:
the right hand anticlockwise, the left clockwise, about the palm; the fingers point to the
middle, the outer fingers rise), and in the highest row the thumbs sit side by side. The left
cluster is the mirror image of the right; each field leans along its finger (away from the
palm), and a faint band joins each hand's fields so the two hands read as hands. The fields
play **in-key notes** of the keygrid's `--scale`, `--tonic` and `--octave` (also microtonal:
17-TET, 19-TET, Bohlen-Pierce; such a field starts its note with the bend to its pitch), named
on the field, the tonic in the keygrid's blue; `--hands-show-degrees` ("Degrees") adds the scale
degree. Rows of hand pairs are stacked from the bottom, in a V: each row below is wider between
the hands (`--hands-row-fan`), so a row's thumbs sit in the space between the lower row's hands
and the turned rows interlock. Everything the pads have works here: the
enlarged hit areas (`--hands-hit-scale 1.35`, "Hit", "Areas"), the distance → CC74 with
`--pad-timbre-margin` and `--pad-curve`, Z (`--map`), the velocity, the bends, the expression
rings. The options, all in the saved settings (and the first ones in the settings bar):

- `--hands-assign` ("Notes"): `consecutive` (default; ascending left to right: the left hand
  from the little finger to the thumb degrees 1–5, the right from the thumb to the little finger
  6–10, a row is 10 consecutive degrees), `mirror` (two piano five-finger positions: left little
  .. thumb 1–5, right thumb .. little 1–5, the left an octave below the right),
  `mirror-symmetric` (each hand from the thumb outwards 1–5, the same fingering plays the same
  degrees; the left an octave lower). `--octave` is the lowest row's degree 1 (the left hand's).
- `--hands-rows 3` ("Rows", 1..4) and `--hands-row-offset octave` ("+"): from row to row an
  `octave` (the scale's period: 7 degrees in major, 5 in a pentatonic, 17 in 17-TET), a `fifth`
  or a `fourth` (the degrees nearest 7 or 5 semitones: 4 / 3 in major, 3 / 2 in a pentatonic, 10
  / 7 in 17-TET), or a number of scale degrees (1..24).
- The geometry (or a calibration, below): `--hands-size 0.15` ("Size": the distance of
  neighbouring fingertips, a part of the window's shorter side; 0.15 is about 18 mm on a 10"
  1280×800 screen), shrunk until all rows fit; `--hands-rotate 20` ("Rotate": the hands turned
  towards each other, -15..60 degrees); `--hands-spread 0.3` ("Gap": the gap between the two
  hands' innermost fields in the highest row, in fingertip distances, 0..6); `--hands-row-fan 2`
  ("Fan": each row below that many fingertip distances wider, 0..3; 0: all rows alike);
  `--hands-arc 1` (the fingertips' curvature: 0 a line, up to 2), `--hands-thumb 1` (the thumb's
  offset, lower and further in: 0.5..2).

On a 1280×800 window the default (three rows) has fields about 74 px across (the upright hands
of the first version: 70 px), four rows about 63 px (53); when the fields get smaller than 44 px
(many rows in a small window) the status line says so.

**Calibration.** "Calibrate" in the settings bar (or `ease-mpe-ctl calibrate [hand=right|left]`)
lays a panel over the surface: put the **little finger, the middle finger and the thumb** of one
hand on the screen, relaxed as when playing, and hold still. With exactly three fingers down a
ring fills over a second while the overlay shows which touch it took for which finger and the hand
it derives (five dashed fields); a finger moving more than 6 mm starts the second over, a fourth
finger waits. Then the hand's size (the fingertips' distance), its turn and the thumb's place
replace "Size", "Rotate" and the thumb, and are saved (`hands_calibration`: the three points in
mm, as a right hand's); "✓ calibrated" and "Reset" show in the bar, "Reset" goes back to the manual
geometry. Nothing plays while the calibration runs; "Cancel" (or 30 s) ends it. Either hand works
("Either hand": the middle finger is the touch with the widest corner, of the other two the
reading turned further inwards is taken; a hand turned outwards by more than about 7 degrees
reads as the other hand, so choose "Right hand" / "Left hand" then, which works at any turn).
The touches are measured in millimetres: from the touch device's resolution with the native
engine (evdev), else from the screen's DPI; so the calibration survives window size changes. A
calibrated hand keeps its size: the rows that don't fit are left out and the status line says how
many fit ("Hands: calibrated, 2 of 3 rows fit"; only a single row too large for the window is
shrunk). With `ease-mpe-ctl calibrate action=cancel|reset|status` and `wait=true` (answer when
it ends) it can be driven over SSH.

### Thunder layout

`--mode thunder` ("Play: thunder" in the settings bar) is a fixed panel of
polygon keys after the Buchla Thunder overlay for the Sensel Morph (itself after Don Buchla's
Thunder MIDI controller): designed for slides, glides and pressure, and so for MPE. The geometry
was measured from the overlay's "Default Note Numbers" picture in the Sensel guide; the panel
keeps its aspect ratio (586:340, letterboxed in the window). No logos or trademarks are drawn.
From the top:

- **Nine function buttons**: ←, →, ↘, ∿, the wide **programmer's bar**, ▶, ■, ●, ⇄. The
  eight buttons send momentary controllers (127 when touched, 0 when released) on the control
  channel: CC 22..29 in that order (`--thunder-button-cc`). The bar sends nothing.
- **The keys 1–9** (5 is the centre column's pentagon S) and the centre column's hexagon H and
  diamond J: CC74 from the distance to the key's centre, as the pads (0 at the centre, 127 at the
  edge and `--pad-timbre-margin` beyond it; `--pad-curve`).
- **The feathers**: the long slanted keys C D E F G and I (left), L M N O P and K (right). A
  feather is a slider: **CC74 0 at its hatched (lower) end, 127 at its far end**, along its centre
  line (clamped beyond the ends). Moving **across** it bends the pitch (`--thunder-feather-bend
  [SEMITONES]`, "Feather bend": semitones for half the feather's width, right of the slide's
  direction up; off by default; `--pad-bend` doesn't apply to the feathers).
- **The hexagons A and B**: XYZ controllers, no notes: X (left to right) and Y (bottom to top)
  over the hexagon and Z (the Z mapping's value, `--map` / `--z-source`; nothing without a Z
  source) as three controllers on the control channel, each sent when it changes; Z goes to 0 when
  the finger lifts. A: CC 16, 17, 18; B: CC 19, 20, 21 (`--thunder-hex-cc "16,17,18,19,20,21"`).

The **control channel** is the MPE master (default channel 1), in channel mode the channel;
`--thunder-cc-channel N` sets another. Nothing is sent without one (no master, nothing playable).
The velocity, Z and the hit areas as on the pads (`--thunder-hit-scale 1.25`, "Hit": the keys'
shapes scaled about their centres, overlaps to the nearest; "Areas" shows them).

**Presets.** Hold the programmer's bar and touch a key 1–9 to select a preset (silently; held
notes end), or choose it in the settings bar ("Preset") or with `--thunder-preset N`. Selecting
one also sets its MIDI mode, unless `--midi-mode` is given; the preset is saved.

| preset | notes | MIDI |
|---|---|---|
| 1 | the overlay's default note numbers (C major) | MPE |
| 2 | C major pentatonic | MPE |
| 3 | D dorian | MPE |
| 4 | C whole tone | MPE |
| 5 | controllers: keys 1–4, 6–9, S, H, J momentary CC 52..62 (in that order), the feathers C D E F G I K L M N O P sliders CC 102..113 (0 at the hatched end) | as it was |
| 6–9 | as 1–4 | channel mode (the channel, default 1) |

Presets 2–4 keep every key's place in the scale: the default notes are C major degrees around
the feather P (60); a preset plays the same degree from P in its scale from its tonic (so P is
C4 or D4, its neighbours the next degrees, and all keys stay distinct). The default notes:

| keys | 1 2 3 4 · S · 6 7 8 9 | C D E F G · I | L M N O P · K | H · J |
|---|---|---|---|---|
| notes | 67 69 71 72 · 43 · 84 83 81 79 | 48 50 52 53 55 · 57 | 67 65 64 62 60 · 69 | 40 · 36 |

The keys show their letter, note number and name; ease-mpe names notes with C4 = 60 (the
overlay's picture uses C3 = 60: the numbers are the same). The presets are text in the saved
settings (`thunder_presets`, nine words such as `"scale=dorian tonic=D mode=mpe transpose=0"`,
mode `mpe`, `channel` or `cc`; through the control socket: `set thunder_presets=...;...`), so
other scales and transpositions can replace the defaults.

### Tunings

In MPE every note has its own channel, so the bend it starts with can put it at any pitch: ease-mpe
plays **any tuning on any MPE synth**, without tuning support in the synth. Two kinds, kept apart:

- **A scale** (`--scale`, "Scale" in the bar) decides *which* pitches the keygrid and the hands
  lay out: its steps per period are the cells (in-key layout) or the hands' fields. Built in, besides
  the 12-tone scales: `17-TET`, `19-TET`, `24-TET` (quarter tones), `31-TET`, `harmonics 8-16`
  (the harmonic series in an octave, 8 degrees) and `Bohlen-Pierce` (13 steps in a tritave). Any
  Scala file is a scale too (`--scale my.scl`, or its name in the tunings directory).
- **A tuning** (`--tuning`, "Tuning" in the bar, on every surface) **retunes the 12 keys**: each
  key keeps its MIDI note (C stays C, the kick stays the kick) and gets the cents of its pitch
  class, the 1/1 on the tuning's root. Only tunings with exactly 12 pitches per period are
  tunings. It applies to the keygrid and the hands with a 12-tone scale (its degrees retuned: C
  major in just intonation), the drums, the handpan and the thunder. With a scale that has its
  own pitches (17-TET, a Scala scale) the tuning is not applied, and the status line says so.

**Scales with more than 12 tones per octave** play best in the in-key layout, a cell per step,
and a row offset in steps: 31-TET with `--layout in-key --scale 31-TET --row-offset 13
--row-unit steps` (13 steps of 31 ≈ a fourth, 18 ≈ a fifth); 24-TET with 10 steps (a fourth);
19-TET with 8; Bohlen-Pierce with 3 or 4. A glide of one cell is one step.

The built-in tunings (`--list-tunings` shows each one's cents from 12-TET):

| tuning | what | E (C root) |
|---|---|---|
| `12-TET` | no retuning (the default) | 0 ¢ |
| `just 5-limit` | 1/1 16/15 9/8 6/5 5/4 4/3 45/32 3/2 8/5 5/3 9/5 15/8 | −13.7 ¢ |
| `pythagorean` | pure fifths 3/2, Eb .. G# | +7.8 ¢ |
| `meantone` | quarter-comma meantone (pure thirds), Eb .. G# | −13.7 ¢ |
| `werckmeister III` | four fifths narrowed by 1/4 Pythagorean comma (1691) | −9.8 ¢ |
| `kirnberger III` | C-G-D-A-E meantone, the rest pure (1779) | −13.7 ¢ |
| `maqam rast` | Rast on the root: E and B keys half-flat (−50 ¢; Eb, Bb stay) | −50 ¢ |
| `maqam bayati` | Bayati on the root (tonic D: Bayati on D): the 2nd half-flat | 0 ¢ |

- **The root** (`--tuning-root NOTE`, "tonic" or a key in the bar): the key of the 1/1. Default
  the surface's tonic: the keygrid's and the hands' `--tonic` (just intonation in D major is
  on D), the handpan's ding, the thunder preset's tonic; the drums use `--tonic`.
- **The concert pitch** `--tuning-reference-hz 415`: A4 in Hz (default 440), every note shifted.
- **The keys keep their notes.** On the keygrid and the hands the note is the tuned pitch rounded
  (a key 50 ¢ off goes to the even neighbour, as Python's and C's rounding), the rest is the
  bend; on the drums, the handpan and the thunder the key's own note stays and the bend carries
  the offset (more than a semitone, from a far root or concert pitch: the whole semitones move
  the note).
- **The bend range** is ±48 semitones on the members (14 bits: 0.59 ¢ a step). The synth must
  use the RPN's range (or be set to 48 by hand), else the tuning is off by a factor.
- **Channel mode** (`--midi-mode channel`): one bend for the channel; the latest note's goes out
  (as its expression), so only that note is in tune; chords are not. The status line says so. A
  tuning needs MPE.
- **Glides** between keygrid cells run from one tuned pitch to the next.
- **"¢"** (`--tuning-cents`) adds the deviation to the cell and pad labels ("E4 −14¢").
- **Scala files** (`.scl`): the description line, the pitch count, the pitches (cents with a
  dot, or ratios `a/b` / `a`), the last the period; `!` comments. `--tuning PATH.scl` (12
  pitches) or `--scale PATH.scl` (any count); or put them in
  `$XDG_DATA_HOME/ease-mpe/tunings/` (`~/.local/share/ease-mpe/tunings/NAME.scl`, offered by
  name). Keyboard mappings (`.kbm`) are not read yet: the root and the concert pitch are the
  two settings above.
- A host gives its own tunings as data (doc/EMBEDDING.md "Tunings"); `ease-mpe-ctl tunings`
  lists them, `ease-mpe-ctl set tuning=pythagorean tuning_root=D4` sets one.

### Glide steps

While a finger slides (the keygrid's glide, the pads' bends `--pad-bend`, the thunder feathers'
bend across), the pitch can **snap to a grid of steps** instead of moving continuously
(`--glide-quantize`, "Glide steps" in the bar; saved; `ease-mpe-ctl set glide_quantize=quarter`):

| mode | steps | from |
|---|---|---|
| `off` | none: continuous (the default) | |
| `semitone`, `quarter`, `sixth` | 12, 24, 36 per octave | the touch-down pitch |
| `edo:N` | N equal steps per octave (1..96: `edo:22`, `edo:31`, `edo:53`) | the touch-down pitch |
| `scale` | the scale's degrees (also 17-TET, Bohlen-Pierce, a Scala scale), tuned as played | the tonic |
| `tuning` | the tuning's 12 pitches (12-TET: semitones) | the tuning's root |
| `tuning:NAME` | any tuning's pitches, e.g. `tuning:shruti 22` (the 22 shrutis), `tuning:file:PATH` | the tuning's root |

The equal grids count from the struck note, so a slide steps through its own subdivisions (a
quarter tone above a just-tuned E is a quarter tone above that E); the scale and the tunings are
absolute. The note always starts as struck; a note off an absolute grid (an out-of-scale cell
with `scale`) goes to the grid on its first move.

- **The magnet** (`--glide-magnet`, 0..1, default 1): 1 hard steps, a fretted feel (the pitch
  jumps at the middle between two steps); lower values snap softly: around each step a dead zone
  (0.2 × (1 − magnet) of the interval each side) passes the slide unchanged, so a small vibrato
  on a step comes through; beyond it the pitch is pulled towards the step and crosses quickly
  in the middle (`u ** (1 / (1 − magnet))`); 0 is continuous.
- **The slew** (`--glide-slew-ms`, 0..50, default 10): a step change moves there in that time
  instead of jumping (no clicks). It runs on the touch events' times (as Z's smoothing): a
  finger that stops within the slew holds the in-between pitch until its next event.
- **With the in-tune band** (the keygrid's `--in-tune`): the band acts first (a resting finger
  plays the cell's note), the steps act on its output; with steps finer than the cells (quarter
  tones on a semitone grid) `--in-tune 0` lets every step through evenly.
- **On the pads** only while a bend is on (`--pad-bend`, `--thunder-feather-bend`); the hands
  and drums without a bend are unchanged. Channel mode steps its one bend the same way.

The bar at the top holds the settings: what is played (and per surface its options), scale, tonic, layout (chromatic, or in-key: a column per
scale degree), the row offset in semitones or scale steps, the Y mode, the octave, the MIDI mode,
out-of-scale cells shown or hidden, snap. On narrow windows its controls wrap into more rows; on
small ones (480×320) it lies over the grid while open. Key **S** (or the gear) folds it, **D** shows the touch debug view, **F2** shows the MIDI monitor,
**F11** toggles fullscreen, **Ctrl+M** sends the MPE configuration again. The mouse plays as one
finger.

### Remote grid

`--mode grid` ("grid" in the bar's "Play") turns the screen into a **monome-like grid of keys
with varibright LEDs for another program**, the *client* (norns, a sequencer, a script): the
client says how many keys it has and what they show (LED levels 0–15, labels, a title, groups),
ease-mpe draws them and sends the client the presses. Nothing goes out as MIDI in this mode.
They talk through a shared memory file (doc/CONTROL_SURFACE_PLAN.md,
`native/include/easempe_surface.h`).

To see it on the desktop without norns, start the demo client, then ease-mpe:

    python3 -m ease_mpe.grid_demo          # or ease-mpe-grid-demo; prints the key events
    ./run.sh --mode grid                   # or ease-mpe --mode grid

The demo is a little step sequencer on 16 × 8 keys: the upper rows toggle steps, a playhead runs
over the columns (the LEDs change about 30 times a second), the lower two rows are controls
(slower, faster, clear, random; the last row's right half sets the intensity), with labels, a
title and two groups. `--size 8x8|16x8|16x16`, `--instance N`, `--quiet`.

- **The client**: a client makes `surface-<name>-<instance>.shm` in `$EASEMPE_SURFACE_DIR`, else
  `$XDG_RUNTIME_DIR/ease-mpe/` (`surface_shm.Client.create` in Python; in C
  `easempe_surface_create` from the header), keeps its heartbeat (every 250 ms), says the size
  it wants, writes its LED and label blocks when they change and takes the key events from the
  ring (sleeping in `wait()` until one comes). `ease_mpe/grid_demo.py` is the reference.
- **Choosing**: ease-mpe scans the directory once a second and claims one client (one host per
  client); the bar shows the clients found (`--grid-client auto`: the first alive; `NAME` any of
  its instances; `NAME-N` exactly one), the client's name, instance and title and the client's
  own title line. While the client is gone (its heartbeat older than 2 s) the grid shows
  "waiting for <client>…"; a restarted client is found again by itself.
- **Sliding** (`--grid-slide`, the bar's "Slide", default on): a finger moving onto another key
  releases the old one and presses the new one, for painting steps and runs. With
  `--no-grid-slide` a finger keeps its key until it lifts, so a rolling finger never steps on;
  this may suit small screens. Several fingers press several keys; two fingers on one key are
  one press (the key goes up with the last one).
- **The size** (`--grid-size auto|8x8|16x8|16x16`, "Size"): auto shows what the client wants;
  another size asks the client for it (norns' 8×8 / 16×8 / 16×16 switch), and the grid shows
  what the client then draws.
- **Labels** (`--grid-labels`, "Labels"): the client's names on the keys, small, where a key is
  at least 36 px; the groups as outlines or tinted regions with their names.

The keys are square and as large as the window allows (letterboxed). A key at level 0 is a faint
pad; the LEDs are a warm white whose brightness follows the level and the client's intensity
(the theme's `gridLed`, `gridCurve`). The options are saved.

#### The whole norns on one screen

A client may offer more than a grid: **a screen, buttons, knobs and an arc** (norns: its 128 × 64
screen, K1–K3, E1–E3 and its virtual arc). `--mode grid` then shows all of it at once, so norns
plays from the touchscreen alone (no zynthian, no hardware): the grid fills the main area, a
strip holds the screen with E1 and K1 left of it and E2 E3 over K2 K3 right of it (norns' own
order), the arc's rings sit in the strip, beside the grid or under it, whatever leaves the grid's
keys the largest (on a 1280 × 800 screen with a 16 × 8 grid: the strip on top, the screen about
390 × 195; a 16 × 16 grid moves it to the left side, with a larger screen; portrait stacks them).
A client with only a grid looks as before.

To run it with norns: start norns separately (norns-ease's headless norns, e.g. its `norns-run`;
it makes `surface-norns-<N>.shm` itself), then

    ease-mpe --mode grid                   # finds norns-0 (or --grid-client norns-1)

The screen is drawn by norns-ease's renderer (`norns_host.display`, from norns-ease's
`linux/python`; put it on `PYTHONPATH` or install it) with norns' own fonts, sharp at any size;
ease-mpe doesn't depend on it, and without it the screen says "norns_host not installed". While
norns is still starting, its screen is dimmed and its buttons and knobs are greyed (they may not
respond yet).

- **Buttons** (K1–K3): a touch presses, the lift releases; several at once (hold K1 and press K2
  with a second finger). A light inside shows the client's level if it has one.
- **Knobs** (E1–E3, endless): **turn by a circular drag** around the knob, one turn of the finger
  one turn of the knob (24 detents a turn, or the client's own). A finger landing in the knob's
  centre drags **vertically** instead (up turns clockwise, the knob's height a quarter turn).
- **Arc rings**: a circular drag on a ring turns it (1024 ticks a turn); a tap in its centre is
  the ring's key; small rings (under 80 px) turn by a vertical drag.
- **Fine**: while a second finger rests on the controls' strip (not on a button) or on the knob
  itself, a knob turns at a quarter of the speed; while one rests on the arc's background or on
  the ring, a ring at an eighth. Nothing is lost between the steps.
- **Screen, Controls, Arc** (in the bar, `--grid-screen`, `--grid-controls`, `--grid-arc`, saved):
  show or hide the parts; a hidden part lets go of what it held. The client still has them
  (norns keeps its arc plugged).

With the native engine on the device the engine writes the grid's keys (as before) and also the
other parts' events, which ease-mpe hands it (doc/NATIVE.md "The remote grid"); a touch outside
the grid comes back from the engine as a sample and is played by the same code as a mouse click.

**Scripted** (automated runs, e.g. a headless norns with `ease-mpe --mode grid --no-alsa
--control PATH` offscreen): the control socket presses the client's keys (`cell`, and `tap` /
`down` / `up` with a cell, the way a finger goes: sliding, the held keys, the native engine),
presses and turns K1–K3, E1–E3 and the rings (`button`, `knob`, `ring`, `ring_key`), and `dump`
has the surface's state (the client, the held keys and buttons, the LED levels and the rings, the
display's frame); `screenshot_display` saves norns' screen as a PNG ("Control socket" below).

## Touch debug and expression mapping

**The debug view** (key **D**, "Debug" in the settings bar, `--touch-debug [overlay|panel]`)
shows what the touchscreen reports per finger over the last seconds (3..20, default 5), one
colour per finger, as scrolling plots: by default the pressure (ABS_MT_PRESSURE), the touch major
and the contact area (major × minor) and Z; "Values" adds the touch minor, width major / minor,
orientation, the position, the pads' distance d and expression e, the position in the keygrid's
cell, Z's level and the outputs (velocity, CC74, channel pressure, pitch bend). Beside each plot:
every finger's current value, the mapped output where a mapping reads it ("51 → Z 104"), for the
raw values the strike's value and the value 300 ms later ("strike 18, 300 ms 51"), and over the
window min, max, 5th / 50th / 95th percentile, with a histogram at the plot's right edge.
Each plot's y axis follows the values in the window (**auto**, with some headroom and a mapping's
input range kept on the plot); its button switches to **fixed** (the range shown then) and
**full** (the device's whole axis, e.g. 0..255² for the Duet's area) and back to auto.

- **Overlay** (default): semi-transparent over the lower half of the playing surface, which stays
  playable. With the evdev reader (`--native-device`) a touch on the overlay's own controls
  reaches the surface as well (evdev sees every touch); edit in the panel to avoid that.
- **Panel** ("Panel"): covers the window, the plots and the mapping editor side by side; the
  surface doesn't play meanwhile.
- Where it comes from: the native engine records every evdev frame into a lock-free ring (also
  the touches it ignores, e.g. while the window isn't active; doc/NATIVE.md "Touch samples");
  without it the Python path records its touches. Qt's touch points carry no contact values on
  Wayland (only the position); on X11 and eglfs Qt's pressure (0..1, as 0..127) and ellipse (in
  pixels) are used.
- **Replay** a recording of `ease-mpe-touch-probe --csv out.csv` (`--touch-debug-replay out.csv`,
  or the path field and "Replay"): its frames play through a silent copy of the instrument with
  the current settings, so ranges and curves can be tuned offline; the positions are normalised
  over the recording's extent.

**The mapping** turns a contact value into an expression: the **velocity** at the strike, and
**Z**, continuous, to channel pressure (MPE's Z), CC74 (instead of Y / the pad distance) or
another CC. Each: a **source** (`pressure`, `size` = touch major, `minor`, `area` = major × minor,
or major² without a minor), an **input range** (the raw values for the output's ends; clamped),
a **curve** (`level ** curve`, as `--pad-curve`: below 1 rises early), an **output range** (it may
be inverted), and for Z a **smoothing** time constant (a low-pass over the events' timestamps, ms)
and "continuous" (off: Z only at the strike). On the source's plot two lines (orange: velocity,
cyan: Z) show the input range; drag them, or type the numbers in the editor ("Mapping"; a
decimal comma works as the point, a number applies on Enter, when the entry is left and a moment
after the typing stops; the curve's −/+ step by 0.1). The editor shows the transfer curve over the
source's plot range (the input range shaded, the fingers' values as dots), and the mapping as a
`--map` spec for the command line. A change applies like any setting: the held notes end.

    --map SOURCE:TARGET[:MIN-MAX][:curve=C][:out=MIN-MAX][:smooth=MS][:strike]

TARGET: `velocity`, `z` (channel pressure; also `pressure`), `timbre` (`cc74`) or `ccN`; SOURCE
`off` switches a mapping off. Examples:

    ./run.sh --native-device auto --map "pressure:z:20-60:curve=0.7:smooth=30"
    ./run.sh --native-device auto --map "size:velocity:6-14" --map "area:cc2:40-160:strike"

(`--velocity-source`, `--velocity-in-min/max` remain.) The settings are saved in the state
(`to_dict`, version 4; older states get the defaults: off). A touch whose source value is unknown
gets the fixed velocity and no Z (on the keygrid Y's CC74 stays).

**Per device:** the Duet's Goodix panel (doc/research/TOUCH_MPE_RESEARCH.md) reports
MT_PRESSURE 0..127 that rises over about 0.3 s after landing (the strike's first frame says
little, the "strike" readout; the value 300 ms later is the finger's) and then **follows the
finger continuously**, smoother and lagging behind the contact area (apparently derived from it). The
contact area (touch major × minor, values about 24..120) reacts at once and gives a solid,
direct measure of how much of the finger touches. Played live (2026-12-21) the user chose area
as Z: `--map "area:z:50-90:curve=1.4:out=0-127:smooth=80"` (saved by the app; for the session
keeper see "Tools"). (An earlier note here said the
pressure freezes after landing; the probe sessions behind it most likely caught only the landing phase.)
Its touch major / minor come in 2 mm steps. The X1 Yoga's Wacom fingers report the position only. Record
a panel with `ease-mpe-touch-probe --csv` (sessions `press`, `flat`, `tap`) and replay it here
to see what is usable.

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
- `--midi-mode channel --channel CH` (`none`: nothing playable, no MIDI): for synths without MPE, plain notes on one channel; the most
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
messages. Without `--dump`, SIGUSR1 writes it to `$XDG_RUNTIME_DIR/ease-mpe-state.json`
(`pkill -USR1 -f ease_mpe`, or `-f bin/ease-mpe`); it never ends the program.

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
    {"cmd": "calibrate", "hand": "auto", "wait": true}  {"cmd": "calibrate", "action": "reset"}

An optional `"req"` is echoed in the response (`"id"` is the touch id).

**On the remote surface** (`--mode grid`; "The whole norns on one screen") the commands address
the client's surface. Indices and keys are **0-based**: `button` 0 is K1 (as EV_BUTTON's x),
`knob` 0 is E1, `ring` 0 the first ring; a key is x 0..cols−1 from the left, y 0..rows−1 from the
top (the client's own coordinates).

    {"cmd": "cell", "x": 3, "y": 4, "ms": 100}      the key 3,4 tapped: down, 100 ms (default 200), up
    {"cmd": "cell", "x": 3, "y": 4, "down": true}   held (until "down": false); optional fx, fy, id
    {"cmd": "tap", "cell": [3, 4]}  {"cmd": "down", "id": 1, "cell": [0, 0]}  {"cmd": "move", "id": 1, "cell": [1, 0]}
    {"cmd": "down", "id": 2, "px": 640, "py": 90}   a point of the view in its pixels (the dump's "layout")
    {"cmd": "button", "index": 1, "ms": 150}        K2 tapped; {"cmd": "button", "index": 0, "down": true} holds K1
    {"cmd": "knob", "index": 2, "steps": 3, "fine": false}   E3 by 3 detents (+ clockwise): one EV_KNOB
    {"cmd": "ring", "index": 0, "ticks": 128, "fine": false}  the first ring by 128 ticks (1024 a turn): one EV_ENC
    {"cmd": "ring_key", "index": 0, "ms": 150}      the ring's key; "down": true / false to hold
    {"cmd": "screenshot_display", "path": "/tmp/norns.png", "scale": 4}   the display's frame, 4 x its size
    {"cmd": "dump"}                                  with "remote_surface" (below)

- **Touches** (`cell`, and `tap` / `down` / `move` / `up` / `glide` with `cell`, `x`/`y` or
  `px`/`py`) go the way a finger goes (`Instrument.touch` → `GridHost.touch`): sliding, two holders
  of a key one press, the held block, and with the native engine the engine writes them. `x`/`y`
  are normalised to the grid's key area (outside 0..1: whatever part is there), `px`/`py` are the
  view's pixels. A `cell` without `id` uses its own touch id (65536 + y × 256 + x), so its down and
  up match. `fx`/`fy`: the point in the key, from its left / top (default 0.5).
- **Buttons, knobs, rings** are pressed and turned without a finger: a button or ring key held
  by the socket counts as one more finger on it (one down for the first holder, one up for the
  last), a knob or ring turn is queued as a drag's turn and sent at once as one event, flagged
  `EV_F_FINE` with `"fine": true` (the value is sent as given). They take the gestures' writer:
  the client's ring, or while the native engine has it, the engine (`easempe_remote_grid_post`).
  The events carry no finger (touch 255). `release_all` lets go of what the socket holds.
- **Errors** say why: `no client (waiting for norns-0…)`, `norns-0 has no knobs`, `the buttons are
  hidden (grid_controls off)`, `no button 3: buttons 0..2 (0-based: K1 is 0)`, `no key 16,0: the
  client's grid is 16x8, x 0..15, y 0..7 (from the top left)`; on another surface `button: the
  remote surface's (--mode grid)`.
- **Latency**: every touch-like reply has `time_ns`, the CLOCK_MONOTONIC time written into its
  event (`up_ns` the release's of a tap or hold): poll `dump` until the LEDs change and compare
  with its `now_ns`, or with the time the client writes its own file.
- **`dump`** has `"remote_surface"`: `status`, `client`, `instance`, `label`, `title`, `state`
  (`STARTING`, `READY`), `features` (`["grid", "arc", ...]`), `offered`, `show`, `writer`
  (`python` or `native`), `grid` (`cols`, `rows`, `intensity`, `seq`, `levels`: rows top first,
  read from the client's block when asked), `held` (`keys` [[x, y]], `buttons`, `ring_keys`,
  `control`: what the socket holds), `touches`, `arc` (`rings`, `levels` [ring][64]),
  `knob_positions`, `ring_positions`, `controls` (the names), `display` (`frame`: the latest,
  `read`: the one shown, `format`, `width`, `height`), `layout` (the view's rects and circles in
  pixels) and `now_ns`. `--dump` and SIGUSR1 write it too.
- **`screenshot_display`** renders the frame shown with norns_host.display (norns' display list;
  the pixel formats scaled) at `scale` (default 4) × the display's size; it needs the window
  (offscreen is fine), not `--no-gui`. Without the window (`--no-gui`) the view is laid out as
  1280 × 800, so `px`/`py` and the parts work there too.

`--control auto` is `$XDG_RUNTIME_DIR/ease-mpe.sock` (`/run/user/UID`); the session keeper and
`ease-mpe-session` pass it, and a second instance runs on without the socket. **Querying a
running instance**, e.g. over SSH on the Duet, with `ease-mpe-ctl` (or `python3 -m ease_mpe.ctl`
from the source tree; `--socket PATH` for another socket):

    ease-mpe-ctl settings                      # the current settings, JSON
    ease-mpe-ctl dump                          # the state (as --dump)
    ease-mpe-ctl set z_curve=1.4 z_smooth=80   # change settings (saved, as from the GUI)
    ease-mpe-ctl tap cell=3,2                  # any command, its fields as KEY=VALUE
    ease-mpe-ctl cell 3 4 --ms 100             # --mode grid: the client's key 3,4 (0-based, from the top left)
    ease-mpe-ctl button 1 --ms 150             # K2 (0-based); --down / --up to hold and let go
    ease-mpe-ctl knob 2 3                      # E3 by 3 detents (--fine)
    ease-mpe-ctl ring 0 128                    # the first ring by 128 ticks; ring_key 0 --down
    ease-mpe-ctl screenshot_display /tmp/norns.png --scale 4
    echo '{"cmd": "settings"}' | socat - UNIX-CONNECT:$XDG_RUNTIME_DIR/ease-mpe.sock

### Saved settings

The app (`ease-mpe`, `python3 -m ease_mpe`) keeps its settings in
`$XDG_CONFIG_HOME/ease-mpe/settings.json` (default `~/.config/ease-mpe/settings.json`; the
versioned state of `Instrument.to_dict()`): loaded at the start, then the options given on the
command line on top for this run (only those given; e.g. `--map` replaces the saved mapping's
fields it names). After every change (the settings bar, the debug view's mapping editor, the
control socket's `set`) the file is written again half a second after the last change, to a
temporary file renamed over the old one. The options of a run are saved only once something is
changed. An unreadable or invalid file is reported and the defaults are used (it is overwritten
at the next change).

    --settings PATH       another file
    --no-save             don't write it (it is still read): tests, scripted runs
    --reset-settings      delete it and start from the defaults (and the options given)

A host embedding the instrument (zynthian, doc/EMBEDDING.md) doesn't use the file: it keeps its
own state through `to_dict` / `from_dict`. The tests set a temporary `XDG_CONFIG_HOME`.

## Tests

    python3 -m unittest discover -s tests -t .
    meson test -C native/build        # the C tests, when the library is built

With the library built, `tests/test_native.py` compares the MIDI of the Python and the native
path byte by byte (scripted touches, a fuzz, evdev replays, the app); without it they are
skipped. The GUI tests run offscreen (the test sets QT_QPA_PLATFORM=offscreen); the ALSA test is skipped
without a usable sequencer; `tests/test_no_qt.py` checks that the core imports with PySide6
blocked. The combined view's display tests draw norns' screen with norns-ease's renderer: put its
`linux/python` on `PYTHONPATH` (`norns_host`); without it those are skipped. The tests need no config and no writable home (they set a temporary
`XDG_CONFIG_HOME`; the app's runs pass their own directories or `--no-save`).

## Tools

`ease-mpe-session` (or `python3 -m ease_mpe.session`) starts ease-mpe in the running graphical
session from another shell (SSH): detached, with the session's Wayland/niri environment, through
niri's spawn, a `systemd-run --user` unit or setsid, logging to a file; `--status` shows which
way gets the touchscreen and realtime priority, `--stop` ends it (doc/NATIVE.md "Starting it
from SSH"):

    ease-mpe-session --jack-connect "Surge XT:midi_in" -- --native-device auto --rotation 90 --fullscreen

With `--native-device` the window must cover the screen: if the compositor didn't make it
fullscreen, the app asks niri (its IPC), else maps the touches through the window or falls back
to Qt's touch input, with a note in the status line (doc/NATIVE.md "Fullscreen"). evdev reads
the touchscreen past the compositor, so the device plays only while the window is active and,
under niri, on the shown workspace (niri's event stream): on another workspace, or with another
window focused, the held notes end and the status line says "Input paused (workspace not
shown)" or the like; `--no-input-gate` turns that off for a kiosk where the app is the only
window (doc/NATIVE.md "The input gate").

To keep it running across session restarts (e.g. zynthian's niri kiosk on the Duet), there is a
user service in `tools/session/`. `ease-mpe-keeper` checks every 3 s: if niri runs and ease-mpe
doesn't, it starts it through niri's spawn (the session's limits and input access) and makes the
window fullscreen when niri opened it smaller:

    install -Dm755 tools/session/ease-mpe-keeper ~/.local/bin/ease-mpe-keeper
    install -Dm644 tools/session/ease-mpe.service ~/.config/systemd/user/ease-mpe.service
    systemctl --user daemon-reload && systemctl --user enable --now ease-mpe

Its default options are `--native-device auto --jack --rotation 90 --fullscreen` (the Duet); other
options go after `ExecStart=…/ease-mpe-keeper` in the unit. It adds `--control auto`, so
`ease-mpe-ctl settings` / `dump` show the running instance's state over SSH. The log is
`/tmp/ease-mpe.log` (`EASE_MPE_LOG`). `systemctl --user stop ease-mpe` stops the keeper, not a
running ease-mpe.

The settings changed in the app are saved and come back at the next start ("Saved settings");
an option in the unit wins at every start. On the Duet, Z from the contact area (the mapping
chosen in the debug view on 2026-12-21) as a fixed part of the unit:

    ExecStart=%h/.local/bin/ease-mpe-keeper --native-device auto --jack --rotation 90 --fullscreen \
        --map "area:z:50-90:curve=1.4:out=0-127:smooth=80"

Without the `--map` the editor's last mapping (saved) is used instead.

`ease-mpe-grid-demo` (or `python3 -m ease_mpe.grid_demo`): a remote grid client for `--mode grid`
("Remote grid").

`ease-mpe-touch-probe` (or `python3 -m ease_mpe.touch_probe`) measures what a touchscreen reports
through evdev (rate, pressure, contact size, jitter); see its `--help`. Its `--csv` recording
plays in the touch debug view (`--touch-debug-replay`).

`examples/embed_minimal.py`: a minimal host embedding the keygrid (doc/EMBEDDING.md);
`examples/zyncore_midi_out.py`: the MIDI output adapter for zynthian's lib_zyncore (a stub).

## License

GPL-3.0-or-later (COPYING). The run scaffolding, the ALSA client and the QML window are adapted
from the DrivenByMoss controller simulators (drivenbymoss-rust, same author); the musical model
follows ideas of EigenD and MEC (GPL-3), see the research.
