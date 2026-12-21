# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The two MIDI output modes (doc/EMBEDDING.md "Output modes") on a ``MidiOut`` (output.py).
Channels are 0-based. Both take notes by a key (the touch id) with their expression (pitch bend,
CC74 "timbre", channel pressure) and decide the channels and messages:

``MpeOut`` (MPE v1.0, mode "mpe"):

- ``start()`` (if ``send_config``): the MPE Configuration Message (RPN 6 on the master channel,
  the zone size as data MSB), then the pitch bend range (RPN 0) on every member (±48 semitones
  by default) and on the master (±2), each closed with the null RPN (127/127). The MCM comes
  first: receivers reset the bend ranges to the MPE defaults when they get it. A zone that isn't
  standard (another master than 0 / 15) gets no MCM, only the bend ranges. Without a master
  channel (``master`` None) nothing is sent on one: only the members' bend ranges.
- ``note_on``: a member channel (voices.py: least recently released; the oldest note stolen when
  all are busy), then pitch bend, CC74 and channel pressure on it, then the Note On (the spec: the
  initial expression before the note; zynthian's MPE expander relies on it).
- ``update``: bend / CC74 / pressure, only sent when a value changes.
- ``note_off``: the Note Off; the channel's bend stays (the release tail keeps its pitch).
- ``rest(channels)`` (after a bulk release: the screen hidden, a settings change): the rest
  values (bend 8192, CC74 64, pressure 0) on those channels, each only if it differs from the
  last value sent there; ``notes_off()``: CC123 (All Notes Off) on every member (``reset``).

``ChannelOut`` (mode "channel", for engines without MPE): every note on one channel. The
expression of the most recently touched held note goes out channel-wide; when that note ends,
the next most recent held note's expression is sent, and with none left the rest values (bend
centre, CC74 64, pressure 0). The same note from two touches sounds once (one Note On, the Note
Off with the last release). If ``send_config``, ``start()`` sends the channel's bend range.

``MuteOut`` (channel mode without a channel: nothing playable): keeps the notes' keys, sends
nothing.
"""

from .output import MidiOut
from .settings import MODE_CHANNEL, SURFACE_KEYGRID, Settings
from .voices import VoiceAllocator

CC_TIMBRE = 74
BEND_CENTRE = 8192
BEND_MAX = 16383
TIMBRE_REST = 64
REST = (BEND_CENTRE, TIMBRE_REST, 0)
RPN_BEND_RANGE = 0
RPN_MCM = 6
CC_ALL_NOTES_OFF = 123


def bend_value(semitones: float, bend_range: float) -> int:
    """The 14-bit pitch bend (centre 8192) of an offset in semitones for a ±range bend."""
    value = BEND_CENTRE + round(semitones / bend_range * BEND_CENTRE)
    return max(0, min(BEND_MAX, value))


def bend_semitones(value: int, bend_range: float) -> float:
    """The inverse of bend_value (for the dump and the tests)."""
    return (value - BEND_CENTRE) / BEND_CENTRE * bend_range


def split_note(note: float) -> tuple[int, float]:
    """A float note as the MIDI note and the rest in semitones (for the bend)."""
    midi = round(note)
    return midi, note - midi


def make_out(out: MidiOut, settings: Settings) -> "MpeOut | ChannelOut | MuteOut":
    """The output mode of the settings."""
    if not settings.playable:
        return MuteOut(settings)
    return ChannelOut(out, settings) if settings.mode == MODE_CHANNEL else MpeOut(out, settings)


def extra_cc(settings: Settings) -> int | None:
    """The fourth expression value's controller: the pads' angle (settings.pad_angle_cc on a pad
    surface), or Z's controller (z_target "cc"; the settings allow only one), else None."""
    if settings.surface != SURFACE_KEYGRID and settings.pad_angle_cc is not None:
        return settings.pad_angle_cc
    if settings.z_source != "off" and settings.z_target == "cc":
        return settings.z_cc
    return None


