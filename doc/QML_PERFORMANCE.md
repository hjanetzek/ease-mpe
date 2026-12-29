# QML performance on a weak GPU (the Lenovo Duet)

How we measured and sped up ease-mpe's PySide6/QML surfaces on the Lenovo Duet (Chromebook
Duet, MediaTek MT8183: Mali-G72 MC3 on Mesa's panfrost, 4x Cortex-A73 + 4x A53), and what we
learned. It is written for anyone with a PySide6/QML UI on that class of device (zynthian's Qt UI
too): the harness takes any QML file.

Measured December 2026: Arch Linux ARM, kernel 7.3.7 (linux-google-kukui), Mesa 26.3.3, Qt and
PySide6 6.12.1, Python 3.14; the compositor cage. Numbers are from that device and stack; another
Mesa or kernel can move them (see Caveats).

## Measuring

### The harness

`tools/bench/render_bench.py` renders QML on the GPU and times each frame's parts. Run it on the
device with the session's Wayland display (cage's), from a copy of the source tree:

```sh
# on the Duet, in a copy of the tree (git archive | ssh ... tar x)
export QT_QPA_PLATFORM=wayland WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/$(id -u)
PYTHONPATH=$PWD python3 tools/bench/render_bench.py keygrid:12x6 thunder remote --frames 400
python3 tools/bench/render_bench.py ... --window                # on screen (see below)
python3 tools/bench/render_bench.py prim:rect prim:rect-radius # one element's cost
python3 tools/bench/render_bench.py --create                   # creation times
python3 tools/bench/render_bench.py keygrid --theme simple=false --grab /tmp/shots
```

Two ways to render:

- **Offscreen (default): no window.** `QQuickRenderControl` renders into an FBO through Qt
  Quick's OpenGL ES backend (`QQuickWindow.setGraphicsApi(OpenGL)`, a `QOpenGLContext` on a
  `QOffscreenSurface`, `QQuickGraphicsDevice.fromOpenGLContext`,
  `QQuickRenderTarget.fromOpenGLTexture`). The Wayland QPA is only used for the EGL context:
  nothing is mapped, so it can run while another app is on the screen. **Don't use
  `QT_QPA_PLATFORM=offscreen`** for GPU numbers: on this stack it has no EGL context (it aborts),
  and where it works it renders in software. The harness prints the GL renderer at the end: it
  must say `Mali-G72 MC3 (Panfrost)`, not llvmpipe. Per frame it reports (ms, median/p95):
  - `touches`: feeding the input (here: Python calls into the instrument per finger);
  - `events`: `app.processEvents()`: the app's timers, Python slots, and every QML binding and
    signal handler that reacts (this is where Python-driven bindings show up);
  - `polish`, `sync` (`QQuickRenderControl.polishItems()`, `sync()`: QML items to scene graph
    nodes, texture uploads, `QQuickPaintedItem.paint()`, Python `updatePaintNode`);
  - `render`: the scene graph renderer recording the GL commands (CPU);
  - `gpu`: `glFinish()` after the frame: the time until the GPU has really finished it (on a
    tiler like the Mali the GPU work is deferred, so `render` alone tells nothing about it);
  - `total`: their sum: it has to stay well under 16.7 ms for 60 Hz.
