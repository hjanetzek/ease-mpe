# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""``ease-mpe-grid-demo`` (``python3 -m ease_mpe.grid_demo``): a reference client of the remote
grid (doc/CONTROL_SURFACE_PLAN.md), to see and try ``ease-mpe --mode grid`` without norns.

It makes ``surface-demo-<instance>.shm`` in the surface directory, keeps its heartbeat, asks for a
16 x 8 grid (and follows the size the host asks for: 8x8, 16x8, 16x16), and plays a little step
sequencer on it:

- the top rows (all but the last two) are a pattern: a press toggles a step;
- a playhead runs over the columns with a fading trail, so the LEDs change about 30 times a
  second; steps under it flash;
- the last two rows are controls: slower, faster, clear, random, and the intensity (a press on
  the last row's right half sets it);
- held keys light fully.

It writes labels (the rows' names in the first column, the controls), a title (the tempo and the
step) and two groups (the pattern as an outline, the controls as a tinted region), prints the
events it gets, and sleeps in ``Client.wait`` (a futex on the ring) between frames. A new host
(``host_id``) or a lost event (``dropped``) makes it take the host's held keys as they are.
"""

import argparse
import random
import signal
import sys
import time

from . import surface_shm as shm

FPS = 30
ROW_NAMES = ("kick", "snare", "clap", "hat", "open", "tom", "rim", "perc", "bass", "lead", "pad", "fx", "arp",
             "chord", "vox", "noise")
CONTROLS = ("slower", "faster", "clear", "random")
SIZES = ((8, 8), (16, 8), (16, 16))


class Demo:
    def __init__(self, client: shm.Client, size=(16, 8), quiet=False, out=sys.stdout):
        self.c = client
        self.quiet = quiet
        self.out = out
        self.cols, self.rows = size
        self.steps: set[tuple[int, int]] = {(0, 0), (4, 0), (8, 0), (12, 0), (4, 1), (12, 1), (2, 3), (6, 3),
                                            (10, 3), (14, 3)}
        self.held: set[tuple[int, int]] = set()
        self.bpm = 120
        self.intensity = 15
        self.position = 0.0
        self.trail = [0.0] * shm.GRID_COLS
        self.host_id = None
        self.dropped = client.dropped
        self.events = 0
        client.want(grid=size)

    @property
    def pattern_rows(self) -> int:
        return max(1, self.rows - 2)

    def log(self, text: str) -> None:
        if not self.quiet:
            print(text, file=self.out, flush=True)

    # -- events

    def handle(self, ev: shm.Event) -> None:
        self.events += 1
        if ev.kind == shm.EV_RESET:
            self.log("reset: every key up")
            self.held.clear()
            return
        if ev.kind == shm.EV_KEY_MOVE:
            self.log(f"key move {ev.x},{ev.y} touch {ev.touch} fx {ev.fx} fy {ev.fy} z {ev.z}")
            return
        if ev.kind != shm.EV_KEY:
            self.log(f"event kind {ev.kind} {ev.x},{ev.y} value {ev.value}")
            return
        key = (ev.x, ev.y)
        lag_ms = (shm.now_ns() - ev.time_ns) / 1e6
        self.log(f"key {ev.x},{ev.y} {'down' if ev.value else 'up'} touch {ev.touch} ({lag_ms:.2f} ms after the touch)")
        if not ev.value:
            self.held.discard(key)
            return
        self.held.add(key)
        x, y = key
        if y < self.pattern_rows:
            self.steps ^= {key}
        elif y == self.rows - 2:
            if x == 0:
                self.bpm = max(30, self.bpm - 10)
            elif x == 1:
                self.bpm = min(300, self.bpm + 10)
            elif x == 2:
                self.steps.clear()
            elif x == 3:
                self.steps = {(sx, sy) for sx in range(self.cols) for sy in range(self.pattern_rows)
                              if random.random() < 0.25}
        elif y == self.rows - 1 and x >= self.cols // 2:
            span = self.cols - self.cols // 2
            self.intensity = 1 + round((x - self.cols // 2) * 14 / max(1, span - 1))

    def sync_host(self) -> None:
        """A new host: start from its held keys (none: it starts with EV_RESET); a lost event:
        the held block is right."""
        host_id = self.c.host_id
        dropped = self.c.dropped
        if host_id != self.host_id:
            self.host_id = host_id
            self.held.clear()
            if host_id:
                self.log(f"host {self.c.s.header.host_name.decode(errors='replace')} (pid {self.c.s.header.host_pid},"
                         f" id {host_id})")
        if dropped != self.dropped:
            self.dropped = dropped
            held = self.c.read_held()
            if held is not None:
                self.held = set(held[1])
                self.log(f"events lost: {len(self.held)} keys held as the host says")

    def follow_request(self) -> None:
        """The size the host asks for, if it is one this demo draws."""
        h = self.c.s.header
        request = (h.grid_request_cols, h.grid_request_rows)
        if request in SIZES and request != (self.cols, self.rows) and self.c.host_alive():
            self.log(f"size {request[0]}x{request[1]} (the host asks)")
            self.cols, self.rows = request
            self.c.want(grid=request)
            self.steps = {(x, y) for x, y in self.steps if x < self.cols and y < self.pattern_rows}
            self.write_labels()

    # -- drawing

    def advance(self, dt: float) -> None:
        self.position = (self.position + dt * self.bpm / 60 * 4) % self.cols  # sixteenths
        for x in range(shm.GRID_COLS):
            self.trail[x] *= 0.80
        self.trail[int(self.position)] = 1.0

    def levels(self) -> list[list[int]]:
        head = int(self.position)
        out = [[0] * self.cols for _ in range(self.rows)]
        for y in range(self.pattern_rows):
            for x in range(self.cols):
                glow = round(self.trail[x] * 5)
                if (x, y) in self.steps:
                    out[y][x] = 15 if x == head else 8
                else:
                    out[y][x] = glow + (1 if x % 4 == 0 else 0)
        for x in range(min(len(CONTROLS), self.cols)):
            out[self.rows - 2][x] = 6
        half = self.cols // 2
        span = self.cols - half
        for x in range(half, self.cols):
            on = 1 + round((x - half) * 14 / max(1, span - 1)) <= self.intensity
            out[self.rows - 1][x] = 4 + (x - half) * 11 // max(1, span - 1) if on else 1
        for x, y in self.held:
            if x < self.cols and y < self.rows:
                out[y][x] = 15
        return out

    def draw(self) -> None:
        self.c.set_grid(self.levels(), self.cols, self.rows, self.intensity)
        self.c.set_labels(self.cols, self.rows, self.labels(),
                          title=f"demo · {self.bpm} bpm · step {int(self.position) + 1}/{self.cols}",
                          groups=self.groups(), script="grid_demo", script_kind=shm.SCRIPT_OWN)

    def labels(self) -> dict:
        keys = {(0, y): ROW_NAMES[y % len(ROW_NAMES)] for y in range(self.pattern_rows)}
        for x, name in enumerate(CONTROLS[:self.cols]):
            keys[(x, self.rows - 2)] = name
        keys[(self.cols // 2, self.rows - 1)] = "dim"
        keys[(self.cols - 1, self.rows - 1)] = "bright"
        return keys

    def groups(self) -> list:
        return [(0, 0, self.cols - 1, self.pattern_rows - 1, "pattern", shm.GROUP_OUTLINE),
                (0, self.rows - 2, self.cols - 1, self.rows - 1, "controls", shm.GROUP_REGION)]

    def write_labels(self) -> None:
        self.draw()

    # -- the loop

    def run(self, duration: float | None = None, stop=lambda: False) -> None:
        c = self.c
        c.set_state(shm.READY)
        start = last = time.monotonic()
        next_frame = start
        self.draw()
        while not stop() and (duration is None or time.monotonic() - start < duration):
            c.heartbeat()
            self.sync_host()
            wait_ms = max(0, round((next_frame - time.monotonic()) * 1000))
            if c.wait(min(wait_ms, shm.HEARTBEAT_MS)):
                for ev in c.pop_all():
                    self.handle(ev)
                self.draw()  # the pressed key at once, not at the next frame
            now = time.monotonic()
            if now >= next_frame:
                self.follow_request()
                self.advance(now - last)
                last = now
                self.draw()
                next_frame = max(next_frame + 1 / FPS, now)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ease-mpe-grid-demo",
                                description="A remote grid client for ease-mpe --mode grid: a step sequencer with a "
                                            "running playhead, labels and groups (README \"Remote grid\")")
    p.add_argument("--name", default="demo", help="the client's name (surface-NAME-N.shm)")
    p.add_argument("--instance", type=int, default=0, help="the instance N")
    p.add_argument("--size", default="16x8", choices=[f"{c}x{r}" for c, r in SIZES], help="the grid it asks for")
    p.add_argument("--dir", default=None, help="the surface directory (default $EASEMPE_SURFACE_DIR, else "
                                               "$XDG_RUNTIME_DIR/ease-mpe)")
    p.add_argument("--duration", type=float, default=None, help="end after this many seconds")
    p.add_argument("--quiet", action="store_true", help="don't print the events")
    args = p.parse_args(argv)
    cols, rows = (int(v) for v in args.size.split("x"))
    if args.dir:
        import os
        os.makedirs(args.dir, mode=0o700, exist_ok=True)
        path = os.path.join(args.dir, f"surface-{args.name}-{args.instance}.shm")
    else:
        path = shm.surface_path(args.name, args.instance, create=True)
    client = shm.Client.create(path, args.name, args.instance, features=shm.F_GRID | shm.F_LABELS,
                               title=args.name)
    stopping = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.append(1))
    print(f"grid demo: {path} ({cols}x{rows}); run ease-mpe --mode grid", flush=True)
    try:
        Demo(client, (cols, rows), args.quiet).run(args.duration, stop=lambda: bool(stopping))
    finally:
        client.remove()
    return 0


if __name__ == "__main__":
    sys.exit(main())