class _Expression:
    """The last bend / CC74 / pressure / extra CC (the pads' angle or Z's controller) sent per
    channel (repeats left out). The extra CC goes after the others; it has no rest value."""

    def __init__(self, out: MidiOut, extra: int | None = None):
        self.out = out
        self.extra = extra
        self.sent: dict[int, list] = {}

    def send(self, chan: int, bend: int | None, timbre: int | None, pressure: int | None,
             extra: int | None = None, force: bool = False) -> None:
        last = self.sent.setdefault(chan, [None, None, None, None])
        if bend is not None and (force or last[0] != bend):
            last[0] = bend
            self.out.pitch_bend(chan, bend)
        if timbre is not None and (force or last[1] != timbre):
            last[1] = timbre
            self.out.cc(chan, CC_TIMBRE, timbre)
        if pressure is not None and (force or last[2] != pressure):
            last[2] = pressure
            self.out.channel_pressure(chan, pressure)
        if extra is not None and self.extra is not None and (force or last[3] != extra):
            last[3] = extra
            self.out.cc(chan, self.extra, extra)

    def clear(self) -> None:
        self.sent.clear()


class MpeOut:
    mode = "mpe"

    def __init__(self, out: MidiOut, settings: Settings):
        self.out = out
        self.settings = settings
        self.master = settings.master
        self.member_channels = settings.members()
        self.bend_range = settings.bend_range
        self.voices = VoiceAllocator(self.member_channels)
        self._expr = _Expression(out, extra_cc(settings))
        self.sounding: dict[object, tuple[int, int]] = {}
        """key -> (chan, note) of the notes on."""

    def start(self) -> None:
        """The zone configuration and the bend ranges (if send_config)."""
        self._expr.clear()
        s = self.settings
        if not s.send_config:
            return
        size = s.mcm_size()
        if size is not None:
            self.out.rpn(self.master, RPN_MCM, size)
        for ch in self.member_channels:
            self.out.rpn(ch, RPN_BEND_RANGE, s.bend_range, 0)
        if self.master is not None:
            self.out.rpn(self.master, RPN_BEND_RANGE, s.master_bend_range, 0)

    def note_on(self, key, note: int, velocity: int, bend: int = BEND_CENTRE, timbre: int = TIMBRE_REST,
                pressure: int = 0, extra: int | None = None):
        """Start a note: (its channel, the key of the stolen note or None)."""
        voice, stolen = self.voices.allocate(key)
        stolen_key = None
        if stolen is not None:
            stolen_key = stolen.key
            chan, old = self.sounding.pop(stolen_key)
            self.out.note_off(chan, old)
        chan = voice.channel
        self._expr.send(chan, bend, timbre, pressure, extra, force=True)
        self.out.note_on(chan, note, velocity)
        self.sounding[key] = (chan, note)
        return chan, stolen_key

    def update(self, key, bend: int | None = None, timbre: int | None = None, pressure: int | None = None,
               extra: int | None = None) -> None:
        if key in self.sounding:
            self._expr.send(self.sounding[key][0], bend, timbre, pressure, extra)

    def note_off(self, key, velocity: int = 64) -> None:
        if key in self.sounding:
            chan, note = self.sounding.pop(key)
            self.out.note_off(chan, note, velocity)
        self.voices.release(key)

    def all_off(self) -> None:
        for key in list(self.sounding):
            self.note_off(key)

    def sounding_channels(self) -> list[int]:
        """The channels with a note on, in Note On order (each once)."""
        return list(dict.fromkeys(chan for chan, _ in self.sounding.values()))

    def rest(self, channels) -> None:
        """The rest values on these channels, each only if it differs from the last one sent."""
        for chan in channels:
            self._expr.send(chan, *REST)

    def notes_off(self) -> None:
        """CC123 (All Notes Off) on every member channel."""
        for chan in self.member_channels:
            self.out.cc(chan, CC_ALL_NOTES_OFF, 0)

    def zone(self) -> dict:
        return {"mode": self.mode, "master": self.master, "members": list(self.member_channels),
                "bend_range": self.bend_range, "send_config": self.settings.send_config, "playable": True}