- **On screen (`--window`):** a fullscreen `QQuickWindow` in the compositor (cage shows the newest
  window fullscreen, at the panel's 1200x1920), the basic render loop (all on the GUI thread, as
  in a PySide app with `QSG_RENDER_LOOP=basic`), rendering continuously (`update()` at every
  `frameSwapped`) with the fingers moving once per frame. It reports `sync`, `swap` (from the
  end of sync to `frameSwapped`: render, the GPU's submission and the wait for the display) and
  the intervals between swaps: `missed` counts intervals over 1.5 refreshes. This is the number
  the user feels. (Only one app can be fullscreen in cage: run it when the screen may be taken.)

`QSG_INFO=1` prints the backend and the GL renderer; `QSG_RENDER_TIMING=1` prints Qt's own
per-frame sync/render times; `QSG_VISUALIZE=batches` colours each batch (use `--grab DIR` to save
a frame: every distinct colour is one draw call). `QSG_RENDERER_DEBUG=render` (the batch list)
prints nothing with Arch's release Qt build; `QSG_VISUALIZE` works.

### Realistic changes per frame

A static scene costs nothing after the first frame: measure what changes while playing. The
harness paces itself at 60 Hz (so the app's 16 ms timers fire as in the app), and per frame:

- three fingers circle on the surface (`touchMove` into the real bridge), each lifted and struck
  again every 40 frames (cells and pads light and go out, strike ripples and velocity flashes
  start, the expression rings change size and their labels' text);
- for the remote surface, a fake client (another process in reality, so not timed) publishes at
  30 Hz a new screen frame, a moving LED pattern and four changing arc rings.

The bridge, the instrument and the QML are the real ones. Measure your own screen the same way:
drive it through the same objects the real app drives, with the update rates the real app has.

### Your own QML (zynthian's screens)

`qml:PATH` loads any QML file whose root is an `Item` (wrap a `Window`'s content in an `Item`).
`--import DIR` adds import paths; `--driver FILE.py` sets up the context and changes it:

```python
# my_driver.py: all three optional
backend = None

def setup(engine, size):          # before the QML loads (size: the scene's QSize)
    global backend
    from my_app.backend import Backend
    backend = Backend(fake=True)
    engine.rootContext().setContextProperty("zyn", backend)

def step(frame):                  # every frame (timed as "touches"): what play changes
    backend.set_meter(frame % 100 / 100)

def stop():
    backend.close()
```

```sh
python3 tools/bench/render_bench.py qml:zynqt/qml/Main.qml --import zynqt/qml \
    --driver my_driver.py --frames 400 [--window] [--grab /tmp/shots]
```

A root property `frame` (int), if the root has one, is set every frame (an easy driver for
synthetic tests). Compare variants by changing the QML (or properties the driver sets) and
running again; take medians of a few hundred frames and look at p95 for spikes.

### Reading the numbers

- `gpu` is mostly fill rate here: clearing and drawing 1280x800 once costs ~2.8 ms on the
  Mali-G72 (the `prim:rect` scene: 128 opaque rectangles over a background: two full layers).
  Every full-screen layer of overdraw (a background item under an opaque one, a translucent
  overlay) adds about 1-1.5 ms.
- `render` is the scene graph's CPU work: it grows with the number of nodes that changed
  (geometry re-uploaded) and the number of batches.
- `events` is your app's CPU work (Python and QML bindings) and often the largest part.
- A p95 far above the median is a spike: a cached layer re-rendered, a texture rebuilt, a
  burst of object creation; on screen it is a missed frame.
- Offscreen medians are comparable between variants on one device; the on-screen `missed`
  count is what to quote to users.

## What things cost on the Mali-G72 (panfrost)

`prim:NAME`: one element 128 times (16x8 over 1280x800), its colour changing every frame (so its
geometry is re-uploaded every frame: the worst case), offscreen, ms median:

| element | render (CPU) | gpu | |
|---|---|---|---|
| `Rectangle` | 0.68 | 2.76 | the reference |
| `Rectangle` + `border` | 0.79 | 2.88 | a border on a square rectangle is cheap |
| `Rectangle` + `radius: 10` | 2.04 | 3.72 | a rounded rectangle is antialiased by default |
| `Rectangle` + `radius` + `antialiasing: false` | 1.03 | 2.94 | half the CPU, almost no GPU extra |
| `Rectangle` + `radius` + `border` | 3.66 | 4.11 | the most expensive rectangle |
| `Rectangle` + `antialiasing: true` (square) | 1.54 | 4.80 | vertex AA: blended, more vertices |
| circle (`radius: width/2`) + border, ~70 px | 7.04 | 3.83 | segments grow with the radius |
| the same, `antialiasing: false` | 2.76 | 3.50 | |
| circle + border, 30 px | 3.93 | 3.22 | |
| `Rectangle` + vertical `Gradient` | 0.68 | 3.04 | cheap |
| `Text` (static) | 0.81 | 3.14 | distance-field glyphs batch well |
| `Text` with `style: Text.Outline` | 2.43 | 3.75 | outlined text: 3x the CPU |
| `Text` whose text changes every frame | 1.37 | 2.94 | + 1.1 ms sync (layout, glyphs) |
| `Shape` (GeometryRenderer, filled circle + stroke) | 6.37 | 4.00 | ~0.05 ms CPU per Shape and frame |
| `Shape` (CurveRenderer) | 6.40 | 6.31 | heavier on the GPU (fragment shader curves) |
| `layer.enabled: true` | 22.08 | 2.03 | 0.17 ms per layer and frame (a render pass each) |
| `clip: true` | 4.10 | 3.68 | breaks batching (scissor/stencil per item) |
| `opacity` changing | 1.84 | 3.46 | |

Takeaways: on this device the CPU side of the scene graph (`render`, `sync`) is as much a limit
as the GPU. Antialiasing (a radius implies it, `antialiasing: true` asks for it) is the most
common avoidable cost: it doubles vertices and moves the item into the blended pass. Shapes and
layers are expensive per item and per frame they change; cheap when static (their geometry or
texture is kept).

### Batching

The scene graph merges items with the same material into one draw call, opaque ones front to
back, blended ones in paint order. With `QSG_VISUALIZE=batches` the keygrid in its simple look
(square, not antialiased) is one batch for all cells and the background, and a handful for the
labels (one per text colour); the rounded, antialiased look puts the cells into the blended pass,
where paint order must be kept, and the labels between them split into one batch per label.
What breaks batching: `clip: true`, `layer.enabled`, different materials interleaved in paint
order (rounded/antialiased items, gradients, images, text, Shapes between each other), opacity
changes on parents, and items whose geometry changes every frame (they are re-uploaded, not
merged).

### Textures vs many items

The remote grid's LEDs are one texture (`GridLevels`, a QQuickItem with a
`QSGSimpleTextureNode`: a texel per key, scaled with nearest filtering) instead of 128
Rectangles: an LED change costs one small texture upload. A static mask over it (the gaps) is
cheap either as plain Rectangles (one batch) or as a cached layer. A texture is the right tool
when many cells change at once (LED walls, meters, waveforms); many plain Rectangles are fine
when few change per frame.

`QQuickPaintedItem` (QPainter into an image, uploaded) costs CPU at every repaint, in `sync`, on
the GUI thread (basic loop). Our arc ring stroked 64 arcs with a thick pen: 2.3 ms per ring
(antialiased or not: 2.15 ms); filling 64 precomputed polygons instead: 0.6 ms. Precompute
geometry per size, fill instead of stroke, and repaint only when the item's own data changed.

### Python / PySide costs

- **Bindings to Python properties:** every read of a `QVariantList`/`QVariantMap` property from
  QML converts the whole Python structure. Read such a property once into a `var` property and
  let the rest bind to that (`readonly property var pads: engine.pads`).
- **Signals per frame:** one `revisionChanged` per 16 ms tick re-evaluates every binding that
  depends on it. In ease-mpe the touch markers' bindings (10 marker slots, a ring set and labels
  per touch) were 2.4 ms of the 3 ms `events` per frame on the keygrid (markers off: 0.57 ms).
  Hidden items still evaluate their bindings: gate them (`info: shown ? touch : null`), and don't
  build text for an invisible `Text` (`text: visible ? ... : ""`).
- **Separate revisions:** bind what changes rarely (a cell lit) to a revision bumped only then
  (`litRevision`), not to the per-frame one; then a moving finger doesn't touch the 72 cells.
- **`QVariantList` rebuilt per tick:** the touches list (a dict per touch) is converted at every
  tick; keep such per-frame lists small and flat.
- **Timers:** a 16 ms Python timer beats against the 60 Hz display (16.67 ms): updates land
  unevenly. Drive per-frame work from the window (`frameSwapped`/`afterAnimating`) where it
  matters.
- **Creation cost and Loaders:** creating a QML surface costs tens to hundreds of ms on the Duet,
  and a hidden one keeps reacting to every signal. `Loader { active: shown }` for alternative
  views, overlays and debug panels: EaseView created all of its surfaces and overlays (the
  keygrid and the hidden pads, remote surface, touch debug view); now only the mode's.
- **Python rendering on the GUI thread** (QPainter in `paint()`/`updatePaintNode`) adds to
  `sync`; the remote screen's renderer (another package's, QPainter in Python) takes 2.6 ms at
  430x215 px and 7.5 ms at 1180x590 per client frame.

## What we changed in ease-mpe, before and after

`EaseTheme.simple` (default `true`): square cells and keys (`cellRadius`, `gridKeyRadius` 0), no
border on held cells and pads, no antialiased circles, no gradients on the pads, no colour fades,
the pads' cached layer not multisampled, the remote grid's mask as plain bars instead of a
multisampled Shape layer, the pads' distance markers solid lines on the GeometryRenderer instead
of dashed on the CurveRenderer. `simple: false` gives the earlier, rich look. Labels keep their
outlines (they must read over any LED level). Besides: the hidden expression rings' bindings
gated, the arc rings filled as polygons and repainted only when their own LEDs change, and
EaseView's lazy loading.

### Offscreen, 1280x800, ms median / p95 of the frame total (events + polish + sync + render + gpu)

| scene | before (0.9.0) | after, simple (default) | after, `simple: false` |
|---|---|---|---|
| keygrid 8x4 | 13.5 / 16.9 | 8.9 / 10.9 | 12.1 / 14.2 |
| keygrid 12x6 | 16.2 / 19.9 | 9.5 / 12.0 | 14.6 / 17.1 |
| keygrid 16x8 | 19.6 / 23.6 | 9.9 / 13.2 | 17.8 / 20.9 |
| drums | 11.9 / 32.9 | 9.0 / 13.5 | 11.2 / 30.2 |
| handpan | 12.0 / 32.2 | 9.2 / 14.5 | 10.4 / 29.8 |
| hands | 12.3 / 36.7 | 9.3 / 16.1 | 10.5 / 34.4 |
| thunder | 12.6 / 37.0 | 9.7 / 18.6 | 10.7 / 35.7 |
| remote (16x8, labels, screen, 4 rings) | 25.1 / 28.2 | 13.1 / 18.4 | 18.7 / 22.0 |

The keygrid's parts at 16x8: render 7.98 -> 2.29 ms, gpu 5.82 -> 3.38 ms, events 4.44 -> 2.93 ms
(the hidden pads no longer follow the touches). The pads' p95: their cached layer re-rendered
when a pad lights took ~20 ms of GPU with 4x multisampling, ~5-7 ms without (without any layer the
median rose instead: thunder 9.8 -> 17.9 ms, so the layer stays, plain). The remote: sync 13.2 ->
3.6 ms (the rings), render 4.0 -> 3.4, gpu 5.1 -> 4.0 (no multisampled mask).

### On screen (cage, 1200x1920, continuous rendering, 600 frames): missed frames

| scene | before | after, simple | after, `simple: false` |
|---|---|---|---|
| keygrid 8x4 / 12x6 / 16x8 | 0 / 0 / 4 | 0 / 0 / 0 | 0 / 0 / 1 |
| drums | 47 | 0 | 42 |
| handpan | 40 | 1 | 42 |
| hands | 58 | 1 | 50 |
| thunder | 66 | 0 | 54 |
| remote | 299 (30 fps) | 114 | 224 |

The keygrid's sync + swap per frame on screen: 6.6 -> 3.2 ms (12x6), 9.0 -> 3.4 ms (16x8).

### Creation (EaseView in each mode, offscreen; ms median of 5: create / first frame)

| mode | before | after |
|---|---|---|
| keygrid | 256 / 75 | 145 / 22 |
| drums | 298 / 147 | 151 / 68 |
| handpan | 289 / 127 | 131 / 45 |
| hands | 346 / 226 | 192 / 145 |
| thunder | 352 / 224 | 200 / 143 |
| grid (remote) | 264 / 143 | 86 / 62 |

Before, every mode also created the other surfaces (hidden) and the hidden touch debug view;
now EaseView creates only the mode's surface, the touch debug view while it is shown and the
hands' calibration while it runs.

## Checklist for a QML screen on a weak GPU

1. Measure on the device, on the GPU (not `offscreen`, not llvmpipe), with realistic changes per
   frame; look at median and p95, offscreen for the parts and on screen for missed frames.
2. Square corners by default; if you need round ones, `antialiasing: false` on Rectangles with a
   radius (and on circles: rings, markers).
3. No `border` on rounded rectangles; mark states by colour.
4. No `antialiasing: true`, no `layer.samples`, no `clip: true` unless measured to be worth it.
5. Shapes only where nothing else draws it; static when possible; GeometryRenderer; no dashes on
   shapes that change every frame.
6. Layers only to cache something expensive and rarely changing (and without multisampling); a
   layer re-renders completely when anything inside changes: keep animations out of it.
7. No colour/opacity animations on many items; no animations inside cached layers.
8. Text: static labels are cheap; outlined text and text changing every frame are not.
9. Many cells changing at once: one texture instead of many items.
10. `Loader` for everything not shown: alternative views, overlays, debug panels, dialogs.
11. Python: read list/map properties once; bump separate revisions for rare and per-frame
    changes; gate bindings of hidden items; keep per-frame signals few; no QPainter work per frame
    on the GUI thread if it can be cached.
12. Keep the rich look behind one switch (a theme property) so a desktop can have it.

## Caveats and what we couldn't measure

- One device, one stack (kernel 7.3.7, Mesa 26.3.3, Qt 6.12.1). panfrost's performance changes
  between Mesa releases (AFBC, tiling); Mesa warned "Tile size is smaller than AFBC superblock"
  for the on-screen window.
- The on-screen runs use the panel's portrait 1200x1920 (the bare cage had no rotation), more
  pixels than the 1280x800 offscreen runs; zynthian's kiosk is landscape.
- The on-screen `swap` includes the wait for the display, so it is not a render time; `missed`
  is the measure there.
- Touches came through Python (the instrument's Python path); with the native engine (evdev) the
  `touches` part moves off the GUI thread.
- The remote surface's remaining cost is the client's screen rendered by norns-ease's Python
  renderer (not in ease-mpe) and the arc rings' QPainter at 30 Hz; zynthian's own UI and its
  load (audio, other clients) were not running during the final numbers (the session was a bare
  cage); earlier runs with zynthian running were within about 1 ms.
- `QSG_RENDERER_DEBUG` output is not available in the release Qt build; batches were judged with
  `QSG_VISUALIZE=batches`.
