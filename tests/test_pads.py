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
        scales = list(pd.HANDPAN_SCALES) + ["C3 | D3 E3 G3 A3 C4 D4 E4 G4 A4 C5 D5 E5 | F3 G3 B3 C5 D5 E5 F5 G5"]
        for name in scales:
            for aspect in (0.6, 0.66, 1.0, 1.3, 1.6, 1.76, 2.0):
                s = Settings().updated(surface="handpan", handpan_scale=name, handpan_slap=39)
                surface = pd.handpan_surface(s, aspect)
                fields = [p for p in surface.pads if p.drawn]
                cx, cy, r, ry = surface.pan
                self.assertEqual(r, ry)  # round unless handpan_fill
                self.assertEqual(surface.pads[-1].kind, "slap")
                self.assertEqual(fields[0].kind, "ding")
                # The fields don't overlap: no point of a field's edge lies in another field
                for a in fields:
                    edge = [a.surface_point(a.rx * math.cos(k * math.pi / 18), a.ry * math.sin(k * math.pi / 18))
                            for k in range(36)]
                    for b in fields:
                        if a is not b:
                            self.assertFalse(any(b.contains(*b.local(x, y)) for x, y in edge),
                                             (name, aspect, a.label, b.label))
                    # The fields stay on the surface; the ring and ding inside the pan
                    m = min(a.rx, a.ry) - 1e-9
                    self.assertTrue(0 <= a.cx - m and a.cx + m <= aspect and 0 <= a.cy - m and a.cy + m <= 1)
                    if a.kind in ("ding", "tone"):
                        self.assertLess(math.hypot(a.cx - cx, a.cy - cy) + max(a.rx, a.ry), r)
                    if a.kind == "bottom" and math.hypot(a.cx - cx, a.cy - cy) > r:  # beside the pan
                        self.assertGreater(math.hypot(a.cx - cx, a.cy - cy) - a.rx, r)
                # The ring goes up the scale in the zigzag: the first ring note lowest on the screen
                ring = [p for p in fields if p.kind == "tone"]
                self.assertGreater(ring[0].cy, ring[-1].cy)

    def test_handpan_touch_targets(self):
        """The smallest field at 800 x 480, 1280 x 800 and in portrait (the grid area under the
        bars) is a good finger target (>= 44 px across)."""
        for w, h in ((800, 400), (1280, 726), (800, 1206), (480, 720)):
            for scale in ("D Kurd 12", "C3 | D3 E3 G3 A3 C4 D4 E4 G4 A4 C5 D5 E5 | F3 G3 B3 C5 D5 E5 F5 G5"):
                s = Settings().updated(surface="handpan", handpan_scale=scale)
                surface = pd.handpan_surface(s, w / h)
                smallest = min(2 * min(p.rx, p.ry) * h for p in surface.pads)
                self.assertGreaterEqual(smallest, 44, (w, h, scale))

    def test_handpan_screen_use(self):
        """The pan fills the window's smaller side; bottom notes beside it, in portrait above and
        below it; handpan_fill stretches the pan along the long side."""
        s = Settings().updated(surface="handpan", handpan_scale="D Kurd 12")
        wide = pd.handpan_surface(s, 1280 / 726)
        self.assertGreater(2 * wide.pan[3], 0.98)
        bottom = [p for p in wide.pads if p.kind == "bottom"]
        self.assertEqual(sorted(p.cx < wide.pan[0] for p in bottom), [False, True, True])
        self.assertTrue(all(abs(p.cy - 0.5) < 0.3 for p in bottom))
        self.assertGreater(min(p.rx for p in bottom), 0.15)  # big targets
        tall = pd.handpan_surface(s, 800 / 1206)
        self.assertTrue(all(abs(p.cy - 0.5) > tall.pan[3] for p in tall.pads if p.kind == "bottom"))
        filled = pd.handpan_surface(s.updated(handpan_fill=True), 1280 / 726)
        self.assertGreater(filled.pan[2], 1.1 * filled.pan[3])
        self.assertEqual(filled.pan[3], wide.pan[3])
        upright = pd.handpan_surface(s.updated(handpan_fill=True, handpan_scale="D Kurd"), 800 / 1206)
        self.assertGreater(upright.pan[3], 1.1 * upright.pan[2])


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


