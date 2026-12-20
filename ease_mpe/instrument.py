# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The instrument: touches in, MPE out (MEC's pipeline as an idea: touch -> mapper -> scaler ->
voices -> MPE). Qt-free; the Qt bridge, the headless run and the tests drive the same object.

Expression (doc/ARCHITECTURE.md "Expression"):

- **X -> pitch bend with glide.** A touch plays the note of the cell it lands on. Its pitch then
  follows X along the landing cell's row: the "virtual column" v runs over the column centres
  (centre of column c at c) and the pitch is the row's notes interpolated between neighbouring
  centres, so a glide of one cell width ends exactly on the neighbour's note (also in in-key
  layouts with uneven steps, and beyond the grid's edges).
- **Snap** (default): v starts at the landing cell's centre wherever the finger lands, and moves
  with the finger relative to its touch-down point, so a note starts in tune and vibrato is centred
  on the touch-down point. Without snap, v is the absolute X position from the start.
- **In-tune band:** around every column centre a band of ``in_tune`` cell widths is flat (the
  exact note); between the bands the pitch ramps linearly. A resting finger, its landing jitter
  and the jump when a touch panel releases its touch-down lock (the Duet holds the position for
  about 0.7 s after landing, then jumps by the finger's drift) stay in tune; a glide that stops
  near a cell centre lands in tune. Vibrato wider than the half band comes through, steepened
  by 1 / (1 - in_tune); 0 turns the band off.
- **Y -> CC74:** "drag" starts at 64 and moves 64 steps per ``y_drag_range`` cell heights from the
  touch-down point; "absolute" is the position inside the landing cell's row (0 at the bottom,
  127 at the top, clamped).
