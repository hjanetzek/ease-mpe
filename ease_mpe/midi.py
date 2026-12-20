# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""A short text of a MIDI message for the monitor and the dump (adapted from drivenbymoss-rust
support/controller_simulator/sim_common/midi.py; the byte stream parser is left out, the RPN
controllers are named)."""

NOTE_OFF = 0x80
NOTE_ON = 0x90
POLY_PRESSURE = 0xA0
CC = 0xB0
PROGRAM = 0xC0
CHANNEL_PRESSURE = 0xD0
PITCHBEND = 0xE0

_CC_NAMES = {6: "data MSB", 38: "data LSB", 74: "timbre", 100: "RPN LSB", 101: "RPN MSB", 123: "all notes off"}


def hexstr(data: bytes) -> str:
    return data.hex(" ").upper()


def describe(data: bytes) -> str:
    if not data:
        return ""
    status = data[0]
    if status == 0xF0:
        return f"SysEx ({len(data)} bytes)"
    kind = status & 0xF0
    ch = (status & 0x0F) + 1
    d1 = data[1] if len(data) > 1 else 0
    d2 = data[2] if len(data) > 2 else 0
    if kind == NOTE_ON:
        return f"Note On  ch{ch} {d1} {d2}"
    if kind == NOTE_OFF:
        return f"Note Off ch{ch} {d1} {d2}"
    if kind == CC:
        name = _CC_NAMES.get(d1)
        return f"CC ch{ch} {d1} {d2}" + (f" ({name})" if name else "")
    if kind == POLY_PRESSURE:
        return f"PolyAT ch{ch} {d1} {d2}"
    if kind == CHANNEL_PRESSURE:
        return f"ChanAT ch{ch} {d1}"
    if kind == PITCHBEND:
        return f"PitchBend ch{ch} {d1 | d2 << 7}"
    if kind == PROGRAM:
        return f"Program ch{ch} {d1}"
    return hexstr(data)
