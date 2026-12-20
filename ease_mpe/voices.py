# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""MPE voice allocation: one member channel per sounding note.

The member channels are given as a list (0-based, as everywhere in ease-mpe; Settings.members()
derives them from the zone, its size and the excluded channels). A new note gets a free member
channel, preferring
the one released longest ago (the MPE spec's recommendation: a release tail on a recently freed
channel is left alone), and channels never used before in round-robin order. If all channels
sound, the oldest note is stolen: its channel is taken over and the caller sends its Note Off.

Qt-free and without a clock: the order of events is counted, so the results are deterministic.
"""

from dataclasses import dataclass


@dataclass
class Voice:
    key: object
    """Who holds the voice (a touch id)."""
    channel: int
    """The member channel, 0..15."""
    started: int
    """The allocation's sequence number (for stealing the oldest)."""


class VoiceAllocator:
    def __init__(self, channels: list[int]):
        if not channels:
            raise ValueError("at least one member channel")
        if len(set(channels)) != len(channels) or any(not 0 <= ch <= 15 for ch in channels):
            raise ValueError(f"member channels: distinct, 0..15: {channels}")
        self.channels = list(channels)
        self._seq = 0
        # Per channel: the sequence number of its last release (-1: never used, the channel's
        # rank keeps the round robin order), the voice on it
        self._released: dict[int, int] = {ch: -1 for ch in self.channels}
        self.active: dict[object, Voice] = {}

    def _tick(self) -> int:
        self._seq += 1
        return self._seq

    def allocate(self, key) -> tuple[Voice, Voice | None]:
        """A channel for a new note held by ``key``: (the voice, the stolen voice or None)."""
        if key in self.active:
            raise ValueError(f"{key!r} holds a voice already")
        busy = {v.channel for v in self.active.values()}
        free = [ch for ch in self.channels if ch not in busy]
        stolen = None
        if free:
            # The least recently released; never used ones first, in channel order
            channel = min(free, key=lambda ch: (self._released[ch], self.channels.index(ch)))
        else:
            stolen = min(self.active.values(), key=lambda v: v.started)
            del self.active[stolen.key]
            channel = stolen.channel
        voice = Voice(key, channel, self._tick())
        self.active[key] = voice
        return voice, stolen

    def release(self, key) -> Voice | None:
        """Free the voice of ``key`` (None if it has none, e.g. it was stolen)."""
        voice = self.active.pop(key, None)
        if voice is not None:
            self._released[voice.channel] = self._tick()
        return voice

    def voice(self, key) -> Voice | None:
        return self.active.get(key)

    def reset(self) -> None:
        self.active.clear()
