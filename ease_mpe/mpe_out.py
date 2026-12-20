# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""MPE (v1.0) messages: the zone configuration, notes with their initial expression, the per-note
pitch bend and CC74 updates.

Bytes go to a sink, ``send(data: bytes)`` with one complete message per call: the ALSA sequencer
port (main.py) or a list in the tests. Channels are 1..16 here, 0..15 in the bytes.

- ``start()``: the MPE Configuration Message (RPN 6 on the master channel, the number of member
  channels as data MSB), then the pitch bend range (RPN 0) on every member (±48 semitones by
  default) and on the master (±2), each closed with the null RPN (127/127). The MCM comes first:
  receivers reset the bend ranges to the MPE defaults when they get it.
- ``note_on``: pitch bend, CC74 and channel pressure 0 on the note's channel, then the Note On
  (the spec: the initial expression before the note).
- ``bend`` / ``timbre``: updates, only sent when the value changes.
- ``note_off``: the Note Off. Pressure is never sent other than 0 in phase 1, so no reset is
  needed around it; the channel's bend stays (the release tail keeps its pitch).
"""

from typing import Callable

NOTE_OFF = 0x80
NOTE_ON = 0x90
CC = 0xB0
CHANNEL_PRESSURE = 0xD0
PITCH_BEND = 0xE0

CC_TIMBRE = 74
BEND_CENTRE = 8192
BEND_MAX = 16383


def bend_value(semitones: float, bend_range: float) -> int:
    """The 14-bit pitch bend (centre 8192) of an offset in semitones for a ±range bend."""
    value = BEND_CENTRE + round(semitones / bend_range * BEND_CENTRE)
    return max(0, min(BEND_MAX, value))


def bend_semitones(value: int, bend_range: float) -> float:
    """The inverse of bend_value (for the dump and the tests)."""
    return (value - BEND_CENTRE) / BEND_CENTRE * bend_range


def rpn(channel: int, number: int, msb: int, lsb: int | None = None) -> list[bytes]:
    """An RPN write: CC101/CC100 select, CC6 (and CC38) data, then the null RPN."""
    status = CC | (channel - 1)
    out = [bytes([status, 101, number >> 7]), bytes([status, 100, number & 0x7F]), bytes([status, 6, msb])]
    if lsb is not None:
        out.append(bytes([status, 38, lsb]))
    out += [bytes([status, 101, 127]), bytes([status, 100, 127])]
    return out


def split_note(note: float) -> tuple[int, float]:
    """A float note as the MIDI note and the rest in semitones (for the bend)."""
    midi = round(note)
    return midi, note - midi


class MpeOut:
    def __init__(self, send: Callable[[bytes], None], members: int = 15, master: int = 1,
                 bend_range: int = 48, master_bend_range: int = 2):
        self.send_bytes = send
        self.master = master
        self.members = members
        self.member_channels = (list(range(2, 2 + members)) if master == 1 else list(range(15, 15 - members, -1)))
        self.bend_range = bend_range
        self.master_bend_range = master_bend_range
        # The last values sent per channel (for leaving out repeats)
        self._bend: dict[int, int] = {}
        self._timbre: dict[int, int] = {}
        self.sounding: dict[tuple[int, int], int] = {}
        """(channel, note) -> velocity of the notes on."""

    def _send(self, data: bytes) -> None:
        self.send_bytes(bytes(data))

    def start(self) -> None:
        """The zone configuration and the bend ranges."""
        for msg in rpn(self.master, 6, self.members):
            self._send(msg)
        for ch in self.member_channels:
            for msg in rpn(ch, 0, self.bend_range, 0):
                self._send(msg)
        for msg in rpn(self.master, 0, self.master_bend_range, 0):
            self._send(msg)
        self._bend.clear()
        self._timbre.clear()

    def note_on(self, channel: int, note: int, velocity: int, bend: int = BEND_CENTRE, timbre: int = 64) -> None:
        c = channel - 1
        self._send(bytes([PITCH_BEND | c, bend & 0x7F, bend >> 7]))
        self._send(bytes([CC | c, CC_TIMBRE, timbre]))
        self._send(bytes([CHANNEL_PRESSURE | c, 0]))
        self._send(bytes([NOTE_ON | c, note, max(1, min(127, velocity))]))
        self._bend[channel] = bend
        self._timbre[channel] = timbre
        self.sounding[(channel, note)] = velocity

    def bend(self, channel: int, value: int) -> bool:
        """A pitch bend update; False if it equals the last one (not sent)."""
        if self._bend.get(channel) == value:
            return False
        self._bend[channel] = value
        self._send(bytes([PITCH_BEND | (channel - 1), value & 0x7F, value >> 7]))
        return True

    def timbre(self, channel: int, value: int) -> bool:
        """A CC74 update; False if it equals the last one."""
        if self._timbre.get(channel) == value:
            return False
        self._timbre[channel] = value
        self._send(bytes([CC | (channel - 1), CC_TIMBRE, value]))
        return True

    def note_off(self, channel: int, note: int, velocity: int = 64) -> None:
        self._send(bytes([NOTE_OFF | (channel - 1), note, velocity]))
        self.sounding.pop((channel, note), None)

    def all_off(self) -> None:
        """Note Offs for every sounding note (at the end of a run)."""
        for channel, note in list(self.sounding):
            self.note_off(channel, note)