- Velocity is fixed (``velocity``); there is no pressure in phase 1 (channel pressure stays 0).
"""

import math
from collections import deque
from dataclasses import dataclass
from typing import Callable

from . import scaler as sc
from .mapper import Cell, Keygrid
from .midi import describe
from .mpe_out import MpeOut, bend_semitones, bend_value
from .settings import IN_KEY, Settings, Y_ABSOLUTE
from .touch import CANCEL, DOWN, MOVE, UP, TouchEvent
from .voices import VoiceAllocator

MIDI_LOG = 64
# A cell counts as sounding (lit) while a touch's pitch is this close to its note (semitones)
LIT_TOLERANCE = 0.05


def glide_curve(v: float, note_of: Callable[[int], float], in_tune: float) -> float:
    """The pitch at virtual column v (centre of column c at c): flat within ±in_tune/2 of each
    centre, linear in between."""
    base = math.floor(v)
    t = v - base
    low = note_of(base)
    half = in_tune / 2
    if t <= half:
        return low
    high = note_of(base + 1)
    if t >= 1 - half:
        return high
    return low + (high - low) * (t - half) / (1 - in_tune)


@dataclass
class ActiveTouch:
    id: int
    cell: Cell
    channel: int
    note: int
    """The MIDI note of the Note On."""
    u0: float
    """The touch-down X in column units (centre of column c at c)."""
    r0: float
    """The touch-down Y in row units from the bottom."""
    x0: float
    y0: float
    x: float
    y: float
    pitch: float
    bend: int
    timbre: int
    stolen: bool = False


class Instrument:
    def __init__(self, send: Callable[[bytes], None], settings: Settings | None = None):
        self.settings = settings or Settings()
        self._send_raw = send
        self.listeners: list[Callable[[str], None]] = []
        """Called with what changed: "cells" (the layout), "touches", "settings", "midi"."""
        self.monitor: Callable[[bytes, str], None] | None = None
        """Called with every message sent and its description (the MIDI monitor)."""
        self.midi_log: deque[tuple[str, str]] = deque(maxlen=MIDI_LOG)
        self.touches: dict[int, ActiveTouch] = {}
        self._build()

    # Setup

    def _build(self) -> None:
        s = self.settings
        in_key = s.layout == IN_KEY
        scaler = sc.Scaler(sc.SCALES[s.scale], s.tonic, s.octave, s.row_offset, s.row_unit,
                           sc.STEPS if in_key else sc.SEMITONES)
        self.grid = Keygrid(s.columns, s.rows, scaler, s.show_outside)
        self.voices = VoiceAllocator(s.members)
        self.mpe = MpeOut(self._send, s.members, bend_range=s.bend_range)

    def start(self) -> None:
        """The MPE zone configuration (at the start and after the zone changed)."""
        self.mpe.start()

    def stop(self) -> None:
        """Note Offs for everything that sounds."""
        self.release_all()

    def apply_settings(self, **changes) -> Settings:
        """Change settings (SettingsError on a bad one). Held notes are released first; a new zone
        size or bend range sends the configuration again."""
        new = self.settings.updated(**changes)
        if new == self.settings:
            return new
        old = self.settings
        self.release_all()
        self.settings = new
        self._build()
        if (old.members, old.bend_range) != (new.members, new.bend_range):
            self.start()
        self._changed("cells")
        self._changed("settings")
        return new

    def _send(self, data: bytes) -> None:
        text = describe(data)
        self.midi_log.append((data.hex(" ").upper(), text))
        self._send_raw(data)
        if self.monitor:
            self.monitor(data, text)
        self._changed("midi")

    def _changed(self, what: str) -> None:
        for listener in self.listeners:
            listener(what)

    # Touches

    def touch(self, event: TouchEvent) -> None:
        if event.kind == DOWN:
            self._down(event)
        elif event.kind == MOVE:
            self._move(event)
        elif event.kind in (UP, CANCEL):
            self._up(event)

    def _down(self, event: TouchEvent) -> None:
        if event.id in self.touches:
            # A down for a held id (a lost up): end the old one first
            self._up(TouchEvent(UP, event.id, event.x, event.y))
        hit = self.grid.hit(event.x, event.y)
        if hit is None or not hit.cell.playable:
            return
        s = self.settings
        cell = hit.cell
        u0 = self.grid.column_position(event.x)
        r0 = self.grid.row_position(event.y)
        note = round(cell.note)
        # Snap: the cell centre's note; else the pitch at the absolute X
        pitch = self._pitch(cell, u0, u0)
        voice, stolen = self.voices.allocate(event.id)
        if stolen is not None:
            old = self.touches.get(stolen.key)
            if old is not None:
                old.stolen = True
                self.mpe.note_off(old.channel, old.note)
        timbre = self._timbre(cell, r0, r0)
        bend = bend_value(pitch - note, s.bend_range)
        self.touches[event.id] = ActiveTouch(event.id, cell, voice.channel, note, u0, r0, event.x, event.y,
                                             event.x, event.y, pitch, bend, timbre)
        self.mpe.note_on(voice.channel, note, s.velocity, bend, timbre)
        self._changed("touches")

    def _pitch(self, cell: Cell, u0: float, u: float) -> float:
        v = cell.col + (u - u0) if self.settings.snap else u
        return glide_curve(v, lambda col: self.grid.note_at(cell.row, col), self.settings.in_tune)

    def _timbre(self, cell: Cell, r0: float, r: float) -> int:
        s = self.settings
        if s.y_mode == Y_ABSOLUTE:
            value = (r - cell.row) * 127
        else:
            value = 64 + (r - r0) * 64 / s.y_drag_range
        return max(0, min(127, round(value)))

    def _move(self, event: TouchEvent) -> None:
        t = self.touches.get(event.id)
        if t is None:
            return
        t.x, t.y = event.x, event.y
        if t.stolen:
            self._changed("touches")
            return
        s = self.settings
        t.pitch = self._pitch(t.cell, t.u0, self.grid.column_position(event.x))
        t.bend = bend_value(t.pitch - t.note, s.bend_range)
        t.timbre = self._timbre(t.cell, t.r0, self.grid.row_position(event.y))
        self.mpe.bend(t.channel, t.bend)
        self.mpe.timbre(t.channel, t.timbre)
        self._changed("touches")

    def _up(self, event: TouchEvent) -> None:
        t = self.touches.pop(event.id, None)
        if t is None:
            return
        if not t.stolen:
            self.mpe.note_off(t.channel, t.note)
        self.voices.release(event.id)
        self._changed("touches")

    def release_all(self) -> None:
        for touch_id in list(self.touches):
            t = self.touches[touch_id]
            self._up(TouchEvent(UP, touch_id, t.x, t.y))

    # State

    def lit(self) -> dict[tuple[int, int], str]:
        """The cells lit by the touches: "held" (a touch landed there), "sounding" (a touch's
        pitch is on the cell's note, in any row)."""
        result: dict[tuple[int, int], str] = {}
        pitches = [t.pitch for t in self.touches.values() if not t.stolen]
        if pitches:
            for cell in self.grid.cells:
                if cell.visible and any(abs(cell.note - p) <= LIT_TOLERANCE for p in pitches):
                    result[(cell.col, cell.row)] = "sounding"
        for t in self.touches.values():
            if not t.stolen:
                result[(t.cell.col, t.cell.row)] = "held"
        return result

    def touch_info(self, t: ActiveTouch) -> dict:
        return {"id": t.id, "cell": [t.cell.col, t.cell.row], "channel": t.channel, "note": t.note,
                "pitch": round(t.pitch, 3), "bend": t.bend,
                "bend_semitones": round(bend_semitones(t.bend, self.settings.bend_range), 3),
                "timbre": t.timbre, "x": round(t.x, 4), "y": round(t.y, 4), "x0": round(t.x0, 4),
                "y0": round(t.y0, 4), "stolen": t.stolen}

    def dump_state(self) -> dict:
        """The state for --dump and the control socket: the settings, the cells (rows top first,
        "NAME:role" with "*" for held and "+" for sounding, "" for a hidden cell), the touches
        and the last MIDI messages."""
        lit = self.lit()
        marks = {"held": "*", "sounding": "+"}
        rows = []
        for row in reversed(range(self.grid.rows)):
            line = []
            for col in range(self.grid.columns):
                cell = self.grid.cell(col, row)
                text = f"{cell.name}:{cell.role}" if cell.visible else ""
                line.append(text + marks.get(lit.get((col, row), ""), ""))
            rows.append(line)
        return {"settings": self.settings.as_dict(),
                "zone": {"master": self.voices.master, "members": self.voices.channels,
                         "bend_range": self.settings.bend_range},
                "cells": rows,
                "touches": [self.touch_info(t) for t in self.touches.values()],
                "midi": [f"{h}  {d}" for h, d in self.midi_log]}
