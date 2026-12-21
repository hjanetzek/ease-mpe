# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The touch debug view's model (Qt-free; qt_debug.py shows it): the touch samples
(``Instrument.read_samples``: the raw contact values of every event and the expression they gave)
as time series per finger over a window of seconds, the statistics of each value over the window
(min, max, percentiles, a histogram, the strike's and the settled value), and the replay of a
recording of ``ease-mpe-touch-probe --csv`` through a silent copy of the instrument, so the ranges
can be tuned offline (README "Touch debug and expression mapping").

The values (``VALUES``): the raw ones from the device (pressure, touch major / minor, their
product the area, width major / minor, orientation, the position), the derived ones (the pads'
distance d and the expression's distance e, the position in the keygrid's cell, Z's smoothed
level) and the outputs (velocity, CC74, channel pressure, Z, pitch bend). The mapping sources
(expression.py) are raw values: ``SOURCE_VALUES``.
"""

import csv
import math
import time
from collections import deque
from dataclasses import dataclass

from . import expression as ex
from .output import NullOut
from .touch import DOWN, MOVE, UP, TouchEvent

WINDOW_S = 5.0
SETTLE_MS = 300
"""The "settled" readout: the value this long after the strike (the Duet's MT_PRESSURE rises
over about 0.3 s after landing, then follows the finger, smoother than the area;
doc/research/TOUCH_MPE_RESEARCH.md, the 2026-12-21 note)."""
HIST_BINS = 24
PALETTE = ("#f2c14e", "#4ec2f2", "#f28c4e", "#7ee081", "#d38cf2", "#f25e7a", "#4ef2c3", "#c8d14e", "#8c9cf2",
           "#f2a3d0")


@dataclass(frozen=True)
class Value:
    key: str
    label: str
    group: str
    """"raw", "derived" or "output"."""
    lo: float
    hi: float
    """The plot's default range (widened by the device's ranges and the data)."""
    unit: str = ""


VALUES = {v.key: v for v in (
    Value("pressure", "Pressure", "raw", 0, 127),
    Value("touch_major", "Touch major", "raw", 0, 64),
    Value("touch_minor", "Touch minor", "raw", 0, 64),
    Value("area", "Area (major × minor)", "raw", 0, 1024),
    Value("width_major", "Width major", "raw", 0, 64),
    Value("width_minor", "Width minor", "raw", 0, 64),
    Value("orientation", "Orientation", "raw", -64, 64),
    Value("x", "X (grid)", "raw", 0, 1),
    Value("y", "Y (grid)", "raw", 0, 1),
    Value("distance", "Pad distance d", "derived", 0, 1.5),
    Value("expression", "Pad expression e", "derived", 0, 1),
    Value("cell_x", "X in the cell", "derived", 0, 1),
    Value("cell_y", "Y in the cell", "derived", 0, 1),
    Value("z_level", "Z level", "derived", 0, 1),
    Value("velocity", "Velocity", "output", 0, 127),
    Value("timbre", "CC74", "output", 0, 127),
    Value("channel_pressure", "Channel pressure", "output", 0, 127),
    Value("z", "Z out", "output", 0, 127),
    Value("bend", "Pitch bend", "output", 0, 16383),
)}
SCALE_AUTO = "auto"
SCALE_FIXED = "fixed"
SCALE_FULL = "full"
SCALES = (SCALE_AUTO, SCALE_FIXED, SCALE_FULL)
"""A plot's y scale: ``auto`` follows the values in the window (with some headroom), ``fixed``
holds the range it had when fixed, ``full`` is the value's whole range (the device's axis, e.g.
0..255² for the Duet's area). Each keeps a mapping's input range on the plot (its handles)."""
SOURCE_VALUES = {"pressure": "pressure", "size": "touch_major", "minor": "touch_minor", "area": "area"}
"""The mapping sources (settings.velocity_source / z_source) and the values they read."""
DEFAULT_SELECTION = ("pressure", "touch_major", "area", "z")


def value_of(key: str, sample: dict, columns: int = 1, rows: int = 1):
    """A value of a sample (None: unknown)."""
    if key == "area":
        return ex.raw_value("area", None, sample.get("touch_major"), sample.get("touch_minor"))
    if key in ("cell_x", "cell_y"):
        if sample.get("pad", -1) >= 0 or sample.get("col", -1) < 0 or sample.get("x") is None:
            return None
        if key == "cell_x":
            return sample["x"] * columns - sample["col"]
        return (1 - sample["y"]) * rows - sample["row"]
    return sample.get(key)


def nice_ceil(value: float) -> float:
    """The next of 1, 2, 2.5, 5 times a power of ten at or above value (at least 1)."""
    if value <= 1:
        return 1.0
    power = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        if step * power >= value:
            return float(step * power)
    return float(10 * power)


def nice_step(value: float) -> float:
    """The next of 1, 2, 2.5, 5 times a power of ten at or above value (value > 0)."""
    if not value > 0:
        return 1.0
    power = 10.0 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        if step * power >= value * (1 - 1e-9):
            return step * power
    return 10 * power


def auto_range(lo: float, hi: float, bounds: tuple[float, float] | None = None, headroom: float = 0.1,
               ticks: int = 5) -> tuple[float, float]:
    """A plot range around the values lo..hi: ``headroom`` of the span added at both ends, rounded
    out to a nice step (about ``ticks`` steps over the span), kept inside ``bounds`` (the value's
    full range, which holds lo..hi)."""
    span = hi - lo
    if span <= 0:
        span = max(abs(hi) * 0.2, 1e-6 if bounds is None else (bounds[1] - bounds[0]) * 0.02, 1e-6)
    pad = span * headroom
    step = nice_step((span + 2 * pad) / ticks)
    a = math.floor((lo - pad) / step + 1e-9) * step
    b = math.ceil((hi + pad) / step - 1e-9) * step
    if bounds is not None:
        a, b = max(a, min(bounds[0], lo)), min(b, max(bounds[1], hi))
    if b <= a:
        b = a + step
    return float(a), float(b)


def percentile(ordered: list, p: float):
    """The p-th percentile (0..100) of sorted values, interpolated."""
    if not ordered:
        return None
    k = (len(ordered) - 1) * p / 100
    lo = math.floor(k)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


class Trace:
    """One finger (touch id) in the window: its samples, their times and every value's column
    (computed once, when the sample comes; None where unknown)."""

    def __init__(self, touch_id: int, colour: str, start: int):
        self.id = touch_id
        self.colour = colour
        self.start = start
        self.end: int | None = None
        self.samples: deque[dict] = deque()
        self.times: deque[int] = deque()
        self.columns: dict[str, deque] = {key: deque() for key in VALUES}
        self.dropped = 0
        """Samples dropped from the front (pruned): a sample's index for good is dropped + its
        index here."""

    @property
    def last(self) -> dict | None:
        return self.samples[-1] if self.samples else None

    def append(self, sample: dict, columns: int, rows: int) -> None:
        self.samples.append(sample)
        self.times.append(sample["time"])
        for key, column in self.columns.items():
            column.append(value_of(key, sample, columns, rows))

    def drop_front(self) -> None:
        self.samples.popleft()
        self.times.popleft()
        for column in self.columns.values():
            column.popleft()
        self.dropped += 1


class TouchHistory:
    """The samples of the last ``window`` seconds, per finger."""

    def __init__(self, window: float = WINDOW_S, columns: int = 1, rows: int = 1):
        self.window = window
        self.columns = columns
        self.rows = rows
        self.traces: dict[int, Trace] = {}
        self.ended: list[Trace] = []
        self._colour = 0
        self.count = 0
        """Samples taken in all (a change counter for the view)."""

    def clear(self) -> None:
        self.traces.clear()
        self.ended.clear()

    def add(self, samples) -> int:
        """Take samples (oldest first); returns how many."""
        n = 0
        for s in samples:
            if s.get("time") is None:
                continue
            trace = self.traces.get(s["id"])
            if trace is None or s["kind"] == DOWN:
                if trace is not None:
                    trace.end = s["time"]
                    self.ended.append(trace)
                trace = Trace(s["id"], PALETTE[self._colour % len(PALETTE)], s["time"])
                self._colour += 1
                self.traces[s["id"]] = trace
            trace.append(s, self.columns, self.rows)
            if s["kind"] in (UP, "cancel"):
                trace.end = s["time"]
                self.ended.append(self.traces.pop(s["id"]))
            n += 1
        self.count += n
        return n

    def all_traces(self) -> list[Trace]:
        return self.ended + list(self.traces.values())

    def prune(self, now_us: int) -> None:
        """Drop what is older than the window: a lifted finger whose lift is, a held one's samples
        but its last (a finger held still sends nothing; one silent for a minute lost its lift)."""
        limit = now_us - int(self.window * 1e6)
        self.ended = [t for t in self.ended if t.end is not None and t.end >= limit]
        for trace in self.all_traces():
            while len(trace.times) > 1 and trace.times[1] < limit:
                trace.drop_front()
        for tid, trace in list(self.traces.items()):
            if trace.last is None or trace.last["time"] < limit - 60_000_000:
                del self.traces[tid]

    @property
    def active(self) -> list[Trace]:
        return list(self.traces.values())

    def value(self, key: str, sample: dict):
        return value_of(key, sample, self.columns, self.rows)

    def series(self, key: str, now_us: int) -> list[tuple[str, list[tuple[float, float]], bool]]:
        """Per finger (colour, [(seconds before now (negative), value)], held): a held finger's
        last value runs on to now (the panel sends nothing while it doesn't change)."""
        out = []
        for trace in self.all_traces():
            points = [((t - now_us) / 1e6, float(v)) for t, v in zip(trace.times, trace.columns[key])
                      if v is not None]
            held = trace.end is None
            if held and points:
                points.append((0.0, points[-1][1]))
            if points:
                out.append((trace.colour, points, held))
        return out

    def values(self, key: str) -> list[float]:
        return [v for trace in self.all_traces() for v in trace.columns[key] if v is not None]

    def stats(self, key: str, lo: float, hi: float, bins: int = HIST_BINS) -> dict:
        """Over the window: n, min, max, p5, p50, p95 and a histogram over [lo, hi] (counts
        normalised to the fullest bin)."""
        values = sorted(self.values(key))
        hist = [0.0] * bins
        if not values:
            return {"n": 0, "min": None, "max": None, "p5": None, "p50": None, "p95": None, "hist": hist}
        span = (hi - lo) or 1.0
        for v in values:
            i = int((v - lo) / span * bins)
            hist[max(0, min(bins - 1, i))] += 1
        top = max(hist)
        return {"n": len(values), "min": values[0], "max": values[-1], "p5": percentile(values, 5),
                "p50": percentile(values, 50), "p95": percentile(values, 95), "hist": [h / top for h in hist]}

    def strike(self, trace: Trace, key: str, settle_ms: float = SETTLE_MS):
        """(the value at the strike, the value settle_ms after it) of a finger (None unknown)."""
        if not trace.samples or trace.samples[0]["kind"] != DOWN:
            return None, None
        first = settled = None
        t0 = trace.start
        for t, v in zip(trace.times, trace.columns[key]):
            if v is None:
                continue
            if first is None:
                first = v
            if t - t0 <= settle_ms * 1000 or settled is None:
                settled = v
            if t - t0 > settle_ms * 1000:
                break
        return first, settled


# ---- The replay of a probe recording ---------------------------------------------------------

PROBE_FIELDS = ("x", "y", "pressure", "touch_major", "touch_minor", "width_major", "width_minor", "orientation")


class ProbeError(ValueError):
    pass


def load_probe_csv(path: str) -> list[dict]:
    """The frames of ``ease-mpe-touch-probe --csv`` (time,slot,tracking_id,x,y,pressure,
    touch_major,touch_minor,width_major,width_minor,orientation; empty: not reported), as dicts
    with ints (None for empty fields), sorted by time."""
    rows = []
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        missing = {"time", "slot", "tracking_id", "x", "y"} - set(reader.fieldnames or ())
        if missing:
            raise ProbeError(f"{path}: not a touch probe CSV (missing {', '.join(sorted(missing))})")
        for line in reader:
            try:
                row = {"time": float(line["time"]), "slot": int(line["slot"]), "tracking_id": int(line["tracking_id"])}
                for name in PROBE_FIELDS:
                    text = (line.get(name) or "").strip()
                    row[name] = int(text) if text else None
            except ValueError as ex_:
                raise ProbeError(f"{path}:{reader.line_num}: {ex_}") from None
            rows.append(row)
    rows.sort(key=lambda r: r["time"])
    return rows


def probe_events(rows: list[dict], gap_s: float = 0.01) -> list[tuple[float, str, dict]]:
    """The touches of probe frames as (seconds from the first frame, kind, row): a contact is a
    slot's tracking id; it lifts one frame gap after its last frame (the probe writes no lift)."""
    if not rows:
        return []
    t0 = rows[0]["time"]
    last: dict[tuple[int, int], dict] = {}
    current: dict[int, tuple[int, int]] = {}
    events: list[tuple[float, str, dict]] = []
    for row in rows:
        key = (row["slot"], row["tracking_id"])
        old = current.get(row["slot"])
        if old is not None and old != key:  # the slot's next contact: the old one lifted
            events.append((last[old]["time"] - t0 + gap_s, UP, last[old]))
        events.append((row["time"] - t0, MOVE if old == key else DOWN, row))
        current[row["slot"]] = key
        last[key] = row
    for key in current.values():
        events.append((last[key]["time"] - t0 + gap_s, UP, last[key]))
    events.sort(key=lambda e: (e[0], e[1] != UP))
    return events


class ProbeReplay:
    """Plays a probe recording through a silent copy of the instrument's settings (the Python
    path), giving samples as the live ones: the raw values, the mapped outputs. Positions are the
    recording's normalised over its own extent (``x_range`` / ``y_range`` override)."""

    ID_BASE = 1_000_000

    def __init__(self, rows: list[dict], settings, aspect: float = 1.0, x_range=None, y_range=None,
                 name: str = ""):
        from .instrument import Instrument
        self.name = name
        self.events = probe_events(rows)
        xs = [r["x"] for r in rows if r["x"] is not None] or [0, 1]
        ys = [r["y"] for r in rows if r["y"] is not None] or [0, 1]
        self.x_range = x_range or (min(xs), max(xs))
        self.y_range = y_range or (min(ys), max(ys))
        self.duration = self.events[-1][0] if self.events else 0.0
        self.instrument = Instrument(NullOut(), settings)
        self.instrument.set_aspect(aspect)
        self.instrument.set_sampling(True)
        self.index = 0
        self.start_us: int | None = None
        self.playing = False

    def follow(self, settings, aspect: float) -> None:
        """The live instrument's settings changed: the copy follows (its touches end)."""
        if settings != self.instrument.settings:
            self.instrument.apply_settings(**settings.as_dict())
        self.instrument.set_aspect(aspect)

    def start(self, now_us: int | None = None) -> None:
        self.instrument.release_all()
        self.instrument.read_samples()
        self.index = 0
        self.start_us = time.monotonic_ns() // 1000 if now_us is None else now_us
        self.playing = bool(self.events)

    def stop(self) -> None:
        self.playing = False
        self.instrument.release_all()

    @staticmethod
    def _norm(value, lo_hi) -> float:
        lo, hi = lo_hi
        return 0.5 if value is None or hi <= lo else (value - lo) / (hi - lo)

    def advance(self, now_us: int) -> list[dict]:
        """The samples of the events up to now."""
        if not self.playing or self.start_us is None:
            return []
        out = []
        while self.index < len(self.events) and self.start_us + int(self.events[self.index][0] * 1e6) <= now_us:
            t, kind, row = self.events[self.index]
            self.index += 1
            event = TouchEvent(kind, self.ID_BASE + row["tracking_id"], self._norm(row["x"], self.x_range),
                               self._norm(row["y"], self.y_range), row["pressure"], row["touch_major"],
                               row["touch_minor"], self.start_us + int(t * 1e6))
            self.instrument.touch(event)
            for s in self.instrument.read_samples():
                s.update(slot=row["slot"], device=True, raw_x=row["x"], raw_y=row["y"],
                         width_major=row["width_major"], width_minor=row["width_minor"],
                         orientation=row["orientation"])
                out.append(s)
        if self.index >= len(self.events):
            self.playing = False
        return out

    @property
    def position(self) -> float:
        """Seconds played."""
        if self.start_us is None:
            return 0.0
        return self.events[self.index - 1][0] if self.index > 0 else 0.0


class TouchDebug:
    """The debug view's state: the history, the live samples, the replay. ``tick`` at the frame
    rate while shown."""

    def __init__(self, instrument, window: float = WINDOW_S):
        self.instrument = instrument
        self.history = TouchHistory(window)
        self.replay: ProbeReplay | None = None
        self.shown = False
        self.device_ranges: dict[str, tuple[float, float]] = {}
        """Plot ranges from the device's axes (set_device_info)."""
        self._cache: dict = {}
        """The plot ranges and statistics of this tick (the view asks several times per frame)."""
        self.scales: dict[str, str] = {}
        """The plots' y scales (SCALES) other than auto."""
        self._fixed: dict[str, tuple[float, float]] = {}
        self._last_auto: dict[str, tuple[float, float]] = {}
        """Auto: the last range with values (kept while the window is empty)."""

    def show(self, on: bool) -> None:
        self.shown = bool(on)
        self.instrument.set_sampling(self.shown)
        if not on:
            self.history.clear()

    def set_device_info(self, info: dict | None) -> None:
        """The device's axis ranges (native.NativeEngine.device_info()) as the plots' ranges."""
        ranges: dict[str, tuple[float, float]] = {}
        if info:
            if info.get("has_pressure") and info.get("pressure_max", 0) > info.get("pressure_min", 0):
                ranges["pressure"] = (info["pressure_min"], info["pressure_max"])
            if info.get("has_major") and info.get("major_max", 0) > 0:
                ranges["touch_major"] = (0, info["major_max"])
                ranges["area"] = (0, info["major_max"] * (info.get("minor_max") or info["major_max"]))
            if info.get("has_minor") and info.get("minor_max", 0) > 0:
                ranges["touch_minor"] = (0, info["minor_max"])
            if info.get("has_orientation") and info.get("orientation_max", 0) > info.get("orientation_min", 0):
                ranges["orientation"] = (info["orientation_min"], info["orientation_max"])
        self.device_ranges = ranges
        self._cache.clear()

    def load_replay(self, path: str, aspect: float = 1.0) -> ProbeReplay:
        import os
        rows = load_probe_csv(path)
        self.replay = ProbeReplay(rows, self.instrument.settings, aspect, name=os.path.basename(path))
        self.history.clear()
        self.replay.start()
        return self.replay

    def tick(self, now_us: int | None = None) -> bool:
        """Take the new samples; True if the view should redraw (new samples, or a finger held:
        the plots scroll)."""
        now = time.monotonic_ns() // 1000 if now_us is None else now_us
        grid = self.instrument.grid
        self.history.columns, self.history.rows = grid.columns, grid.rows
        n = self.history.add(self.instrument.read_samples())
        if self.replay is not None:
            self.replay.follow(self.instrument.settings, self.instrument.aspect)
            if self.replay.playing:
                n += self.history.add(self.replay.advance(now))
        self.history.prune(now)
        self._cache.clear()
        return n > 0 or bool(self.history.active) or bool(self.replay and self.replay.playing)

    def stats(self, key: str) -> dict:
        """The history's statistics of a value over its plot range (cached for the tick)."""
        k = ("stats", key, id(self.instrument.settings))
        if k not in self._cache:
            lo, hi = self.plot_range(key)
            self._cache[k] = self.history.stats(key, lo, hi)
        return self._cache[k]

    def scale(self, key: str) -> str:
        """A plot's y scale (SCALES)."""
        return self.scales.get(key, SCALE_AUTO)

    def set_scale(self, key: str, mode: str) -> None:
        """Set a plot's y scale: ``fixed`` holds the range shown now; ``auto`` starts afresh."""
        if key not in VALUES or mode not in SCALES:
            raise ValueError(f"scale {mode!r} of {key!r}")
        if mode == SCALE_FIXED:
            self._fixed[key] = self.plot_range(key)
        self._last_auto.pop(key, None)
        if mode == SCALE_AUTO:
            self.scales.pop(key, None)
        else:
            self.scales[key] = mode
        self._cache.clear()

    def plot_range(self, key: str) -> tuple[float, float]:
        """The plot's y range by its scale (``scale``): auto, the values in the window and the
        input range of a mapping reading it, with 10 % headroom, rounded out to a nice step and
        kept inside the full range; fixed, the range held; full, ``full_range``. A mapping's input
        range always stays on the plot (its handles). Cached for the tick."""
        k = ("range", key, id(self.instrument.settings))
        if k not in self._cache:
            self._cache[k] = self._plot_range(key)
        return self._cache[k]

    def _mapping_extent(self, key: str) -> tuple[float, float] | None:
        """The input ranges of the mappings reading this value (None: none does)."""
        s = self.instrument.settings
        extent = None
        for which, prefix in (("velocity", "velocity_"), ("z", "z_")):
            if self.mapping_value(which) == key:
                a, b = getattr(s, prefix + "in_min"), getattr(s, prefix + "in_max")
                extent = (a, b) if extent is None else (min(extent[0], a), max(extent[1], b))
        return extent

    def _plot_range(self, key: str) -> tuple[float, float]:
        mode = self.scale(key)
        full = self.full_range(key)
        mapped = self._mapping_extent(key)
        if mode == SCALE_FULL:
            return full
        if mode == SCALE_FIXED:
            lo, hi = self._fixed.get(key, full)
            if mapped is not None:
                lo, hi = min(lo, mapped[0]), max(hi, mapped[1])
            return float(lo), float(hi)
        values = self.history.values(key)
        if values:
            lo, hi = min(values), max(values)
            if mapped is not None:
                lo, hi = min(lo, mapped[0]), max(hi, mapped[1])
            result = auto_range(lo, hi, full)
            self._last_auto[key] = result
            return result
        last = self._last_auto.get(key)
        if last is not None:
            lo, hi = last
            if mapped is not None:
                lo, hi = min(lo, mapped[0]), max(hi, mapped[1])
            return float(lo), float(hi)
        if mapped is not None:
            return auto_range(mapped[0], mapped[1], full)
        return full

    def full_range(self, key: str) -> tuple[float, float]:
        """The value's whole range: the device's axis (raw values), else for the raw contact values
        the data's (rounded up), else the value's default; widened to the data in the window and
        to the input range of a mapping reading it."""
        v = VALUES[key]
        values = self.history.values(key)
        if key in self.device_ranges:
            lo, hi = self.device_ranges[key]
        elif v.group == "raw" and key in SOURCE_VALUES.values():
            lo, hi = 0.0, nice_ceil(max(values) * 1.25) if values else v.hi
        else:
            lo, hi = v.lo, v.hi
        if values:
            lo, hi = min(lo, min(values)), max(hi, max(values))
        s = self.instrument.settings
        for which, prefix in (("velocity", "velocity_"), ("z", "z_")):
            if self.mapping_value(which) == key:
                lo = min(lo, getattr(s, prefix + "in_min"))
                hi = max(hi, getattr(s, prefix + "in_max"))
        return float(lo), float(hi)

    def mapped(self, which: str, raw) -> int | None:
        """The output of a raw value through a mapping ("velocity", "z") of the current settings
        (without Z's smoothing)."""
        s = self.instrument.settings
        if raw is None:
            return None
        if which == "velocity":
            if s.velocity_source == "fixed":
                return s.velocity
            return ex.output(ex.level(raw, s.velocity_in_min, s.velocity_in_max), s.velocity_curve,
                             s.velocity_out_min, s.velocity_out_max)
        if s.z_source == ex.SOURCE_OFF:
            return None
        return ex.output(ex.level(raw, s.z_in_min, s.z_in_max), s.z_curve, s.z_out_min, s.z_out_max)

    def curve_preview(self, which: str, points: int = 64) -> dict | None:
        """The mapping's transfer curve over its source's plot range (what the plot shows):
        lo / hi (that range), in_min / in_max, out_min / out_max and ``points`` + 1 pairs (raw,
        output) evenly over lo..hi, the output ``out_min + round(level ** curve * (out_max -
        out_min))`` with the level clamped to the input range (``mapped``). None when off."""
        key = self.mapping_value(which)
        if key is None:
            return None
        s = self.instrument.settings
        prefix = "velocity_" if which == "velocity" else "z_"
        lo, hi = self.plot_range(key)
        pairs = [(raw, self.mapped(which, raw)) for raw in (lo + (hi - lo) * i / points for i in range(points + 1))]
        return {"key": key, "lo": lo, "hi": hi, "in_min": getattr(s, prefix + "in_min"),
                "in_max": getattr(s, prefix + "in_max"), "out_min": getattr(s, prefix + "out_min"),
                "out_max": getattr(s, prefix + "out_max"), "points": pairs}

    def mapping_value(self, which: str) -> str | None:
        """The value key a mapping reads (its handles are on that plot), None when off."""
        s = self.instrument.settings
        source = s.velocity_source if which == "velocity" else s.z_source
        return SOURCE_VALUES.get(source)