class ChannelOut:
    mode = "channel"

    def __init__(self, out: MidiOut, settings: Settings):
        self.out = out
        self.settings = settings
        self.chan = settings.channel
        self.bend_range = settings.channel_bend_range
        self._expr = _Expression(out, extra_cc(settings))
        self.held: dict[object, list] = {}
        """key -> [note, bend, timbre, pressure, extra], in touch order (the latest last)."""
        self._count: dict[int, int] = {}

    @property
    def sounding(self) -> dict[object, tuple[int, int]]:
        return {key: (self.chan, h[0]) for key, h in self.held.items()}

    def start(self) -> None:
        self._expr.clear()
        if self.settings.send_config:
            self.out.rpn(self.chan, RPN_BEND_RANGE, self.bend_range, 0)

    def _latest(self):
        return next(reversed(self.held)) if self.held else None

    def note_on(self, key, note: int, velocity: int, bend: int = BEND_CENTRE, timbre: int = TIMBRE_REST,
                pressure: int = 0, extra: int | None = None):
        self.held.pop(key, None)
        self.held[key] = [note, bend, timbre, pressure, extra]
        self._expr.send(self.chan, bend, timbre, pressure, extra)
        count = self._count.get(note, 0)
        if count == 0:
            self.out.note_on(self.chan, note, velocity)
        self._count[note] = count + 1
        return self.chan, None

    def update(self, key, bend: int | None = None, timbre: int | None = None, pressure: int | None = None,
               extra: int | None = None) -> None:
        h = self.held.get(key)
        if h is None:
            return
        for i, value in ((1, bend), (2, timbre), (3, pressure), (4, extra)):
            if value is not None:
                h[i] = value
        if key == self._latest():
            self._expr.send(self.chan, bend, timbre, pressure, extra)

    def note_off(self, key, velocity: int = 64) -> None:
        h = self.held.get(key)
        if h is None:
            return
        latest = key == self._latest()
        del self.held[key]
        note = h[0]
        count = self._count.get(note, 1) - 1
        if count <= 0:
            self._count.pop(note, None)
            self.out.note_off(self.chan, note, velocity)
        else:
            self._count[note] = count
        if latest:
            nxt = self._latest()
            self._expr.send(self.chan, *(self.held[nxt][1:] if nxt is not None else REST))

    def all_off(self) -> None:
        for key in list(self.held):
            self.note_off(key)

    def sounding_channels(self) -> list[int]:
        return [self.chan] if self.held else []

    def rest(self, channels) -> None:
        for chan in channels:
            self._expr.send(chan, *REST)

    def notes_off(self) -> None:
        self.out.cc(self.chan, CC_ALL_NOTES_OFF, 0)

    def zone(self) -> dict:
        return {"mode": self.mode, "channel": self.chan, "bend_range": self.bend_range,
                "send_config": self.settings.send_config, "playable": True}


class MuteOut:
    """Nothing playable (channel mode without a channel): the touches still play the grid, no
    MIDI goes out."""

    mode = "channel"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.bend_range = settings.channel_bend_range
        self.sounding: dict[object, tuple[int, int]] = {}

    def start(self) -> None:
        pass

    def note_on(self, key, note, velocity, bend=BEND_CENTRE, timbre=TIMBRE_REST, pressure=0, extra=None):
        return None, None

    def update(self, key, bend=None, timbre=None, pressure=None, extra=None) -> None:
        pass

    def note_off(self, key, velocity: int = 64) -> None:
        pass

    def all_off(self) -> None:
        pass

    def sounding_channels(self) -> list[int]:
        return []

    def rest(self, channels) -> None:
        pass

    def notes_off(self) -> None:
        pass

    def zone(self) -> dict:
        return {"mode": self.mode, "channel": None, "bend_range": self.bend_range,
                "send_config": self.settings.send_config, "playable": False}
