# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The MIDI output interface (doc/EMBEDDING.md "The output"): what the instrument sends to.

**Channels are 0-based** here, as in the MIDI status byte and in zynthian's lib_zyncore
(``chan`` 0..15; "channel 1" of a synth's manual is 0).

``MidiOut`` has a semantic method per message the instrument sends, and each one encodes its
bytes and hands them to ``raw(data)`` by default. So an output needs only one of two things:

- a byte sink (the ALSA sequencer port, a file, a socket): override ``raw``;
- an API with a call per message (lib_zyncore's ``ui_send_note_on`` etc.): override the
  semantic methods it has, and ``raw`` for the rest (poly pressure; an RPN goes through ``rpn``,
  which sends four or six ``cc`` calls by default).

``raw`` gets one complete message per call (status byte first, no running status).

Ready-made outputs: ``CallbackOut`` (a function of the bytes), ``RecordingOut`` (a list of the
messages and of the calls, for tests), ``NullOut``. The ALSA one is ``alsa_seq.AlsaSeqOut``;
``examples/zyncore_midi_out.py`` is the documented stub for zynthian.

Threads: the instrument calls its output on the thread that drives it (holding the instrument's
lock), one call at a time. An output that hands the messages to another thread does that itself.
"""

from typing import Callable

NOTE_OFF = 0x80
NOTE_ON = 0x90
POLY_PRESSURE = 0xA0
CC = 0xB0
CHANNEL_PRESSURE = 0xD0
PITCH_BEND = 0xE0

CC_DATA_MSB = 6
CC_DATA_LSB = 38
CC_RPN_LSB = 100
CC_RPN_MSB = 101
RPN_NULL = 127


def _chan(chan: int) -> int:
    if not 0 <= chan <= 15:
        raise ValueError(f"MIDI channel {chan}: 0..15 (0-based)")
    return chan


def _7(value: int) -> int:
    return max(0, min(127, int(value)))


class MidiOut:
    """The base: semantic methods encoding to ``raw``. Subclasses override ``raw`` and/or the
    semantic methods."""

    def raw(self, data: bytes) -> None:
        """One complete MIDI message."""
        raise NotImplementedError

    def note_on(self, chan: int, note: int, velocity: int) -> None:
        self.raw(bytes([NOTE_ON | _chan(chan), _7(note), max(1, _7(velocity))]))

    def note_off(self, chan: int, note: int, velocity: int = 64) -> None:
        self.raw(bytes([NOTE_OFF | _chan(chan), _7(note), _7(velocity)]))

    def pitch_bend(self, chan: int, value: int) -> None:
        """value: 14 bit, 0..16383, centre 8192."""
        value = max(0, min(16383, int(value)))
        self.raw(bytes([PITCH_BEND | _chan(chan), value & 0x7F, value >> 7]))

    def cc(self, chan: int, controller: int, value: int) -> None:
        self.raw(bytes([CC | _chan(chan), _7(controller), _7(value)]))

    def channel_pressure(self, chan: int, value: int) -> None:
        self.raw(bytes([CHANNEL_PRESSURE | _chan(chan), _7(value)]))

    def poly_pressure(self, chan: int, note: int, value: int) -> None:
        self.raw(bytes([POLY_PRESSURE | _chan(chan), _7(note), _7(value)]))

    def rpn(self, chan: int, number: int, msb: int, lsb: int | None = None) -> None:
        """An RPN write: CC101/CC100 select, CC6 (and CC38) data, then the null RPN."""
        self.cc(chan, CC_RPN_MSB, number >> 7)
        self.cc(chan, CC_RPN_LSB, number & 0x7F)
        self.cc(chan, CC_DATA_MSB, msb)
        if lsb is not None:
            self.cc(chan, CC_DATA_LSB, lsb)
        self.cc(chan, CC_RPN_MSB, RPN_NULL)
        self.cc(chan, CC_RPN_LSB, RPN_NULL)

    def close(self) -> None:
        """Called when the instrument lets go of the output (swapped or stopped); optional."""


class CallbackOut(MidiOut):
    """Every message as bytes to a function (``send(data: bytes)``)."""

    def __init__(self, send: Callable[[bytes], None]):
        self.send = send

    def raw(self, data: bytes) -> None:
        self.send(bytes(data))


class NullOut(MidiOut):
    """Drops everything (no output yet)."""

    def raw(self, data: bytes) -> None:
        pass


class RecordingOut(MidiOut):
    """For tests: ``messages`` (the bytes, via the default encoders) and ``calls`` (the method
    and its arguments, as an adapter would see them)."""

    def __init__(self):
        self.messages: list[bytes] = []
        self.calls: list[tuple] = []

    def raw(self, data: bytes) -> None:
        self.messages.append(bytes(data))

    def note_on(self, chan, note, velocity):
        self.calls.append(("note_on", chan, note, velocity))
        super().note_on(chan, note, velocity)

    def note_off(self, chan, note, velocity=64):
        self.calls.append(("note_off", chan, note, velocity))
        super().note_off(chan, note, velocity)

    def pitch_bend(self, chan, value):
        self.calls.append(("pitch_bend", chan, value))
        super().pitch_bend(chan, value)

    def cc(self, chan, controller, value):
        self.calls.append(("cc", chan, controller, value))
        super().cc(chan, controller, value)

    def channel_pressure(self, chan, value):
        self.calls.append(("channel_pressure", chan, value))
        super().channel_pressure(chan, value)

    def poly_pressure(self, chan, note, value):
        self.calls.append(("poly_pressure", chan, note, value))
        super().poly_pressure(chan, note, value)

    def clear(self) -> None:
        self.messages.clear()
        self.calls.clear()


def as_output(out) -> MidiOut:
    """A MidiOut as is, a function of the bytes as a CallbackOut, None as a NullOut."""
    if out is None:
        return NullOut()
    if isinstance(out, MidiOut):
        return out
    if callable(out):
        return CallbackOut(out)
    raise TypeError(f"an output is a MidiOut or a function of the bytes, not {type(out).__name__}")


class TapOut(MidiOut):
    """The instrument's own wrapper around the host's output: every call goes to the target's
    same method, and its bytes (encoded here, whatever the target does) to ``tap`` for the MIDI
    log and monitor."""

    def __init__(self, target: MidiOut, tap: Callable[[bytes], None]):
        self.target = target
        self._tap = tap
        self._encode = CallbackOut(tap)

    def raw(self, data: bytes) -> None:
        self._tap(bytes(data))
        self.target.raw(data)

    def note_on(self, chan, note, velocity):
        self._encode.note_on(chan, note, velocity)
        self.target.note_on(chan, note, velocity)

    def note_off(self, chan, note, velocity=64):
        self._encode.note_off(chan, note, velocity)
        self.target.note_off(chan, note, velocity)

    def pitch_bend(self, chan, value):
        self._encode.pitch_bend(chan, value)
        self.target.pitch_bend(chan, value)

    def cc(self, chan, controller, value):
        self._encode.cc(chan, controller, value)
        self.target.cc(chan, controller, value)

    def channel_pressure(self, chan, value):
        self._encode.channel_pressure(chan, value)
        self.target.channel_pressure(chan, value)

    def poly_pressure(self, chan, note, value):
        self._encode.poly_pressure(chan, note, value)
        self.target.poly_pressure(chan, note, value)

    def rpn(self, chan, number, msb, lsb=None):
        # The target's rpn (its own, or the default's cc calls); the log gets the CCs
        MidiOut.rpn(self._encode, chan, number, msb, lsb)
        self.target.rpn(chan, number, msb, lsb)
