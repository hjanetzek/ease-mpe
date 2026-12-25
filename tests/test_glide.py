# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Glide steps (glide.py): the magnet's curve, each mode's grid, the slew on the events' times,
the keygrid's glide, the pads' bends and the feathers, channel mode, the settings."""

import math
import unittest

from ease_mpe import glide as gl
from ease_mpe import tunings as tn
from ease_mpe.instrument import Instrument
from ease_mpe.mpe_out import bend_value
from ease_mpe.output import RecordingOut
from ease_mpe.scaler import SCALES
from ease_mpe.settings import Settings, SettingsError
from ease_mpe.touch import DOWN, MOVE, TouchEvent

ROW0 = 1 - 0.5 / 6  # the bottom row's centre (the default 6 rows)


def play(aspect=1.0, **changes):
    out = RecordingOut()
    inst = Instrument(out, Settings().updated(**changes))
    inst.set_aspect(aspect)
    return inst, out


def grid(**changes):
    s = Settings().updated(**changes)
    scale = tn.find_scale(s.scale, s)
    return gl.grid(s, scale, tn.retuning(s, s.tonic), s.tonic)


class ShapeTest(unittest.TestCase):
    def test_ends(self):
        for t in (0.0, 0.1, 0.49, 0.5, 0.7, 1.0):
            self.assertEqual(gl.shape(t, 0.0), t)
            self.assertEqual(gl.shape(t, 1.0), 0.0 if t < 0.5 else 1.0)

    def test_soft(self):
        m = 0.5
        z = gl.DEAD_ZONE * (1 - m)  # 0.1
        self.assertEqual(gl.shape(0.05, m), 0.05)       # the dead zone: unchanged
        self.assertEqual(gl.shape(1 - 0.05, m), 1 - 0.05)
        self.assertLess(gl.shape(0.3, m), 0.3)          # pulled towards the lower step
        self.assertGreater(gl.shape(0.7, m), 0.7)       # towards the upper one
        self.assertAlmostEqual(gl.shape(0.5, m), 0.5)
        self.assertAlmostEqual(gl.shape(0.3, m), z + (0.5 - z) * ((0.3 - z) / (0.5 - z)) ** 2)
        values = [gl.shape(k / 200, m) for k in range(201)]
        self.assertEqual(values, sorted(values))        # monotone
        for k in range(101):
            self.assertAlmostEqual(gl.shape(k / 100, m), 1 - gl.shape(1 - k / 100, m))


class GridTest(unittest.TestCase):
    def test_relative(self):
        g = grid(glide_quantize="quarter")
        self.assertIsNone(g.reference)
        self.assertEqual(len(g.steps), 24)
        self.assertEqual(gl.quantize(g, 60.3, 60.0), (60.5, 1))
        self.assertEqual(gl.quantize(g, 59.8, 60.0), (60.0, 0))
        self.assertEqual(gl.quantize(g, 61.1, 60.0)[0], 61.0)
        self.assertEqual(gl.quantize(g, 60.1, 59.86)[0], 59.86)  # from a tuned touch-down pitch
        self.assertEqual(len(grid(glide_quantize="sixth").steps), 36)
        self.assertEqual(len(grid(glide_quantize="semitone").steps), 12)
        e = grid(glide_quantize="edo:5")
        self.assertAlmostEqual(gl.quantize(e, 61.3, 60.0)[0], 62.4)
        self.assertIsNone(grid())

    def test_scale(self):
        g = grid(glide_quantize="scale")  # C major from C
        self.assertEqual(g.reference, 60.0)
        self.assertEqual(g.steps, (0, 2, 4, 5, 7, 9, 11))
        self.assertEqual(gl.quantize(g, 61.4, 60.0)[0], 62.0)
        self.assertEqual(gl.quantize(g, 64.4, 60.0)[0], 64.0)
        self.assertEqual(gl.quantize(g, 64.6, 60.0)[0], 65.0)
        self.assertEqual(gl.quantize(g, 47.2, 60.0)[0], 47.0)  # B below
        # Tuned: the degrees as the tuning plays them
        ji = grid(glide_quantize="scale", tuning="just 5-limit")
        self.assertAlmostEqual(ji.steps[2], 4 - 0.13686, places=5)
        self.assertAlmostEqual(gl.quantize(ji, 63.7, 60.0)[0], 64 - 0.13686, places=5)
        # A microtonal scale: its own steps
        bp = grid(glide_quantize="scale", scale="Bohlen-Pierce")
        self.assertEqual(len(bp.steps), 13)
        self.assertAlmostEqual(bp.period, 12 * math.log2(3))

    def test_tuning(self):
        g = grid(glide_quantize="tuning:shruti 22", tuning_root=62)
        self.assertEqual((len(g.steps), g.reference, g.period), (22, 62.0, 12.0))
        self.assertAlmostEqual(g.steps[1], 0.9022, places=4)   # 256/243
        self.assertAlmostEqual(g.steps[2], 1.1173, places=4)   # 16/15
        self.assertAlmostEqual(gl.quantize(g, 63.05, 62.0)[0], 62 + 1.1173, places=4)
        t = grid(glide_quantize="tuning", tuning="pythagorean", tonic="D", tuning_reference_hz=415)
        self.assertAlmostEqual(t.reference, 62 + 12 * math.log2(415 / 440))
        self.assertEqual(len(t.steps), 12)
        equal = grid(glide_quantize="tuning")  # 12-TET: semitones from the tonic
        self.assertEqual(gl.quantize(equal, 60.6, equal.reference)[0], 61.0)

    def test_settings(self):
        s = Settings()
        self.assertEqual((s.glide_quantize, s.glide_magnet, s.glide_slew_ms), ("off", 1.0, 10.0))
        self.assertEqual(s.updated(glide_quantize="EDO:31").glide_quantize, "edo:31")
        self.assertEqual(s.updated(glide_quantize="Tuning:shruti 22").glide_quantize, "tuning:shruti 22")
        for bad in ({"glide_quantize": "edo:0"}, {"glide_quantize": "edo:x"}, {"glide_quantize": "tuning:nope"},
                    {"glide_quantize": "wobbly"}, {"glide_magnet": 1.5}, {"glide_slew_ms": 60}):
            with self.subTest(bad=bad), self.assertRaises(SettingsError):
                s.updated(**bad)
        self.assertEqual(Settings.from_state(s.updated(glide_quantize="sixth").state()).glide_quantize, "sixth")


class SlewTest(unittest.TestCase):
    def test_slew_on_times(self):
        g = gl.Grid(tuple(range(12)), 12.0, None, 1.0, 10.0)
        f = gl.Follower(g, 60.0, 1_000_000)
        self.assertEqual(f.follow(g, 60.4, 1_004_000), 60.0)            # the same step
        self.assertAlmostEqual(f.follow(g, 60.6, 1_008_000), 60.4)      # a new step: 4 ms of 10
        self.assertAlmostEqual(f.follow(g, 60.6, 1_008_000), 60.4)      # no time: no move
        self.assertAlmostEqual(f.follow(g, 60.7, 1_011_000), 60.7)      # 3 ms more
        self.assertEqual(f.follow(g, 60.7, 1_020_000), 61.0)            # there: the grid again
        self.assertEqual(f.follow(g, 60.9, 1_021_000), 61.0)
        # Back down while slewing: from where it is, at the new distance's rate
        self.assertAlmostEqual(f.follow(g, 59.4, 1_026_000), 61 - 2 * 5 / 10)
        no_slew = gl.Grid(tuple(range(12)), 12.0, None, 1.0, 0.0)
        f = gl.Follower(no_slew, 60.0, 0)
        self.assertEqual(f.follow(no_slew, 60.6, 1), 61.0)


class PlayTest(unittest.TestCase):
    def test_off_is_continuous(self):
        inst, _ = play(in_tune=0.0)
        self.assertIsNone(inst.glide)
        inst.touch(TouchEvent(DOWN, 1, 0.5 / 12, ROW0, time=0))
        inst.touch(TouchEvent(MOVE, 1, 0.8 / 12, ROW0, time=8000))
        self.assertIsNone(inst.touches[1].glide)
        self.assertAlmostEqual(inst.touches[1].pitch, 48.3)

    def test_keygrid_hard_steps(self):
        inst, out = play(glide_quantize="semitone", glide_slew_ms=0, in_tune=0.0)
        inst.touch(TouchEvent(DOWN, 1, 0.5 / 12, ROW0, time=0))
        pitches = []
        for k in range(1, 25):
            inst.touch(TouchEvent(MOVE, 1, (0.5 + k * 0.1) / 12, ROW0, time=k * 8000))
            pitches.append(inst.touches[1].pitch)
        self.assertEqual(sorted(set(pitches)), [48.0, 49.0, 50.0])
        self.assertEqual(pitches[3], 48.0)   # 0.4: still C3
        self.assertEqual(pitches[4], 49.0)   # 0.5: the next step
        self.assertEqual(inst.touches[1].bend, bend_value(50 - 48, 48))

    def test_in_tune_band_first(self):
        """The in-tune band acts first: a quarter-tone grid sees its flat band, then steps."""
        inst, _ = play(glide_quantize="quarter", glide_slew_ms=0, in_tune=0.4)
        inst.touch(TouchEvent(DOWN, 1, 0.5 / 12, ROW0, time=0))
        inst.touch(TouchEvent(MOVE, 1, 0.68 / 12, ROW0, time=1000))  # inside the band: the note
        self.assertEqual(inst.touches[1].pitch, 48.0)
        inst.touch(TouchEvent(MOVE, 1, 0.95 / 12, ROW0, time=2000))  # band output 48.4166: a quarter up
        self.assertEqual(inst.touches[1].pitch, 48.5)

    def test_vibrato_in_dead_zone(self):
        inst, _ = play(glide_quantize="semitone", glide_magnet=0.5, glide_slew_ms=0, in_tune=0.0)
        inst.touch(TouchEvent(DOWN, 1, 0.5 / 12, ROW0, time=0))
        for k, dx in enumerate((0.05, -0.05, 0.08, -0.03)):
            inst.touch(TouchEvent(MOVE, 1, (0.5 + dx) / 12, ROW0, time=(k + 1) * 8000))
            self.assertAlmostEqual(inst.touches[1].pitch, 48 + dx, places=9)
        inst.touch(TouchEvent(MOVE, 1, 0.8 / 12, ROW0, time=50000))  # pulled back towards C3
        self.assertLess(inst.touches[1].pitch, 48.3)
        self.assertGreater(inst.touches[1].pitch, 48.1)

    def test_slew_in_the_instrument(self):
        inst, _ = play(glide_quantize="semitone", glide_slew_ms=10, in_tune=0.0)
        inst.touch(TouchEvent(DOWN, 1, 0.5 / 12, ROW0, time=0))
        inst.touch(TouchEvent(MOVE, 1, 1.2 / 12, ROW0, time=5000))
        self.assertAlmostEqual(inst.touches[1].pitch, 48.5)
        inst.touch(TouchEvent(MOVE, 1, 1.2 / 12, ROW0, time=20000))
        self.assertEqual(inst.touches[1].pitch, 49.0)

    def test_pads(self):
        """A pad bend steps; without a bend the steps don't apply (the pitch stays the pad's)."""
        inst, _ = play(surface="drums", pad_bend="horizontal", pad_bend_range=4, glide_quantize="semitone",
                       glide_slew_ms=0)
        pad = inst.pads.pads[0]
        x, y = inst.pads.point(0)
        inst.touch(TouchEvent(DOWN, 1, x, y, time=0))
        self.assertIsNotNone(inst.touches[1].glide)
        inst.touch(TouchEvent(MOVE, 1, x + pad.rx / inst.aspect * 0.4, y, time=8000))  # 1.6 semitones
        self.assertEqual(inst.touches[1].pitch, pad.note + 2.0)
        plain, _ = play(surface="drums", glide_quantize="semitone")
        plain.touch(TouchEvent(DOWN, 1, x, y, time=0))
        self.assertIsNone(plain.touches[1].glide)

    def test_feather(self):
        inst, _ = play(1280 / 648, surface="thunder", thunder_feather_bend=2, glide_quantize="quarter",
                       glide_slew_ms=0)
        pads = inst.pads
        feather = next(p for p in pads.pads if p.axis is not None and p.note is not None)
        x, y = pads.point(feather.index)
        inst.touch(TouchEvent(DOWN, 1, x, y, time=0))
        for k in range(1, 8):
            fx = 0.5 + 0.04 * k
            inst.touch(TouchEvent(MOVE, 1, *pads.point(feather.index, fx, 0.5), time=k * 8000))
            pitch = inst.touches[1].pitch
            self.assertAlmostEqual((pitch - feather.note) * 2, round((pitch - feather.note) * 2))

    def test_channel_mode(self):
        inst, out = play(glide_quantize="semitone", glide_slew_ms=0, in_tune=0.0, mode="channel", channel=0)
        inst.touch(TouchEvent(DOWN, 1, 0.5 / 12, ROW0, time=0))
        out.clear()
        inst.touch(TouchEvent(MOVE, 1, 1.3 / 12, ROW0, time=8000))
        self.assertEqual(out.calls[0], ("pitch_bend", 0, bend_value(1.0, 2)))

    def test_scale_in_key(self):
        """In-key: a glide over the cells steps through the degrees."""
        inst, _ = play(glide_quantize="scale", scale="31-TET", layout="in-key", row_offset=13, row_unit="steps",
                       glide_slew_ms=0, in_tune=0.0)
        self.assertEqual(SCALES["31-TET"].degrees, 31)
        inst.touch(TouchEvent(DOWN, 1, 0.5 / 12, ROW0, time=0))
        inst.touch(TouchEvent(MOVE, 1, 1.7 / 12, ROW0, time=8000))
        self.assertAlmostEqual(inst.touches[1].pitch, 48 + 12 / 31)


if __name__ == "__main__":
    unittest.main()