class HitTest(unittest.TestCase):
    """The hit test: active areas larger than the drawn fields, split by the weighted distance;
    the shoulder; the nearest field within hit_max; the edge's expression beyond the edge."""

    def surface(self, scale=1.35, hit_max=1.8, background=True):
        # Two circles side by side (radii 0.1 and 0.2, a gap of 0.1) and a background disc
        pads = [pd.Pad(0, 60, 0.4, 0.5, 0.1, 0.1), pd.Pad(1, 62, 0.8, 0.5, 0.2, 0.2)]
        if background:
            pads.append(pd.Pad(2, 39, 0.6, 0.5, 0.45, 0.45, background=True, drawn=False))
        return pd.PadSurface("handpan", 2.0, pads, None, scale, hit_max)

    def index(self, surface, px, py):
        got = surface.hit(px / surface.aspect, py)
        return None if got is None else got[0].index

    def test_enlarged_and_weighted(self):
        sf = self.surface()
        self.assertEqual(self.index(sf, 0.53, 0.5), 0)   # 1.3 radii from the small one: its area
        self.assertEqual(self.index(sf, 0.4, 0.37), 0)   # above it, in the enlarged zone
        # The gap 0.5..0.6: split where the distances in radii are equal (0.5 + 0.1 / 3)
        self.assertEqual(self.index(sf, 0.532, 0.5), 0)
        self.assertEqual(self.index(sf, 0.535, 0.5), 1)
        # Without enlargement the gap is the background's
        self.assertEqual(self.index(self.surface(scale=1.0), 0.53, 0.5), 2)

    def test_background_and_reach(self):
        sf = self.surface()
        self.assertEqual(self.index(sf, 0.6, 0.75), 2)    # in the background, outside the areas
        self.assertEqual(self.index(sf, 1.08, 0.5), 1)    # 1.4 radii: outside the background, within hit_max
        self.assertIsNone(self.index(sf, 1.2, 0.5))      # 2 radii: beyond hit_max
        self.assertIsNone(self.index(self.surface(hit_max=1.0), 1.08, 0.5))  # hit_max off
        no_bg = self.surface(background=False)
        self.assertEqual(self.index(no_bg, 0.6, 0.75), 1)  # no shoulder: the nearest (1.6 radii of the big one)

    def test_handpan_edges(self):
        """Just outside the rim the field beside it plays; the shoulder slaps; with the defaults
        the edge's expression only a margin beyond the drawn edge."""
        inst, out = play({"surface": "handpan", "handpan_slap": 39, "pad_timbre_edge": 100}, 1280 / 726)
        sf = inst.pads
        cx, cy, r, _ = sf.pan
        top = min((p for p in sf.pads if p.kind == "tone"), key=lambda p: p.cy)
        # Radially outwards from the top field, just outside the rim
        dx, dy = top.cx - cx, top.cy - cy
        k = (r * 1.01) / math.hypot(dx, dy)
        inst.touch(TouchEvent("down", 1, (cx + dx * k) / sf.aspect, cy + dy * k))
        t = inst.touches_info()[0]
        self.assertEqual(t["pad"], top.index)
        self.assertGreater(t["distance"], 1.0)  # beyond the drawn edge and the margin: the edge's CC74
        self.assertEqual((t["expression"], t["timbre"]), (1.0, 100))
        # The shoulder between two fields' areas, near the rim: the slap
        inst.touch(TouchEvent("down", 2, (cx + 0.985 * r) / sf.aspect, cy - 0.04))
        self.assertEqual(inst.touches_info()[1]["note"], 39)
        # A slide into the neighbour's area keeps the note
        inst.touch(TouchEvent("move", 1, *sf.point(top.index - 1)))
        self.assertEqual(inst.touches_info()[0]["note"], top.note)

    def test_timbre_margin(self):
        """The edge's CC74 a fixed margin outside the drawn field: below it at the drawn edge."""
        inst, out = play({"surface": "handpan", "pad_timbre_edge": 100}, 1.6)
        sf = inst.pads
        m = 0.025  # the default, of the shorter side (the height, 1)
        self.assertEqual(sf.timbre_margin, m)
        ding = sf.pads[0]
        r = ding.rx
        inst.touch(TouchEvent("down", 1, *sf.point(0, 1.0, 0.5)))  # the drawn edge
        t = inst.touches_info()[0]
        self.assertEqual((t["distance"], t["expression"]), (1.0, round(r / (r + m), 4)))
        self.assertEqual(t["timbre"], round(100 * r / (r + m)))
        self.assertLess(t["timbre"], 100)
        inst.touch(TouchEvent("move", 1, *sf.point(0, 0.5 + (r + m) / (2 * r), 0.5)))  # edge + margin
        t = inst.touches_info()[0]
        self.assertEqual((t["expression"], t["timbre"]), (1.0, 100))
        inst.touch(TouchEvent("move", 1, *sf.point(0, 0.5, 0.5 + 1.2 * (r + m) / (2 * r))))  # beyond: the max
        t = inst.touches_info()[0]
        self.assertEqual((t["expression"], t["timbre"]), (1.0, 100))
        self.assertGreater(t["distance"], 1.2)  # the raw distance goes on
        # In portrait the shorter side is the width
        self.assertAlmostEqual(pd.build_surface(inst.settings, 0.6).timbre_margin, 0.6 * m)

    def test_timbre_margin_zero(self):
        """Margin 0: the edge's CC74 at the drawn edge (as before the margin)."""
        inst, out = play({"surface": "handpan", "pad_timbre_edge": 100, "pad_timbre_margin": 0}, 1.0)
        sf = inst.pads
        inst.touch(TouchEvent("down", 1, *sf.point(0, 1.0, 0.5)))
        inst.touch(TouchEvent("down", 2, *sf.point(1, 0.5, 0.8)))
        t = inst.touches_info()
        self.assertEqual([x["timbre"] for x in t], [100, round(100 * 0.6)])
        self.assertEqual([x["expression"] for x in t], [1.0, 0.6])
        inst.touch(TouchEvent("move", 1, *sf.point(0, 0.5 + 0.65, 0.5)))  # 1.3 radii: clamped
        t = inst.touches_info()[0]
        self.assertEqual((t["distance"], t["expression"], t["timbre"]), (1.3, 1.0, 100))

    def test_timbre_margin_rect(self):
        """A rectangle: the max norm on the enlarged rectangle (the corner as the edge)."""
        inst, out = play({"surface": "drums", "drum_columns": 1, "drum_rows": 1, "drum_gap": 0.5,
                          "pad_timbre_edge": 100, "pad_timbre_margin": 0.1}, 1.0)
        pad = inst.pads.pads[0]
        self.assertEqual(pad.rx, pad.ry)
        r = pad.rx
        inst.touch(TouchEvent("down", 1, *inst.pads.point(0, 1.0, 1.0)))  # the drawn corner
        self.assertEqual(inst.touches_info()[0]["timbre"], round(100 * r / (r + 0.1)))
        with self.assertRaises(SettingsError):
            Settings().updated(pad_timbre_margin=-0.01)
        with self.assertRaises(SettingsError):
            Settings().updated(pad_timbre_margin=0.3)

    def test_curve(self):
        """pad_curve shapes the expression's distance: e ** curve."""
        for curve, want in ((2.0, 25), (0.5, 71), (1.0, 50)):
            inst, out = play({"surface": "handpan", "pad_timbre_edge": 100, "pad_timbre_margin": 0,
                              "pad_curve": curve}, 1.0)
            inst.touch(TouchEvent("down", 1, *inst.pads.point(0, 0.75, 0.5)))  # half way to the edge
            self.assertEqual(inst.touches_info()[0]["timbre"], want, curve)
        inst, out = play({"surface": "handpan", "pad_timbre_edge": 100, "pad_curve": 2.0}, 1.0)
        r, m = inst.pads.pads[0].rx, inst.pads.timbre_margin
        inst.touch(TouchEvent("down", 1, *inst.pads.point(0, 1.0, 0.5)))  # the drawn edge, with the margin
        self.assertEqual(inst.touches_info()[0]["timbre"], round(100 * (r / (r + m)) ** 2))

    def test_drum_gaps(self):
        s = {"surface": "drums", "drum_columns": 2, "drum_rows": 1, "drum_gap": 0.2}
        inst, out = play(s, 2.0)
        self.assertEqual(inst.pads.hit(0.499, 0.5)[0].index, 0)  # the gap: the nearest pad
        self.assertEqual(inst.pads.hit(0.501, 0.5)[0].index, 1)
        self.assertEqual(inst.pads.hit(0.25, 0.005)[0].index, 0)  # the window's edge
        inst, out = play({**s, "drum_hit_scale": 1}, 2.0)
        self.assertIsNone(inst.pads.hit(0.499, 0.5))

    def test_outline(self):
        sf = self.surface()
        outline = sf.hit_outline(0, 8)
        self.assertEqual(len(outline), 8)
        right = outline[0]  # towards the big one: the split at 0.5 + 0.1 / 3
        self.assertAlmostEqual(right[0], 0.5 + 0.1 / 3, places=3)
        self.assertAlmostEqual(outline[2][1], 0.5 + 0.135, places=3)  # downwards: 1.35 radii
        self.assertEqual(sf.hit_outline(2), [])


class PlayTest(unittest.TestCase):
    def test_distance_to_cc74(self):
        inst, out = play({"surface": "drums", "drum_columns": 2, "drum_rows": 1, "drum_gap": 0,
                          "pad_timbre_margin": 0})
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
                          "pad_angle_cc": 75, "pad_timbre_centre": 127, "pad_timbre_edge": 0,
                          "pad_timbre_margin": 0})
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
                              "pad_bend_range": 2, "pad_timbre_margin": 0})
            inst.touch(TouchEvent("down", 1, *inst.pads.point(0)))
            inst.touch(TouchEvent("move", 1, *inst.pads.point(0, *point)))
            t = inst.touches_info()[0]
            self.assertAlmostEqual(t["bend_semitones"], 2 * sign, places=2, msg=mode)
            self.assertAlmostEqual(t["pitch"], 36 + 2 * sign, places=2)

    def test_handpan_slap_and_gaps(self):
        inst, out = play({"surface": "handpan", "handpan_slap": 39}, 1.6)
        cx, cy, r, _ = inst.pads.pan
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
