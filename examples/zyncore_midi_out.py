# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""An example MIDI output for zynthian (doc/EMBEDDING.md "zynthian"): ease-mpe's messages through
lib_zyncore's UI send functions, which inject them into zynthian's MIDI router as if they came
from the UI (zynmidirouter.h, "ZMIP_FAKE_UI Direct Send Functions").

A stub: it doesn't import zynthian. The library object is passed in (zynthian's
``zyncoder.zyncore.lib_zyncore``, or a fake in the tests), so zynthian can use this class as it
is or copy it into its own screen:

    from zyncoder.zyncore import lib_zyncore
    instrument.output = ZynCoreMidiOut(lib_zyncore)

Channels are 0-based on both sides. Messages without a function of their own (poly pressure, and
anything else that comes through ``raw``) go through ``ui_send_midi_event(buffer, length)``.
RPNs (the MPE configuration) go as six CCs through ``ui_send_ccontrol_change``, the default of
``MidiOut.rpn``; zynthian usually configures the synth itself and turns them off
(``send_config=False``).
"""

import ctypes

from ease_mpe.output import MidiOut


class ZynCoreMidiOut(MidiOut):
    def __init__(self, lib):
        self.lib = lib

    def note_on(self, chan, note, velocity):
        self.lib.ui_send_note_on(chan, note, max(1, min(127, velocity)))

    def note_off(self, chan, note, velocity=64):
        self.lib.ui_send_note_off(chan, note, velocity)

    def pitch_bend(self, chan, value):
        self.lib.ui_send_pitchbend_change(chan, max(0, min(16383, value)))

    def cc(self, chan, controller, value):
        self.lib.ui_send_ccontrol_change(chan, controller, max(0, min(127, value)))

    def channel_pressure(self, chan, value):
        self.lib.ui_send_chan_press(chan, max(0, min(127, value)))

    def raw(self, data):
        buffer = (ctypes.c_uint8 * len(data)).from_buffer_copy(bytes(data))
        self.lib.ui_send_midi_event(buffer, len(data))
