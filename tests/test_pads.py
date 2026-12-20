# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The pad surfaces (pads.py) and their play (instrument.py): the drum grid, the handpan layout
and scales, the hit test of every shape, the expression from the distance and the angle."""

import math
import unittest

from ease_mpe import pads as pd
from ease_mpe.instrument import Instrument
from ease_mpe.output import RecordingOut
from ease_mpe.settings import Settings, SettingsError
from ease_mpe.touch import TouchEvent


def play(settings, aspect=1.0):
    out = RecordingOut()
    inst = Instrument(out, Settings().updated(**settings))
    inst.set_aspect(aspect)
    return inst, out


class LayoutTest(unittest.TestCase):
    def test_drum_grid(self):
        s = Settings().updated(surface="drums")
        surface = pd.drum_surface(s, 1.6)
        self.assertEqual(len(surface.pads), 16)
        first, last = surface.pads[0], surface.pads[-1]
        self.assertEqual((first.note, first.label), (36, "Kick"))
        self.assertEqual((last.note, surface.pads[2].label), (51, "Snare"))
        self.assertLess(first.cx, surface.pads[1].cx)       # to the right
        self.assertGreater(first.cy, surface.pads[4].cy)    # then upwards (y from the top)
        self.assertAlmostEqual(first.cx, 0.2)
        notes = pd.drum_surface(s.updated(drum_notes="36 38"), 1.0).pads
        self.assertEqual([p.note for p in notes[:3]], [36, 38, None])
        self.assertEqual(notes[2].role, "silent")
        high = pd.drum_surface(s.updated(drum_base=120), 1.0).pads
        self.assertEqual((high[7].note, high[8].note), (127, None))

    def test_zigzag(self):
        # 8 ring notes: the lowest left of the bottom, then right, alternating upwards
        angles = pd.zigzag(8)
        self.assertLess(angles[0], 0)
        self.assertAlmostEqual(angles[1], -angles[0])
        self.assertTrue(all(abs(a) <= abs(b) + 1e-9 for a, b in zip(angles, angles[1:])))
        self.assertAlmostEqual(abs(angles[-1]), math.pi - math.pi / 8)
        # 7: the lowest at the bottom
        self.assertAlmostEqual(pd.zigzag(7)[0], 0.0)

    def test_scales(self):
        self.assertEqual(pd.parse_handpan("D Kurd"), (50, [57, 58, 60, 62, 64, 65, 67, 69], []))
        self.assertEqual(pd.parse_handpan("kurd"), pd.parse_handpan("D Kurd"))
        self.assertEqual(pd.parse_handpan("D3 A3 C4 D4")[0], 50)
        self.assertEqual(pd.parse_handpan("D Kurd 12")[2], [53, 55, 72])
        for bad in ("D3 | A3", "D3 E3 | A3 B3 C4", "X9 | A3 B3 C4", ""):
            with self.assertRaises(pd.HandpanError):
                pd.parse_handpan(bad)
        with self.assertRaises(SettingsError):
            Settings().updated(handpan_scale="D3 | A3")
        for name in pd.HANDPAN_SCALES:
            pd.parse_handpan(name)

    def test_handpan_layout(self):
        for name in pd.HANDPAN_SCALES:
            for aspect in (0.6, 1.0, 1.6, 1.76):
                s = Settings().updated(surface="handpan", handpan_scale=name, handpan_slap=39)
                surface = pd.handpan_surface(s, aspect)
                fields = [p for p in surface.pads if p.drawn]
                cx, cy, r = surface.pan
                self.assertEqual(surface.pads[-1].kind, "slap")
                self.assertEqual(fields[0].kind, "ding")
                # The fields don't overlap: no field's centre lies in another field
                for a in fields:
                    for b in fields:
                        if a is not b:
                            self.assertFalse(b.contains(*b.local(a.cx, a.cy)), (name, aspect, a.label, b.label))
                    # The fields stay on the surface; the ring and ding inside the pan
                    self.assertTrue(0 <= a.cx - min(a.rx, a.ry) and a.cx + min(a.rx, a.ry) <= aspect)
                    if a.kind in ("ding", "tone"):
                        self.assertLess(math.hypot(a.cx - cx, a.cy - cy) + max(a.rx, a.ry), r)
                # The ring goes up the scale in the zigzag: the first ring note lowest on the screen
                ring = [p for p in fields if p.kind == "tone"]
                self.assertGreater(ring[0].cy, ring[-1].cy)

    def test_handpan_touch_targets(self):
        """The smallest field at 800 x 480 and 1280 x 800 (the grid area under the bars) is a
        good finger target (>= 44 px across)."""
        for w, h in ((800, 400), (1280, 726)):
            s = Settings().updated(surface="handpan", handpan_scale="D Kurd 12")
            surface = pd.handpan_surface(s, w / h)
            smallest = min(2 * min(p.rx, p.ry) * h for p in surface.pads)
            self.assertGreaterEqual(smallest, 44, (w, h))


class ShapeTest(unittest.TestCase):
    def test_contains(self):
        rect = pd.Pad(0, 36, 0.5, 0.5, 0.2, 0.1, 0.0, pd.SHAPE_RECT)
        self.assertTrue(rect.contains(0.199, 0.099))
        self.assertFalse(rect.contains(0.201, 0))
        rounded = pd.Pad(0, 36, 0.5, 0.5, 0.2, 0.1, 0.0, pd.SHAPE_ROUNDED, 0.05)
        self.assertFalse(rounded.contains(0.199, 0.099))  # the corner is cut
        self.assertTrue(rounded.contains(0.199, 0.04))
        ellipse = pd.Pad(0, 36, 0.5, 0.5, 0.2, 0.1, 0.0, pd.SHAPE_ELLIPSE)
        self.assertTrue(ellipse.contains(0.199, 0))
        self.assertFalse(ellipse.contains(0.15, 0.08))

    def test_rotated(self):
        # A long ellipse turned by 90 degrees (clockwise): long along y on the screen
        p = pd.Pad(0, 36, 0.5, 0.5, 0.3, 0.05, math.pi / 2, pd.SHAPE_ELLIPSE)
        self.assertTrue(p.contains(*p.local(0.5, 0.75)))
        self.assertFalse(p.contains(*p.local(0.75, 0.5)))
        self.assertEqual(tuple(round(v, 9) for v in p.surface_point(*p.local(0.6, 0.7))), (0.6, 0.7))


class PlayTest(unittest.TestCase):
    def test_distance_to_cc74(self):
        inst, out = play({"surface": "drums", "drum_columns": 2, "drum_rows": 1, "drum_gap": 0})
        pad = inst.pads.pads[0]
        inst.touch(TouchEvent("down", 1, *inst.pads.point(0)))        # the centre: CC74 0
        inst.touch(TouchEvent("down", 2, *inst.pads.point(1, 0.75)))  # half way to the edge: 64
        self.assertEqual([t["timbre"] for t in inst.touches_info()], [0, 64])
        self.assertEqual(out.messages[1], bytes([0xB1, 74, 0]))
        self.assertEqual(out.messages[3], bytes([0x91, 36, 100]))
        # Moving after the strike: CC74 follows on the note's channel, no bend
        inst.touch(TouchEvent("move", 1, *inst.pads.point(0, 0.5, 1.0)))
        self.assertEqual(out.messages[-1], bytes([0xB1, 74, 127]))
        self.assertEqual(inst.touches_info()[0]["bend"], 8192)
        self.assertEqual(pad.note, 36)
        self.assertEqual(inst.lit(), {(0, 0): "held", (1, 0): "held"})

    def test_velocity_and_angle(self):
        inst, out = play({"surface": "drums", "drum_columns": 1, "drum_rows": 1, "pad_velocity": "distance",
                          "pad_angle_cc": 75, "pad_timbre_centre": 127, "pad_timbre_edge": 0})
        inst.touch(TouchEvent("down", 1, *inst.pads.point(0, 0.5, 1.0)))  # the top edge: soft, angle 1/4 turn
        msgs = out.messages
        self.assertEqual(msgs[1], bytes([0xB1, 74, 0]))            # the direction swapped: edge 0
        self.assertEqual(msgs[3], bytes([0xB1, 75, 32]))           # 90 degrees: 127 / 4
        self.assertEqual(msgs[4], bytes([0x91, 36, 40]))           # the edge's velocity
        inst.touch(TouchEvent("down", 2, *inst.pads.point(0)))
        self.assertEqual(out.messages[-1][2], 127)                 # the centre's

    def test_bend_modes(self):
        for mode, point, sign in (("vertical", (0.5, 1.0), 1), ("horizontal", (0.0, 0.5), -1),
                                  ("radial", (1.0, 0.5), 1)):
            inst, out = play({"surface": "drums", "drum_columns": 1, "drum_rows": 1, "pad_bend": mode,
                              "pad_bend_range": 2})
            inst.touch(TouchEvent("down", 1, *inst.pads.point(0)))
            inst.touch(TouchEvent("move", 1, *inst.pads.point(0, *point)))
            t = inst.touches_info()[0]
            self.assertAlmostEqual(t["bend_semitones"], 2 * sign, places=2, msg=mode)
            self.assertAlmostEqual(t["pitch"], 36 + 2 * sign, places=2)

    def test_handpan_slap_and_gaps(self):
        inst, out = play({"surface": "handpan", "handpan_slap": 39}, 1.6)
        cx, cy, r = inst.pads.pan
        # The shoulder (in the pan, outside the fields): the slap
        inst.touch(TouchEvent("down", 1, (cx + 0.92 * r) / 1.6, cy))
        self.assertEqual(out.messages[-1], bytes([0x91, 39, 100]))
        # Outside the pan: nothing
        inst.touch(TouchEvent("down", 2, 0.01, 0.01))
        self.assertEqual(len(inst.touches_info()), 1)
        # The ding
        inst.touch(TouchEvent("down", 3, 0.5, 0.5))
        self.assertEqual(out.messages[-1][1], 50)
        inst2, out2 = play({"surface": "handpan"}, 1.6)
        inst2.touch(TouchEvent("down", 1, (cx + 0.92 * r) / 1.6, cy))
        self.assertEqual(out2.messages, [])  # no slap note: the shoulder is silent

    def test_aspect_relayout(self):
        inst, out = play({"surface": "handpan"}, 1.0)
        inst.touch(TouchEvent("down", 1, 0.5, 0.5))
        inst.set_aspect(1.6)
        # Released: the Note Off, then the rest values that differ (CC74 64; the bend is at rest)
        self.assertEqual(out.messages[-2:], [bytes([0x81, 50, 64]), bytes([0xB1, 74, 64])])
        self.assertEqual(inst.touches_info(), [])
        self.assertAlmostEqual(inst.pads.pan[0], 0.8)

    def test_switch_surfaces(self):
        inst, out = play({})
        self.assertIsNone(inst.pads)
        inst.apply_settings(surface="handpan", handpan_scale="F Pygmy")
        self.assertEqual(inst.pads.pads[0].note, 53)
        self.assertEqual(inst.dump_state()["surface"], "handpan")
        inst.apply_settings(surface="keygrid")
        self.assertIsNone(inst.pads)


if __name__ == "__main__":
    unittest.main()
