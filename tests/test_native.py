# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The native realtime path (libeasempe) against the Python model: the same scripted touches and
settings changes through a plain ``Instrument`` (RecordingOut) and through an ``Instrument`` with
the native engine attached (its byte sink) must give identical MIDI bytes and the same touches.
Also the evdev replay (the Duet's characteristics) against the Python model fed with the C
transform's positions. Skipped without the library (build it: native/README or doc/NATIVE.md)."""

import ctypes
import math
import random
import unittest

from ease_mpe import native
from ease_mpe import pads as pd
from ease_mpe.instrument import Instrument
from ease_mpe.output import RecordingOut
from ease_mpe.settings import Settings
from ease_mpe.touch import TouchEvent

EV_SYN, EV_ABS = 0, 3
SYN_REPORT, SYN_DROPPED = 0, 3
ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y = 0x2F, 0x35, 0x36
ABS_MT_TRACKING_ID, ABS_MT_PRESSURE, ABS_MT_TOUCH_MAJOR = 0x39, 0x3A, 0x30
ABS_MT_TOUCH_MINOR, ABS_MT_WIDTH_MAJOR, ABS_MT_WIDTH_MINOR, ABS_MT_ORIENTATION = 0x31, 0x32, 0x33, 0x34

# Settings the fuzz switches between (each a change on top of the defaults)
VARIANTS = [
    {},
    {"in_tune": 0.0},
    {"in_tune": 0.9, "y_mode": "absolute"},
    {"snap": False},
    {"snap": False, "in_tune": 0.0, "y_drag_range": 0.37},
    {"layout": "in-key", "scale": "dorian", "tonic": "D", "row_offset": 3, "row_unit": "steps"},
    {"layout": "in-key", "scale": "major pentatonic", "row_offset": 2.5, "row_unit": "steps", "in_tune": 0.1},
    {"scale": "17-TET", "layout": "in-key", "row_offset": 4, "row_unit": "steps"},
    {"scale": "Bohlen-Pierce", "layout": "in-key", "octave": 2},
    {"scale": "blues", "show_outside": False},
    {"columns": 5, "rows": 3, "row_offset": 7},
    {"columns": 64, "rows": 32, "octave": -1},
    {"member_count": 2},
    {"member_count": 3, "master": 15},
    {"master": None, "member_channels": "3,1,5"},
    {"master": 4, "exclude_channels": "6,7"},
    {"mode": "channel", "channel": 9},
    {"mode": "channel", "channel": 0, "channel_bend_range": 12, "send_config": False},
    {"mode": "channel", "channel": None},
    {"velocity": 1, "bend_range": 24, "master_bend_range": 12},
    {"octave": 9, "rows": 8},  # notes above 127: not playable
    {"velocity_source": "pressure", "velocity_in_min": 20, "velocity_in_max": 90},
    {"velocity_source": "size", "velocity_in_min": 3, "velocity_in_max": 40, "mode": "channel", "channel": 2},
    # Tunings (tunings.py): retuned cells (floats in the table), the root, the concert pitch,
    # in-key, channel mode, a non-12 scale (not applied)
    {"tuning": "just 5-limit"},
    {"tuning": "pythagorean", "tonic": "D", "layout": "in-key", "row_offset": 3, "row_unit": "steps"},
    {"tuning": "maqam rast", "in_tune": 0.0, "tuning_reference_hz": 415},
    {"tuning": "meantone", "tuning_root": 62, "snap": False},
    {"tuning": "werckmeister III", "mode": "channel", "channel": 1},
    {"tuning": "kirnberger III", "scale": "31-TET", "layout": "in-key", "row_offset": 13, "row_unit": "steps"},
    {"scale": "24-TET", "layout": "in-key", "row_offset": 10, "row_unit": "steps"},
    {"scale": "harmonics 8-16", "layout": "in-key", "row_offset": 3, "row_unit": "steps"},
    # Glide steps without the slew (these scripts' events carry no times: each path stamps its own)
    {"glide_quantize": "semitone", "glide_slew_ms": 0},
    {"glide_quantize": "quarter", "glide_magnet": 0.5, "glide_slew_ms": 0, "in_tune": 0.0},
    {"glide_quantize": "scale", "scale": "dorian", "tonic": "D", "glide_slew_ms": 0, "tuning": "just 5-limit"},
    {"glide_quantize": "tuning:shruti 22", "glide_magnet": 0.8, "glide_slew_ms": 0, "snap": False},
    {"glide_quantize": "edo:31", "glide_magnet": 0.0, "glide_slew_ms": 0, "mode": "channel", "channel": 3},
]

# Glide steps with the slew, played with explicit event times (test_glide_timed): every mode on
# the keygrid, the pads' bends and the thunder feathers
GLIDE_VARIANTS = [
    ({"glide_quantize": "semitone"}, None),
    ({"glide_quantize": "quarter", "glide_magnet": 0.5, "glide_slew_ms": 25, "in_tune": 0.0}, None),
    ({"glide_quantize": "sixth", "glide_magnet": 0.9, "glide_slew_ms": 3}, None),
    ({"glide_quantize": "edo:19", "glide_magnet": 0.2, "snap": False}, None),
    ({"glide_quantize": "scale", "scale": "major pentatonic", "glide_slew_ms": 50}, None),
    ({"glide_quantize": "scale", "scale": "17-TET", "layout": "in-key", "row_offset": 7, "row_unit": "steps",
      "glide_magnet": 0.7}, None),
    ({"glide_quantize": "tuning", "tuning": "pythagorean", "tonic": "E", "glide_slew_ms": 12}, None),
    ({"glide_quantize": "tuning:shruti 22", "tuning_root": 62, "glide_magnet": 0.6, "mode": "channel",
      "channel": 0}, None),
    ({"glide_quantize": "tuning:maqam rast", "tuning_reference_hz": 432, "glide_magnet": 0.0}, None),
    ({"surface": "drums", "pad_bend": "horizontal", "pad_bend_range": 4, "glide_quantize": "semitone"}, 1.0),
    ({"surface": "drums", "pad_bend": "radial", "pad_bend_range": -3, "glide_quantize": "quarter",
      "glide_magnet": 0.4, "tuning": "just 5-limit"}, 1.6),
    ({"surface": "handpan", "pad_bend": "vertical", "pad_bend_range": 2, "glide_quantize": "scale",
      "scale": "minor", "tonic": "D", "glide_slew_ms": 30}, 1.6),
    ({"surface": "hands", "pad_bend": "horizontal", "pad_bend_range": 2, "glide_quantize": "scale",
      "scale": "19-TET", "glide_magnet": 0.8}, 1280 / 648),
    ({"surface": "hands", "glide_quantize": "edo:24"}, 1280 / 648),  # no bend: the steps don't apply
    ({"surface": "thunder", "thunder_feather_bend": 3, "glide_quantize": "semitone", "glide_slew_ms": 20},
     1280 / 648),
    ({"surface": "thunder", "thunder_feather_bend": -2, "pad_bend": "radial", "glide_quantize": "tuning",
      "tuning": "kirnberger III", "glide_magnet": 0.5, "thunder_preset": 3}, 1.76),
]

# The expression mapping (expression.py): velocity sources, curves and ranges, Z to each target,
# smoothed, strike only, channel mode; on the keygrid and the pads (with the surface's aspect)
MAPPING_VARIANTS = [
    ({"velocity_source": "minor", "velocity_in_min": 2, "velocity_in_max": 30}, None),
    ({"velocity_source": "area", "velocity_in_min": 10, "velocity_in_max": 1500, "velocity_curve": 0.5,
      "velocity_out_min": 30, "velocity_out_max": 100}, None),
    ({"velocity_source": "pressure", "velocity_curve": 2.5, "velocity_out_min": 127, "velocity_out_max": 1}, None),
    ({"z_source": "pressure"}, None),
    ({"z_source": "size", "z_target": "timbre", "z_in_min": 5, "z_in_max": 40, "z_curve": 2}, None),
    ({"z_source": "area", "z_target": "cc", "z_cc": 11, "z_smooth": 30, "z_out_min": 127, "z_out_max": 10,
      "z_in_max": 2000}, None),
    ({"z_source": "pressure", "z_smooth": 80, "z_continuous": False, "mode": "channel", "channel": 3}, None),
    ({"z_source": "minor", "z_smooth": 15, "z_curve": 0.4, "mode": "channel", "channel": 0,
      "velocity_source": "size"}, None),
    ({"z_source": "pressure", "z_in_min": 30, "z_in_max": 90, "z_smooth": 200, "member_count": 2}, None),
    ({"surface": "handpan", "z_source": "pressure", "z_target": "cc", "z_cc": 2, "z_smooth": 25}, 1.6),
    ({"surface": "handpan", "handpan_scale": "D Kurd 12", "z_source": "size", "z_target": "timbre",
      "pad_angle_cc": 20, "pad_bend": "radial", "velocity_source": "area", "velocity_in_max": 900}, 1.76),
    ({"surface": "drums", "z_source": "area", "z_in_max": 1200, "z_smooth": 50, "pad_velocity": "distance",
      "mode": "channel", "channel": 9, "pad_angle_cc": 75}, 1.0),
    ({"surface": "drums", "drum_shape": "round", "z_source": "pressure", "z_continuous": False,
      "z_target": "cc", "z_cc": 1}, 0.7),
    # The hands: the user's Duet mapping (area to Z), microtonal with Z to CC74
    ({"surface": "hands", "z_source": "area", "z_in_min": 50, "z_in_max": 90, "z_curve": 1.4, "z_smooth": 80,
      "pad_velocity": "distance"}, 1280 / 648),
    ({"surface": "hands", "scale": "17-TET", "z_source": "size", "z_target": "timbre", "pad_bend": "radial",
      "velocity_source": "area", "velocity_in_max": 900}, 1.6),
]

# The pad surfaces (each on top of the defaults), with the surface's aspect
PAD_VARIANTS = [
    ({"surface": "drums"}, 1.0),
    ({"surface": "drums", "drum_shape": "round", "pad_velocity": "distance", "pad_curve": 0.5}, 1.6),
    ({"surface": "drums", "drum_shape": "square", "drum_columns": 8, "drum_rows": 2, "drum_gap": 0.0,
      "pad_angle_cc": 75, "pad_bend": "vertical", "pad_bend_range": 2}, 1.76),
    ({"surface": "drums", "drum_notes": "36 38 42 46 49", "pad_timbre_centre": 127, "pad_timbre_edge": 10,
      "pad_bend": "horizontal", "pad_bend_range": -3, "mode": "channel", "channel": 9}, 0.6),
    ({"surface": "drums", "drum_base": 120, "member_count": 2, "pad_angle_cc": 20}, 1.33),
    ({"surface": "handpan"}, 1.0),
    ({"surface": "handpan", "handpan_scale": "D Kurd 12", "handpan_slap": 39, "pad_velocity": "distance",
      "pad_bend": "radial", "pad_curve": 2.5}, 1.76),
    ({"surface": "handpan", "handpan_scale": "D Kurd 12", "handpan_slap": 75, "pad_angle_cc": 71}, 1.05),
    ({"surface": "handpan", "handpan_scale": "F Pygmy", "handpan_transpose": 5, "mode": "channel", "channel": 2,
      "pad_angle_cc": 16, "pad_bend": "vertical"}, 0.62),
    ({"surface": "handpan", "handpan_scale": "C3 D3 E3 G3 A3 C4 D4 E4 G4 A4 C5 D5 E5", "handpan_slap": 40,
      "velocity_source": "pressure", "velocity_in_max": 100}, 1.6),
    # The hit areas: drawn only, wide, the reach off, the timbre margin off / wide, filled, portrait
    ({"surface": "handpan", "handpan_scale": "D Kurd 12", "handpan_slap": 39, "handpan_hit_scale": 1,
      "handpan_hit_max": 0}, 1.76),
    ({"surface": "handpan", "handpan_hit_scale": 2, "handpan_hit_max": 3, "pad_timbre_margin": 0.08,
      "pad_velocity": "distance", "pad_bend": "radial", "pad_timbre_edge": 90}, 1.3),
    ({"surface": "handpan", "handpan_scale": "D Kurd 12", "handpan_slap": 39, "handpan_fill": True,
      "handpan_hit_scale": 1.5, "handpan_hit_max": 1.5, "pad_angle_cc": 71}, 1.76),
    ({"surface": "handpan", "handpan_scale": "D Kurd 12", "handpan_hit_max": 2.5, "pad_timbre_margin": 0,
      "pad_timbre_edge": 100}, 0.66),
    ({"surface": "drums", "drum_hit_scale": 1}, 1.6),
    ({"surface": "drums", "drum_shape": "rounded", "pad_timbre_margin": 0, "pad_velocity": "distance",
      "pad_bend": "radial", "pad_curve": 1.7}, 0.7),
    ({"surface": "handpan", "handpan_scale": "D Kurd 12", "pad_timbre_margin": 0.2, "pad_bend": "radial",
      "pad_velocity": "distance", "pad_curve": 3}, 0.62),
    ({"surface": "drums", "drum_shape": "round", "drum_gap": 0.3, "drum_hit_scale": 2, "pad_timbre_margin": 0.15,
      "pad_curve": 0.6, "pad_timbre_edge": 60, "pad_bend": "radial"}, 1.2),
    # The hands: the assignments, row offsets, microtonal (detuned fields) with bends, the
    # geometry's options, the hit areas, portrait
    ({"surface": "hands"}, 1280 / 648),
    ({"surface": "hands", "hands_assign": "mirror", "hands_rows": 2, "hands_row_offset": "fifth",
      "pad_velocity": "distance", "pad_curve": 1.4}, 1.6),
    ({"surface": "hands", "scale": "17-TET", "hands_rows": 4, "pad_bend": "horizontal", "pad_bend_range": 2,
      "pad_angle_cc": 71}, 1280 / 648),
    ({"surface": "hands", "scale": "minor pentatonic", "tonic": "A", "hands_assign": "mirror-symmetric",
      "hands_row_offset": 3, "hands_hit_scale": 1, "pad_bend": "radial", "mode": "channel", "channel": 4}, 1.33),
    ({"surface": "hands", "scale": "Bohlen-Pierce", "hands_spread": 4, "hands_arc": 0, "hands_thumb": 2,
      "hands_hit_scale": 2, "pad_timbre_margin": 0.1, "pad_bend": "vertical", "bend_range": 24}, 0.62),
    ({"surface": "hands", "scale": "19-TET", "octave": 8, "hands_size": 0.25, "hands_rows": 1,
      "hands_calibration": (30, 5, 0.0, 0.0, -25, 18), "pad_bend": "horizontal", "mode": "channel",
      "channel": 0, "channel_bend_range": 2}, 2.0),
    # The turned hands: the old upright geometry, turned far with a gap of 0 and a wide fan,
    # turned outwards; a calibrated left hand (as a right hand's, mm) with three rows of which
    # fewer fit
    ({"surface": "hands", "hands_rotate": 0, "hands_row_fan": 0, "hands_spread": 1.0}, 1280 / 648),
    ({"surface": "hands", "hands_rotate": 45, "hands_spread": 0, "hands_row_fan": 3, "hands_rows": 4,
      "pad_bend": "radial"}, 1.6),
    ({"surface": "hands", "hands_rotate": -15, "hands_row_fan": 0.5, "hands_rows": 2, "hands_arc": 2}, 0.75),
    ({"surface": "hands", "hands_calibration": (36.5, 14.2, 0.0, 0.0, -33.0, 26.0), "hands_rows": 3,
      "pad_velocity": "distance"}, 1280 / 648),
    # The thunder layout: polygons, the feathers' slide, the hexagons' XYZ (with and without Z),
    # the function buttons, the CC preset's buttons and sliders, channel mode, the feather bend,
    # the controllers on their own channel, without a master (no controllers), nothing playable
    ({"surface": "thunder"}, 1280 / 648),
    ({"surface": "thunder", "thunder_preset": 5, "z_source": "area", "z_in_max": 900}, 1.76),
    ({"surface": "thunder", "thunder_preset": 7, "thunder_feather_bend": 2, "pad_velocity": "distance",
      "z_source": "pressure", "z_continuous": False}, 1.3),
    ({"surface": "thunder", "thunder_preset": 3, "thunder_feather_bend": -1, "thunder_hit_scale": 1,
      "pad_bend": "radial", "thunder_cc_channel": 5, "z_source": "size", "z_smooth": 30}, 0.7),
    ({"surface": "thunder", "thunder_preset": 4, "master": None, "member_count": 3, "thunder_hit_scale": 2,
      "pad_timbre_margin": 0.1, "pad_angle_cc": 71, "thunder_hex_cc": "1,2,3,4,5,6"}, 2.2),
    ({"surface": "thunder", "mode": "channel", "channel": None, "z_source": "pressure"}, 1.76),
    # Tunings on every surface: the fixed notes detuned (and moved by whole semitones with a far
    # concert pitch), the hands' degrees retuned, a non-12 scale on the hands (not applied)
    ({"surface": "drums", "tuning": "just 5-limit", "pad_bend": "vertical"}, 1.0),
    ({"surface": "drums", "tuning": "maqam rast", "tuning_reference_hz": 392, "mode": "channel",
      "channel": 9}, 1.33),
    ({"surface": "handpan", "tuning": "pythagorean", "handpan_slap": 39, "pad_bend": "radial"}, 1.6),
    ({"surface": "handpan", "handpan_scale": "D Kurd 12", "tuning": "maqam bayati", "tuning_root": 50}, 1.76),
    ({"surface": "hands", "tuning": "just 5-limit", "pad_bend": "horizontal"}, 1280 / 648),
    ({"surface": "hands", "tuning": "meantone", "scale": "minor", "tonic": "A",
      "tuning_reference_hz": 466}, 1.6),
    ({"surface": "hands", "tuning": "just 5-limit", "scale": "19-TET"}, 1.6),
    ({"surface": "thunder", "tuning": "kirnberger III", "thunder_feather_bend": 1.5}, 1280 / 648),
    ({"surface": "thunder", "thunder_preset": 3, "tuning": "just 5-limit", "tuning_reference_hz": 432}, 1.76),
]


def available():
    return native.available()


class Pair:
    """The same Instrument twice: Python, and with the native engine attached."""

    def __init__(self, settings: Settings | None = None):
        settings = settings or Settings()
        self.rec = RecordingOut()
        self.py = Instrument(self.rec, settings)
        self.bytes = []
        self.engine = native.NativeEngine(sink=lambda t, data: self.bytes.append(data))
        self.nat = Instrument(None, settings)
        self.nat.attach_native(self.engine, send_config=False)
        self.engine.enable(True)

    def both(self, fn):
        fn(self.py)
        fn(self.nat)

    def touch(self, kind, touch_id, x, y, pressure=None, size=None, minor=None, time_us=None):
        event = TouchEvent(kind, touch_id, x, y, pressure, size, minor, time_us)
        self.py.touch(event)
        self.nat.touch(event)

    def native_messages(self) -> list[bytes]:
        self.engine.sync()
        return list(self.bytes)

    def close(self):
        self.engine.close()


@unittest.skipUnless(available(), f"libeasempe not available ({native.load_error()})")
class ParityTest(unittest.TestCase):
    def setUp(self):
        self.pairs = []

    def tearDown(self):
        for p in self.pairs:
            p.close()

    def pair(self, **changes) -> Pair:
        p = Pair(Settings().updated(**changes))
        self.pairs.append(p)
        return p

    def assertSame(self, p: Pair, where=""):
        got = p.native_messages()
        want = p.rec.messages
        if got != want:
            for i, (a, b) in enumerate(zip(want, got)):
                if a != b:
                    break
            else:
                i = min(len(want), len(got))
            self.fail(f"{where}: MIDI differs at message {i} of {len(want)} (python) / {len(got)} (native):\n"
                      f"  python: {[m.hex(' ') for m in want[max(0, i - 3):i + 4]]}\n"
                      f"  native: {[m.hex(' ') for m in got[max(0, i - 3):i + 4]]}")
        self.assertEqual(p.nat.touches_info(), p.py.touches_info(), where)
        self.assertEqual(p.nat.lit(), p.py.lit(), where)

    def test_script(self):
        p = self.pair()
        p.both(lambda i: i.start())
        p.touch("down", 1, 0.04, 0.9)
        for k in range(1, 30):
            p.touch("move", 1, 0.04 + k * 0.01, 0.9 - k * 0.003)
        p.touch("down", 2, 0.5, 0.5)
        p.touch("move", 2, 0.52, 0.48)
        p.touch("up", 1, 0, 0)
        p.touch("down", 2, 0.3, 0.2)  # a down for a held id
        p.both(lambda i: i.release_all())
        p.touch("down", 3, 0.99, 0.01)
        p.both(lambda i: i.reset())
        self.assertSame(p, "script")
        self.assertGreater(len(p.rec.messages), 60)

    def test_stealing(self):
        p = self.pair(member_count=2)
        for k in range(6):
            p.touch("down", k, 0.1 + 0.1 * k, 0.5)
            p.touch("move", k - 2, 0.3, 0.3)  # a stolen touch moves: silent
        for k in range(6):
            p.touch("up", k, 0, 0)
        self.assertSame(p, "stealing")

    def test_channel_mode(self):
        p = self.pair(mode="channel", channel=3)
        p.touch("down", 1, 0.05, 0.95)
        p.touch("down", 2, 0.45, 0.95)  # F3
        p.touch("down", 3, 0.05, 0.75)  # F3 again (row 1)
        p.touch("move", 1, 0.2, 0.8)
        p.touch("move", 3, 0.3, 0.7)
        p.touch("up", 3, 0, 0)
        p.touch("up", 2, 0, 0)
        p.touch("move", 1, 0.25, 0.85)
        p.both(lambda i: i.release_all())
        self.assertSame(p, "channel")

    def test_settings_changes_release(self):
        p = self.pair()
        p.both(lambda i: i.start())
        p.touch("down", 1, 0.3, 0.3)
        p.touch("move", 1, 0.33, 0.25)
        p.both(lambda i: i.apply_settings(scale="minor", layout="in-key"))
        p.touch("down", 2, 0.3, 0.3)
        p.both(lambda i: i.apply_settings(mode="channel", channel=5))
        p.touch("down", 3, 0.6, 0.3)
        p.touch("move", 3, 0.7, 0.2)
        p.both(lambda i: i.apply_channel_mode({"mode": "mpe", "master": None, "members": [1, 2, 3],
                                               "channel": None, "shared": {"2": [7]}}))
        p.touch("down", 4, 0.6, 0.3)
        self.assertSame(p, "settings")

    def test_fuzz(self):
        """Random touches (also off the grid, re-downs, lost ups) and settings changes."""
        for seed in range(12):
            rng = random.Random(seed)
            p = self.pair(**VARIANTS[seed % len(VARIANTS)])
            p.both(lambda i: i.start())
            held: dict[int, tuple[float, float]] = {}
            for step in range(400):
                r = rng.random()
                if r < 0.02:
                    changes = rng.choice(VARIANTS)
                    p.both(lambda i: i.apply_settings(**Settings().updated(**changes).as_dict()))
                    held.clear()
                elif r < 0.03:
                    p.both(lambda i: i.release_all())
                    held.clear()
                elif r < 0.035:
                    p.both(lambda i: i.start())
                elif r < 0.25 or not held:
                    tid = rng.randrange(1, 14)
                    x, y = rng.uniform(-0.05, 1.05), rng.uniform(-0.05, 1.05)
                    pressure = rng.choice((None, rng.randrange(0, 128)))
                    size = rng.choice((None, rng.randrange(0, 60)))
                    p.touch("down", tid, x, y, pressure, size)
                    held[tid] = (x, y)
                elif r < 0.4:
                    tid = rng.choice(list(held))
                    p.touch(rng.choice(("up", "cancel")), tid, *held.pop(tid))
                else:
                    tid = rng.choice(list(held))
                    x, y = held[tid]
                    if rng.random() < 0.3:  # a glide over cells, maybe off the grid
                        x, y = x + rng.uniform(-0.4, 0.4), y + rng.uniform(-0.2, 0.2)
                    else:  # vibrato size
                        x, y = x + rng.gauss(0, 0.01), y + rng.gauss(0, 0.01)
                    p.touch("move", tid, x, y)
                    held[tid] = (x, y)
                if step % 50 == 0:
                    self.assertSame(p, f"seed {seed} step {step}")
            p.both(lambda i: i.reset())
            self.assertSame(p, f"seed {seed} end")

    def pad_pair(self, changes, aspect) -> Pair:
        p = self.pair(**changes)
        p.both(lambda i: i.set_aspect(aspect))
        p.both(lambda i: i.start())
        return p

    def test_pad_script(self):
        """Every pad struck at its centre, its edge, outside it (the gaps, the shoulder), slides
        out and back; for every pad variant."""
        for changes, aspect in PAD_VARIANTS:
            p = self.pad_pair(changes, aspect)
            surface = p.py.pads
            tid = 1
            for pad in surface.pads:
                for fx, fy in ((0.5, 0.5), (0.99, 0.5), (0.5, 0.02), (0.88, 0.9), (1.08, 0.5), (0.5, -0.1),
                               (1.18, 0.5), (0.5, 1.25), (1.35, 1.3), (-0.4, 0.5), (0.5, -0.5), (1.9, 0.5)):
                    x, y = surface.point(pad.index, fx, fy)
                    p.touch("down", tid, x, y, 64, 20)
                    for k in range(1, 6):
                        p.touch("move", tid, x + 0.02 * k, y - 0.015 * k)
                    p.touch("up", tid, 0, 0)
                    tid += 1
            # Around the pan: just inside, on and outside the rim (where the edge fields' areas reach)
            if surface.pan is not None:
                cx, cy, rx, ry = surface.pan
                for k in range(48):
                    a = 2 * math.pi * k / 48
                    for f in (0.97, 0.995, 1.01, 1.05, 1.12, 1.25):
                        x, y = (cx + f * rx * math.cos(a)) / surface.aspect, cy + f * ry * math.sin(a)
                        p.touch("down", tid, x, y, 64, 20)
                        p.touch("move", tid, x + 0.01, y)
                        p.touch("up", tid, 0, 0)
                        tid += 1
            # From each field into its neighbour's area and beyond: the note stays
            for a, b in zip(surface.pads, surface.pads[1:] + surface.pads[:1]):
                x0, y0 = surface.point(a.index)
                x1, y1 = surface.point(b.index)
                p.touch("down", tid, x0, y0, 64, 20)
                for k in range(1, 13):
                    p.touch("move", tid, x0 + (x1 - x0) * k / 8, y0 + (y1 - y0) * k / 8)
                p.touch("up", tid, 0, 0)
                tid += 1
            # Fingers held on several pads, slid across others
            for k, pad in enumerate(surface.pads[:6]):
                p.touch("down", 100 + k, *surface.point(pad.index, 0.3, 0.6))
            for step in range(20):
                for k in range(6):
                    p.touch("move", 100 + k, 0.03 * step + 0.1 * k, 0.04 * step)
            self.assertSame(p, f"pads {changes}")
            p.both(lambda i: i.reset())
            self.assertSame(p, f"pads {changes} reset")

    def test_pad_fuzz(self):
        for seed, (changes, aspect) in enumerate(PAD_VARIANTS):
            rng = random.Random(1000 + seed)
            p = self.pad_pair(changes, aspect)
            held: dict[int, tuple[float, float]] = {}
            for step in range(500):
                r = rng.random()
                if r < 0.01:
                    other, aspect2 = rng.choice(PAD_VARIANTS)
                    p.both(lambda i: i.apply_settings(**Settings().updated(**other).as_dict()))
                    p.both(lambda i: i.set_aspect(aspect2))
                    held.clear()
                elif r < 0.015:
                    aspect2 = rng.uniform(0.5, 2.0)
                    p.both(lambda i: i.set_aspect(aspect2))
                    held.clear()
                elif r < 0.02:
                    p.both(lambda i: i.release_all())
                    held.clear()
                elif r < 0.25 or not held:
                    tid = rng.randrange(1, 20)
                    x, y = rng.uniform(-0.05, 1.05), rng.uniform(-0.05, 1.05)
                    p.touch("down", tid, x, y, rng.choice((None, rng.randrange(0, 128))), None)
                    held[tid] = (x, y)
                elif r < 0.4:
                    tid = rng.choice(list(held))
                    p.touch(rng.choice(("up", "cancel")), tid, *held.pop(tid))
                else:
                    tid = rng.choice(list(held))
                    x, y = held[tid]
                    x, y = x + rng.gauss(0, 0.03), y + rng.gauss(0, 0.03)
                    p.touch("move", tid, x, y)
                    held[tid] = (x, y)
                if step % 100 == 0:
                    self.assertSame(p, f"pad seed {seed} step {step}")
            p.both(lambda i: i.reset())
            self.assertSame(p, f"pad seed {seed} end")

    def test_thunder(self):
        """The thunder layout: every key type struck and slid (the feathers along and across, the
        hexagons with Z), the presets selected by the bar and a key (the native engine's select
        touch, applied by the instrument), the CC preset, channel mode."""
        p = self.pad_pair({"surface": "thunder", "thunder_feather_bend": 1.5, "z_source": "pressure",
                           "z_in_max": 100, "z_smooth": 20}, 1280 / 648)
        surface = lambda: p.py.pads  # noqa: E731 (a preset rebuilds it)
        t_us = 1_000_000
        tid = 1

        def stroke(index, points, pressure=60):
            nonlocal tid, t_us
            x, y = surface().point(index, *points[0])
            p.touch("down", tid, x, y, pressure, 20, 10, t_us)
            for k, (fx, fy) in enumerate(points[1:]):
                t_us += 7000
                x, y = surface().point(index, fx, fy)
                p.touch("move", tid, x, y, pressure + 5 * k, 20, 10, t_us)
            p.touch("up", tid, x, y)
            tid += 1

        def select(preset):
            nonlocal tid
            bar = pd.THUNDER_ORDER.index("bar")
            key = pd.THUNDER_ORDER.index({5: "S"}.get(preset, str(preset)))
            p.touch("down", tid, *surface().point(bar))
            p.touch("down", tid + 1, *surface().point(key))
            p.engine.sync()
            p.nat.poll()
            tid += 2
            self.assertEqual(p.nat.settings, p.py.settings)
            self.assertEqual(p.py.settings.thunder_preset, preset)

        for preset in (1, 5, 7, 3, 6, 2):
            if preset != 1:
                select(preset)
            for pad in surface().pads:
                stroke(pad.index, [(0.5, 0.5), (0.3, 0.2), (0.7, 0.8), (0.9, 0.5), (0.5, 1.2), (0.5, 0.5)])
                stroke(pad.index, [(0.2, 0.1), (0.35, 0.3), (0.5, 0.5), (0.65, 0.7), (0.8, 0.9)], 30)
            self.assertSame(p, f"thunder preset {preset}")
        # Several held, slid over others
        for k, label in enumerate(("A", "D", "M", "1", "B", "play")):
            t_us += 5000
            p.touch("down", 200 + k, *surface().point(pd.THUNDER_ORDER.index(label), 0.4, 0.6), 50 + k, 20, 10,
                    t_us)
        for step in range(15):
            for k in range(6):
                t_us += 3000
                p.touch("move", 200 + k, 0.05 * step + 0.12 * k, 0.06 * step, 40 + step, 20, 10, t_us)
        self.assertSame(p, "thunder held")
        p.both(lambda i: i.release_all())
        self.assertSame(p, "thunder released")

    def test_mapping_fuzz(self):
        """The expression mapping: contact values (sometimes unknown) on every event, ramps and
        jumps, the events' times 0..30 ms apart (also equal ones), settings changes."""
        for seed, (changes, aspect) in enumerate(MAPPING_VARIANTS):
            rng = random.Random(2000 + seed)
            p = self.pad_pair(changes, aspect) if aspect else self.pair(**changes)
            if aspect is None:
                p.both(lambda i: i.start())
            t_us = 5_000_000
            held: dict[int, list] = {}  # id -> [x, y, pressure, major, minor]

            def contact(old=None):
                if old is None or rng.random() < 0.1:
                    return [rng.choice((None, rng.randrange(0, 128))), rng.choice((None, rng.randrange(0, 60))),
                            rng.choice((None, rng.randrange(0, 40)))]
                return [None if v is None else max(0, v + rng.randrange(-6, 7)) for v in old]
            for step in range(600):
                t_us += rng.choice((0, 3_000, 10_000, 10_000, 30_000))
                r = rng.random()
                if r < 0.01:
                    other, _ = rng.choice([v for v in MAPPING_VARIANTS if (v[1] is None) == (aspect is None)])
                    p.both(lambda i: i.apply_settings(**Settings().updated(**other).as_dict()))
                    held.clear()
                elif r < 0.2 or not held:
                    tid = rng.randrange(1, 12)
                    x, y = rng.uniform(0, 1), rng.uniform(0, 1)
                    c = contact()
                    p.touch("down", tid, x, y, *c, t_us)
                    held[tid] = [x, y] + c
                elif r < 0.3:
                    tid = rng.choice(list(held))
                    h = held.pop(tid)
                    p.touch("up", tid, h[0], h[1], *h[2:], t_us)
                else:
                    tid = rng.choice(list(held))
                    h = held[tid]
                    if rng.random() < 0.5:  # a frame with only the contact changing
                        h[0], h[1] = h[0] + rng.gauss(0, 0.01), h[1] + rng.gauss(0, 0.01)
                    h[2:] = contact(h[2:])
                    p.touch("move", tid, h[0], h[1], *h[2:], t_us)
                if step % 100 == 0:
                    self.assertSame(p, f"mapping {changes} step {step}")
            p.both(lambda i: i.reset())
            self.assertSame(p, f"mapping {changes} end")

    def test_glide_timed(self):
        """The glide steps with the slew on explicit event times: slides and vibrato on every
        surface, random intervals between the events (also equal times, a pause)."""
        for seed, (changes, aspect) in enumerate(GLIDE_VARIANTS):
            rng = random.Random(500 + seed)
            p = self.pair(**changes) if aspect is None else self.pad_pair(changes, aspect)
            if aspect is None:
                p.both(lambda i: i.start())
            t_us = 5_000_000
            held: dict[int, tuple[float, float]] = {}
            for step in range(600):
                t_us += rng.choice((0, 1000, 4000, 8000, 8000, 16000, 60000))
                r = rng.random()
                if r < 0.1 or not held:
                    tid = rng.randrange(1, 10)
                    if aspect is not None and p.py.pads is not None and rng.random() < 0.8:
                        pad = rng.randrange(len(p.py.pads.pads))
                        x, y = p.py.pads.point(pad, rng.uniform(0.2, 0.8), rng.uniform(0.2, 0.8))
                    else:
                        x, y = rng.uniform(0, 1), rng.uniform(0, 1)
                    p.touch("down", tid, x, y, 60, 20, 10, t_us)
                    held[tid] = (x, y)
                elif r < 0.16:
                    tid = rng.choice(list(held))
                    p.touch("up", tid, *held.pop(tid), time_us=t_us)
                else:
                    tid = rng.choice(list(held))
                    x, y = held[tid]
                    if rng.random() < 0.6:  # a slide
                        x, y = x + rng.uniform(-0.03, 0.03), y + rng.uniform(-0.02, 0.02)
                    else:  # vibrato
                        x, y = x + rng.gauss(0, 0.003), y + rng.gauss(0, 0.003)
                    p.touch("move", tid, x, y, 60, 20, 10, t_us)
                    held[tid] = (x, y)
                if step % 100 == 0:
                    self.assertSame(p, f"glide {changes} step {step}")
            p.both(lambda i: i.release_all())
            self.assertSame(p, f"glide {changes} end")
            self.assertGreater(len(p.rec.messages), 100, changes)

    def test_every_variant(self):
        rng = random.Random(99)
        for changes in VARIANTS:
            p = self.pair(**changes)
            p.both(lambda i: i.start())
            for k in range(8):
                x, y = rng.random(), rng.random()
                p.touch("down", k, x, y, rng.randrange(0, 128), rng.randrange(0, 60))
                for _ in range(10):
                    x, y = x + rng.uniform(-0.05, 0.05), y + rng.uniform(-0.05, 0.05)
                    p.touch("move", k, x, y)
            p.both(lambda i: i.release_all())
            self.assertSame(p, str(changes))


@unittest.skipUnless(available(), "libeasempe not available")
class ReplayTest(unittest.TestCase):
    """evdev events (the Duet: 10 slots, 7200 x 11520 at 53/mm, pressure 0..127) through the C
    reader against the Python model fed with the C transform's positions, frame by frame (the ups
    first, then the downs and moves in slot order, as the reader reports them)."""

    def run_replay(self, transform, seed, ramps=False, **changes):
        """ramps: the contact values change on their own (pressure, touch major / minor ramps up and
        down, frames with only them changing, width and orientation as well)."""
        rng = random.Random(seed)
        info = native.device_info(7200, 11520, slots=10, resolution=53, pressure_max=127, major_max=255,
                                  minor_max=255 if ramps else 0, width=ramps, orientation=(-64, 64) if ramps else None)
        rec = RecordingOut()
        settings = Settings().updated(**changes)
        py = Instrument(rec, settings)
        got = []
        engine = native.NativeEngine(sink=lambda t, data: got.append(data))
        try:
            nat = Instrument(None, settings)
            nat.attach_native(engine, send_config=False)
            engine.set_device_info(info)
            engine.set_transform(transform)
            engine.enable(True)
            slots: dict[int, list] = {}  # slot -> [tid, x, y]
            raw = {}  # slot -> [pressure, major, minor]: kept across contacts, as the kernel does
            next_tid = 100
            t_us = 10_000_000
            events = []
            for frame in range(300):
                changed = {}
                for slot in range(10):
                    if slot in slots:
                        r = rng.random()
                        if r < 0.05:
                            changed[slot] = "up"
                        elif r < 0.6:
                            changed[slot] = "move"
                    elif rng.random() < 0.03:
                        changed[slot] = "down"
                if not changed:
                    continue
                evs = []
                for slot, what in changed.items():
                    evs.append((ABS_MT_SLOT, slot))
                    if what == "up":
                        evs.append((ABS_MT_TRACKING_ID, -1))
                    elif what == "down":
                        x, y = rng.randrange(0, 7201), rng.randrange(0, 11521)
                        slots[slot] = [next_tid, x, y]
                        evs += [(ABS_MT_TRACKING_ID, next_tid), (ABS_MT_POSITION_X, x), (ABS_MT_POSITION_Y, y)]
                        r = raw.setdefault(slot, [None, None, None])
                        if rng.random() < 0.8:  # sometimes unchanged: the slot's last value counts
                            r[0] = rng.randrange(0, 128)
                            evs.append((ABS_MT_PRESSURE, r[0]))
                        if rng.random() < 0.6:
                            r[1] = rng.randrange(0, 60)
                            evs.append((ABS_MT_TOUCH_MAJOR, r[1]))
                        if ramps and rng.random() < 0.6:
                            r[2] = rng.randrange(0, 40)
                            evs.append((ABS_MT_TOUCH_MINOR, r[2]))
                        next_tid += 1
                    else:
                        s = slots[slot]
                        if not ramps or rng.random() < 0.5:
                            s[1] = min(7200, max(0, s[1] + rng.randrange(-120, 121)))
                            s[2] = min(11520, max(0, s[2] + rng.randrange(-60, 61)))
                            evs += [(ABS_MT_POSITION_X, s[1]), (ABS_MT_POSITION_Y, s[2])]
                        if ramps:  # the contact grows and shrinks (a press), sometimes alone in its frame
                            r = raw.setdefault(slot, [None, None, None])
                            step = rng.randrange(-8, 9)
                            r[0] = min(127, max(0, (r[0] or 0) + step))
                            r[1] = min(60, max(0, (r[1] or 0) + step // 2))
                            evs += [(ABS_MT_PRESSURE, r[0]), (ABS_MT_TOUCH_MAJOR, r[1])]
                            if rng.random() < 0.5:
                                r[2] = min(40, max(0, (r[2] or 0) + step // 3))
                                evs.append((ABS_MT_TOUCH_MINOR, r[2]))
                            if rng.random() < 0.3:
                                evs += [(ABS_MT_WIDTH_MAJOR, rng.randrange(0, 80)),
                                        (ABS_MT_ORIENTATION, rng.randrange(-64, 65))]
                for code, value in evs:
                    events.append((t_us // 1_000_000, t_us % 1_000_000, EV_ABS, code, value))
                events.append((t_us // 1_000_000, t_us % 1_000_000, EV_SYN, SYN_REPORT, 0))
                frame_us = t_us
                t_us += 10_000 if not ramps else rng.choice((4_000, 10_000, 10_000, 55_000))
                # The Python side: ups first, then downs and moves, in slot order
                for slot in sorted(changed):
                    if changed[slot] == "up":
                        tid = slots.pop(slot)[0]
                        py.touch(TouchEvent("up", tid, 0, 0))
                for slot in sorted(changed):
                    if changed[slot] in ("down", "move"):
                        tid, x, y = slots[slot]
                        gx, gy = native.map_point(transform, info, x, y)
                        pressure, major, minor = raw.get(slot, [None, None, None])
                        py.touch(TouchEvent(changed[slot], tid, gx, gy, pressure, major, minor, frame_us))
            engine.feed_events(events)
            engine.sync()
            self.assertGreater(len(rec.messages), 100)
            self.assertEqual(got, rec.messages)
            self.assertEqual(nat.touches_info(), py.touches_info())
            state = engine.state()
            self.assertTrue(all(t["from_device"] for t in state["touches"]))
        finally:
            engine.close()

    def test_portrait(self):
        self.run_replay(native.make_transform(), 1)

    def test_landscape_with_bar(self):
        # The Duet in landscape (1920 x 1200), the grid under a 100 px bar
        self.run_replay(native.make_transform(rotation=90, screen=(1920, 1200), grid_rect=(0, 100, 1920, 1100)), 2)

    def test_flipped_calibrated(self):
        self.run_replay(native.make_transform(rotation=270, flip_x=True, matrix=(1.02, 0, -0.01, 0, 0.98, 0.01)), 3)

    def test_velocity_from_pressure(self):
        self.run_replay(native.make_transform(), 4, velocity_source="pressure", velocity_in_min=10, velocity_in_max=110)

    def test_velocity_from_size(self):
        self.run_replay(native.make_transform(rotation=90), 5, velocity_source="size", velocity_in_max=50)

    def test_z_from_pressure_ramps(self):
        self.run_replay(native.make_transform(), 6, ramps=True, z_source="pressure", z_smooth=40)

    def test_z_area_to_cc(self):
        self.run_replay(native.make_transform(rotation=90), 7, ramps=True, z_source="area", z_target="cc", z_cc=2,
                        z_in_max=1500, z_curve=0.6, velocity_source="minor", velocity_in_max=30)

    def test_z_pads_timbre(self):
        self.run_replay(native.make_transform(), 8, ramps=True, surface="handpan", z_source="size",
                        z_target="timbre", z_in_min=5, z_in_max=50, z_smooth=10, mode="channel", channel=1)

    def test_samples(self):
        """The sample ring records every device frame (also before enabling), with the raw values
        and the model's touch."""
        info = native.device_info(7200, 11520, slots=10, resolution=53, pressure_max=127, major_max=255,
                                  minor_max=255, width=True, orientation=(-64, 64))
        engine = native.NativeEngine()
        try:
            inst = Instrument(None, Settings().updated(z_source="pressure"))
            inst.attach_native(engine, send_config=False)
            inst.set_sampling(True)
            engine.set_device_info(info)
            engine.set_transform(native.make_transform())
            frame = [(ABS_MT_SLOT, 3), (ABS_MT_TRACKING_ID, 7), (ABS_MT_POSITION_X, 3600), (ABS_MT_POSITION_Y, 5760),
                     (ABS_MT_PRESSURE, 40), (ABS_MT_TOUCH_MAJOR, 9), (ABS_MT_TOUCH_MINOR, 6),
                     (ABS_MT_WIDTH_MAJOR, 12), (ABS_MT_ORIENTATION, -5)]
            events = [(10, 0, EV_ABS, c, v) for c, v in frame] + [(10, 0, EV_SYN, SYN_REPORT, 0)]
            events += [(10, 10_000, EV_ABS, ABS_MT_PRESSURE, 60), (10, 10_000, EV_SYN, SYN_REPORT, 0)]
            engine.feed_events(events)  # not enabled yet: recorded, not played
            engine.enable(True)
            events = [(11, 0, EV_ABS, ABS_MT_SLOT, 3), (11, 0, EV_ABS, ABS_MT_TRACKING_ID, -1),
                      (11, 0, EV_SYN, SYN_REPORT, 0), (12, 0, EV_ABS, ABS_MT_TRACKING_ID, 8),
                      (12, 0, EV_ABS, ABS_MT_PRESSURE, 80), (12, 0, EV_SYN, SYN_REPORT, 0)]
            engine.feed_events(events)
            inst.touch(TouchEvent("move", 8, 0.1, 0.1))  # not this id: an injected touch, nothing held
            engine.sync()
            samples = inst.read_samples()
            self.assertEqual([(s["kind"], s["id"], s["playing"]) for s in samples],
                             [("down", 7, False), ("move", 7, False), ("up", 7, False), ("down", 8, True),
                              ("move", 8, False)])
            first = samples[0]
            self.assertEqual((first["slot"], first["pressure"], first["touch_major"], first["touch_minor"],
                              first["width_major"], first["width_minor"], first["orientation"],
                              first["raw_x"], first["time"]), (3, 40, 9, 6, 12, None, -5, 3600, 10_000_000))
            self.assertAlmostEqual(first["x"], 0.5)
            down = samples[3]
            self.assertEqual((down["pressure"], down["z"], down["channel_pressure"], down["device"]),
                             (80, 80, 80, True))
            self.assertFalse(samples[4]["device"])
            self.assertEqual(inst.read_samples(), [])
            inst.set_sampling(False)
            inst.touch(TouchEvent("move", 8, 0.1, 0.1))
            engine.sync()
            self.assertEqual(inst.read_samples(), [])
        finally:
            engine.close()


@unittest.skipUnless(available(), "libeasempe not available")
class CalibrationTest(unittest.TestCase):
    """The hands' calibration with the native engine: its touches (the device's and injected
    ones) reach the calibration through the sample ring, nothing plays meanwhile (as on the
    Python path), the engine plays again after it; the debug view's samples still arrive."""

    def hand(self, at):
        """A right hand's three touches (little, middle, thumb), mm on the screen."""
        g = pd.HandGeometry(16.0, 1.0, pd.thumb_offset(1.0), -math.radians(15))
        lx, ly, mx, my, tx, ty = pd.calibration_touches(g)
        return [(at[0] + lx, at[1] + ly), at, (at[0] + tx, at[1] + ty)]

    def run_both(self, inject):
        aspect, height = 1280 / 648, 110.0
        width = aspect * height
        points = self.hand((120.0, 45.0))
        results = []
        for use_native in (False, True):
            got = []
            now = [50.0]
            engine = native.NativeEngine(sink=lambda t, data: got.append(data)) if use_native else None
            rec = RecordingOut()
            try:
                inst = Instrument(None if use_native else rec, Settings().updated(surface="hands", hands_rows=1))
                inst.clock = lambda: now[0]
                inst.set_aspect(aspect)
                inst.set_surface_mm(height, "evdev")
                if engine is not None:
                    inst.attach_native(engine, send_config=False)
                    engine.set_device_info(native.device_info(7200, 11520, slots=10, resolution=53))
                    engine.set_transform(native.make_transform())
                    inst.set_native_enabled(True)
                inst.set_sampling(True)  # the debug view shown meanwhile
                inst.start_calibration()
                if engine is not None and not inject:
                    events = []
                    for slot, (x, y) in enumerate(points):
                        events += [(10, 0, EV_ABS, ABS_MT_SLOT, slot), (10, 0, EV_ABS, ABS_MT_TRACKING_ID, 40 + slot),
                                   (10, 0, EV_ABS, ABS_MT_POSITION_X, round(x / width * 7200)),
                                   (10, 0, EV_ABS, ABS_MT_POSITION_Y, round(y / height * 11520))]
                    engine.feed_events(events + [(10, 0, EV_SYN, SYN_REPORT, 0)])
                    engine.sync()
                else:
                    for i, (x, y) in enumerate(points):
                        inst.touch(TouchEvent("down", i, x / width, y / height))
                    if engine is not None:
                        engine.sync()
                for _ in range(70):
                    now[0] += 0.02
                    inst.poll()
                self.assertFalse(inst.calibrating, (use_native, inject))
                samples = inst.read_samples()
                self.assertGreaterEqual(len([s for s in samples if s["kind"] == "down"]), 3)
                self.assertTrue(all(not s["playing"] for s in samples))
                if engine is not None:
                    engine.sync()
                self.assertEqual(got, [])
                self.assertEqual(rec.messages, [])
                results.append(inst.settings.hands_calibration)
                # Playing again: a new touch on a field
                inst.touch(TouchEvent("down", 77, *inst.pads.point(7)))
                if engine is not None:
                    engine.sync()
                    self.assertTrue(any(m[0] & 0xF0 == 0x90 for m in got))
                    self.assertTrue(engine.state()["enabled"])
                else:
                    self.assertTrue(any(m[0] & 0xF0 == 0x90 for m in rec.messages))
            finally:
                if engine is not None:
                    engine.close()
        for a, b in zip(*results):
            self.assertAlmostEqual(a, b, delta=0.1)
        g = pd.calibration_geometry(results[1])
        self.assertAlmostEqual(g.pitch, 16.0, delta=0.1)
        self.assertAlmostEqual(g.rotate, 15.0, delta=0.5)

    def test_device_touches(self):
        self.run_both(inject=False)

    def test_injected_touches(self):
        self.run_both(inject=True)


@unittest.skipUnless(available(), "libeasempe not available")
class EngineTest(unittest.TestCase):
    def test_enable_and_state(self):
        got = []
        engine = native.NativeEngine(sink=lambda t, data: got.append(data))
        try:
            inst = Instrument(None, Settings())
            inst.attach_native(engine, send_config=False)
            inst.touch(TouchEvent("down", 1, 0.5, 0.5))
            engine.sync()
            self.assertEqual(got, [])  # disabled: ignored
            engine.enable(True)
            inst.touch(TouchEvent("down", 1, 0.5, 0.5))
            engine.sync()
            self.assertEqual(len(got), 4)
            self.assertTrue(inst.poll())
            self.assertEqual([t["id"] for t in inst.touches_info()], [1])
            self.assertEqual(len(inst.midi_log), 4)
            engine.enable(False)  # releases
            engine.sync()
            self.assertEqual(got[-1][0] & 0xF0, 0x80)
            self.assertEqual(inst.touches_info(), [])
            self.assertEqual(inst.detach_native(), engine)
            self.assertIsNone(inst.native)
        finally:
            engine.close()

    def test_threaded(self):
        got = []
        engine = native.NativeEngine(sink=lambda t, data: got.append(data))
        try:
            engine.start()
            inst = Instrument(None, Settings())
            inst.attach_native(engine)
            engine.enable(True)
            for k in range(50):
                inst.touch(TouchEvent("down", k % 5, 0.1 * (k % 9), 0.5))
            engine.sync()
            stats = engine.stats()
            self.assertTrue(stats["running"])
            self.assertEqual(stats["midi_sent"], len(got))
            inst.stop()
            engine.stop()
            self.assertFalse(engine.stats()["running"])
        finally:
            engine.close()

    def test_bad_table(self):
        engine = native.NativeEngine()
        try:
            table, keep = native.build_table(Instrument().grid, Settings())
            table.size = 3
            with self.assertRaises(native.NativeError):
                native._check(native.load().easempe_set_table(engine.handle, table), "set_table")
            with self.assertRaises(native.NativeError):
                engine.set_transform(rotation=45)
        finally:
            engine.close()


@unittest.skipUnless(available(), "libeasempe not available")
class ScreenFitBridgeTest(unittest.TestCase):
    """The bridge applies the screen fit: the Qt fallback switches the device's touches off and
    the grid's own input on; the mapped mode offsets the transform by the window's position."""

    def test_fallback(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtGui import QGuiApplication
        except ImportError:
            self.skipTest("no PySide6")
        from ease_mpe.qt_bridge import EaseBridge
        from ease_mpe.screenfit import MODE_DEVICE, MODE_MAPPED, MODE_QT, Geometry
        QGuiApplication.instance() or QGuiApplication([])
        got = []
        engine = native.NativeEngine(device="/nonexistent/event99", sink=lambda t, data: got.append(data))
        try:
            inst = Instrument(None, Settings())
            inst.attach_native(engine, send_config=False)
            bridge = EaseBridge(inst)
            bridge._tick()
            self.assertTrue(bridge.nativeInput)
            bridge.set_fit(MODE_QT, Geometry((0, 0, 640, 800), (0, 0, 1280, 800)), "window not fullscreen")
            self.assertFalse(bridge.nativeInput)
            self.assertFalse(engine.device_input)
            self.assertIn("window not fullscreen", bridge.statusText)
            # Qt's touches play through the engine
            engine.enable(True)
            bridge.touchDown(1, 0.5, 0.5)
            engine.sync()
            self.assertEqual(len(got), 4)
            calls = []
            engine.set_transform = lambda **kw: calls.append(kw)
            bridge.setGridGeometry(0, 50, 640, 700, 640, 800)
            bridge.set_fit(MODE_MAPPED, Geometry((100, 20, 640, 800), (0, 0, 1280, 800), True), "mapped")
            self.assertTrue(engine.device_input)
            self.assertEqual(calls[-1]["screen"], (1280, 800))
            self.assertEqual(calls[-1]["grid_rect"], (100, 70, 640, 700))
            bridge.set_fit(MODE_DEVICE, Geometry((0, 0, 1280, 800), (0, 0, 1280, 800)), "")
            self.assertTrue(bridge.nativeInput)
            self.assertEqual(calls[-1]["screen"], (640, 800))
            bridge.detach()
        finally:
            engine.close()


@unittest.skipUnless(available(), "libeasempe not available")
class AppTest(unittest.TestCase):
    """The standalone app with and without the native engine: the same scripted touches give the
    same MIDI and the same touches in the dump (headless, and offscreen with the window)."""

    TOUCHES = ["--touch", "down id=1 cell=2,1", "--touch", "glide id=1 cell=3,1 fx=0.3 ms=60 steps=4",
               "--touch", "down id=2 cell=5,3", "--touch", "move id=2 cell=5,3 fy=0.9"]

    PAD_TOUCHES = {
        "drums": ["--touch", "down id=1 cell=1,1 fx=0.8 fy=0.3", "--touch", "glide id=1 cell=1,1 ms=60 steps=4",
                  "--touch", "down id=2 cell=3,2"],
        "handpan": ["--touch", "down id=1 cell=0,0", "--touch", "down id=2 cell=4,0 fx=0.9",
                    "--touch", "glide id=2 cell=4,0 fx=0.2 fy=0.8 ms=60 steps=4", "--touch", "down id=3 x=0.5 y=0.02"],
        "hands": ["--touch", "down id=1 cell=7,0", "--touch", "down id=2 cell=13,0 fx=0.9 fy=0.2",
                  "--touch", "glide id=2 cell=13,0 fx=0.1 fy=0.9 ms=60 steps=4",
                  "--touch", "down id=3 cell=26,0 fx=1.1"],
    }

    def run_app(self, extra, tmp, name, touches=None):
        import json
        import os
        import subprocess
        import sys
        midi = os.path.join(tmp, f"{name}.txt")
        dump = os.path.join(tmp, f"{name}.json")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        result = subprocess.run([sys.executable, "-m", "ease_mpe", "--no-alsa", "--touch-delay", "0.2",
                                 "--touch-gap", "0.02", "--quit-when-done", "--midi-out-file", midi, "--dump", dump,
                                 *(self.TOUCHES if touches is None else touches), *extra], cwd=root, env=env, capture_output=True, text=True,
                                timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(midi) as f, open(dump) as g:
            return f.read().splitlines(), json.load(g)["touches"]

    def compare(self, extra, touches=None, count=2, least=80):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            py_midi, py_touches = self.run_app(extra, tmp, "py", touches)
            nat_midi, nat_touches = self.run_app(extra + ["--native"], tmp, "native", touches)
        self.assertGreater(len(py_midi), least)
        self.assertEqual(nat_midi, py_midi)
        self.assertEqual(nat_touches, py_touches)
        self.assertEqual(len(nat_touches), count)

    def test_pads_headless(self):
        self.compare(["--no-gui", "--mode", "drums", "--pad-angle-cc", "75"], self.PAD_TOUCHES["drums"], 2, 60)
        self.compare(["--no-gui", "--mode", "handpan", "--handpan-slap", "39", "--pad-bend", "radial"],
                     self.PAD_TOUCHES["handpan"], 3, 60)
        self.compare(["--no-gui", "--mode", "hands", "--scale", "17-TET", "--pad-bend", "horizontal",
                      "--map", "pressure:z:10-90:smooth=30"], self.PAD_TOUCHES["hands"], 3, 50)

    def test_pads_offscreen_window(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("no PySide6")
        self.compare(["--size", "1280x800", "--mode", "handpan", "--handpan-scale", "D Kurd 12", "--handpan-slap", "39",
                      "--pad-velocity", "distance"], self.PAD_TOUCHES["handpan"], 3, 60)
        self.compare(["--size", "1280x800", "--mode", "hands", "--hands-assign", "mirror", "--hands-rows", "4",
                      "--pad-velocity", "distance", "--map", "area:z:50-90:curve=1.4:smooth=80"],
                     self.PAD_TOUCHES["hands"], 3, 50)

    def test_headless(self):
        self.compare(["--no-gui"])

    def test_offscreen_window(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("no PySide6")
        self.compare(["--size", "800x480"])

    def test_offscreen_touch_debug(self):
        """The debug overlay shown (sampling on) and a Z mapping: the same MIDI both ways."""
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("no PySide6")
        self.compare(["--size", "1280x800", "--touch-debug", "--map", "pressure:z:0-80:smooth=20"])


NO_SERVER = {"JACK_DEFAULT_SERVER": "ease-mpe-test-no-such-server",  # jack2
             "PIPEWIRE_REMOTE": "ease-mpe-test-no-such-server"}      # PipeWire's JACK ignores the other


@unittest.skipUnless(available(), "libeasempe not available")
class JackFailureTest(unittest.TestCase):
    """A JACK output that can't open (no server: a server name nobody runs) is reported, not
    silent: the engine's jack_info and the dump say why, the status line warns; nothing crashes."""

    def test_engine(self):
        import os
        saved = {k: os.environ.get(k) for k in NO_SERVER}
        os.environ.update(NO_SERVER)
        try:
            engine = native.NativeEngine(jack=True, jack_retry_ms=50)
            try:
                engine.start()
                inst = Instrument(None, Settings())
                inst.attach_native(engine, send_config=False)
                info = engine.jack_info()
                self.assertFalse(info["active"])
                self.assertLess(info["error"], 0)
                self.assertTrue(info["error_text"])
                self.assertTrue(info["text"].startswith("JACK: no output: "), info["text"])
                self.assertIsNone(info["clock_offset_us"])  # no client: not measured
                self.assertEqual((info["late"], info["off_clock"], info["dropped"]), (0, 0, 0))
                self.assertEqual(inst.dump_state()["jack"], info)
                import time
                time.sleep(0.2)  # the library's retries, in vain
                inst.set_native_enabled(True)
                engine.touch("down", 1, 0.3, 0.3)
                engine.sync()
                self.assertTrue(engine.stats()["running"])
                self.assertFalse(engine.jack_info()["active"])
                inst.detach_native()
            finally:
                engine.close()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertIsNone(native.NativeEngine().jack_info())  # no JACK asked: nothing to report

    def test_texts(self):
        import errno
        self.assertEqual(native.jack_error_text(0), "")
        self.assertEqual(native.jack_error_text(-errno.ENODEV, 0x11),
                         "server not running (status: failure, server failed)")
        self.assertIn("every client name taken", native.jack_error_text(-errno.EBUSY, 0x05))
        self.assertEqual(native.jack_error_text(-errno.ESHUTDOWN), "the server shut down")

    def test_app(self):
        import json
        import os
        import subprocess
        import sys
        import tempfile
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as tmp:
            dump = os.path.join(tmp, "state.json")
            result = subprocess.run([sys.executable, "-m", "ease_mpe", "--no-gui", "--jack", "--touch-delay", "0.2",
                                     "--quit-when-done", "--dump", dump, "--midi-out-file", os.path.join(tmp, "m.txt"),
                                     "--touch", "down id=1 cell=2,1"],
                                    cwd=root, env=dict(os.environ, **NO_SERVER), capture_output=True, text=True,
                                    timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(dump) as f:
                jack = json.load(f)["jack"]
        self.assertFalse(jack["active"])
        self.assertLess(jack["error"], 0)
        warning = [line for line in result.stdout.splitlines() if "JACK: no output: " in line]
        self.assertTrue(warning, result.stdout)
        self.assertIn(jack["error_text"], warning[0])

    def test_watch(self):
        """The status line follows the JACK state; a client that comes gets --jack-connect again."""
        from types import SimpleNamespace

        from ease_mpe import main

        class Engine:
            closed = False
            info = {"active": False, "client": "", "error": -19, "error_text": "server not running",
                    "text": "JACK: no output: server not running"}
            connected: list = []

            def stats(self):
                return {"sched": "SCHED_OTHER", "sched_priority": 0, "realtime": 0, "rt_error": 0, "rt_error_text": "",
                        "jack_sched": "SCHED_FIFO", "jack_sched_priority": 80, "jack_realtime": True}

            def jack_info(self):
                return dict(self.info)

            def connect(self, port):
                self.connected.append(port)

        class Loop:
            pending: list = []

            def call_later(self, seconds, fn):
                self.pending.append(fn)

            def tick(self):
                fn = self.pending.pop(0)
                fn()

        engine, loop, posted = Engine(), Loop(), []
        args = SimpleNamespace(native_device="auto", jack_connect=["synth:in"])
        main.watch_jack(engine, args, loop, posted.append)
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0].startswith("JACK: no output: server not running"), posted[0])
        loop.tick()
        self.assertEqual(len(posted), 1)  # no change: no new line
        engine.info = {"active": True, "client": "ease-mpe-2", "error": 0, "error_text": "",
                       "text": "JACK ease-mpe-2:mpe_out"}
        loop.tick()
        self.assertEqual(len(posted), 2)
        self.assertIn("JACK ease-mpe-2:mpe_out", posted[1])
        self.assertNotIn("no output", posted[1])
        self.assertEqual(engine.connected, ["synth:in"])
        engine.closed = True
        loop.tick()
        self.assertEqual(loop.pending, [])  # stops with the engine


class LoaderTest(unittest.TestCase):
    @unittest.skipUnless(available(), "libeasempe not available")
    def test_struct_layouts(self):
        lib = native.load()
        for name, struct in native.STRUCTS.items():
            self.assertEqual(lib.easempe_sizeof(name.encode()), ctypes.sizeof(struct), name)
        self.assertEqual(lib.easempe_sizeof(b"nothing"), 0)

    def test_candidates(self):
        paths = native.candidates()
        self.assertTrue(any(p.endswith("native/build/libeasempe.so") for p in paths))
        self.assertEqual(paths[-1], "libeasempe.so.2")


if __name__ == "__main__":
    unittest.main()


class AbiSizeTest(unittest.TestCase):
    """The header's struct sizes per data model (the table holds pointers; the pad extras took
    reserved space): clang's cross targets, syntax only."""

    def test_data_models(self):
        import os
        import shutil
        import subprocess
        import tempfile
        clang = shutil.which("clang")
        if clang is None:
            self.skipTest("no clang")
        include = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "native", "include")
        source = """#include <stddef.h>
#include "easempe.h"
_Static_assert(sizeof(easempe_table) == (sizeof(void *) == 8 ? 368 : _Alignof(double) == 8 ? 360 : 352), "table");
_Static_assert(offsetof(easempe_table, pad_extras) == offsetof(easempe_table, expression) + sizeof(void *), "x");
_Static_assert(offsetof(easempe_table, pad_extras) % sizeof(void *) == 0, "aligned");
_Static_assert(sizeof(easempe_pad_extra) == 232, "pad_extra");
_Static_assert(offsetof(easempe_table, glide) == offsetof(easempe_table, pad_extras) + sizeof(void *), "glide");
_Static_assert(sizeof(easempe_glide) == 1104, "glide size");
_Static_assert(sizeof(easempe_pad) == 64 && sizeof(easempe_pad_settings) == 88, "pad");
_Static_assert(sizeof(easempe_touch_state) == 144, "touch_state");
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "abi.c")
            with open(path, "w") as f:
                f.write(source)
            for target in ("x86_64-linux-gnu", "aarch64-linux-gnu", "armv7-linux-gnueabihf", "i686-linux-gnu"):
                r = subprocess.run([clang, f"--target={target}", "-ffreestanding", "-fsyntax-only", "-I", include,
                                    path], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{target}: {r.stderr}")
