# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The hands surface (pads.py "The hands"): the two mirrored five-finger clusters per row, the
notes of each assignment and row offset (also pentatonic and 17-TET), the fit to the window, the
hit test between fingers and rows, the play (the microtonal detune), the calibration's geometry,
the settings and the command line."""

import math
import os
import tempfile
import unittest

from ease_mpe import main as app
from ease_mpe import pads as pd
from ease_mpe.control import Controller
from ease_mpe.instrument import Instrument
from ease_mpe.mpe_out import bend_value
from ease_mpe.output import RecordingOut
from ease_mpe.scaler import SCALES, parse_note_name
from ease_mpe.settings import Settings, SettingsError
from ease_mpe.touch import DOWN, MOVE, TouchEvent

# The surface of a 1280 x 800 window under the settings bar (two rows of it) and the status line
DUET = 1280 / 648


def hands(aspect=DUET, **changes) -> pd.PadSurface:
    return pd.hands_surface(Settings().updated(surface="hands", **changes), aspect)


def names(surface, row=0) -> list[list[str]]:
    """The note names of a row: [left, right], each thumb to little."""
    fields = surface.pads[row * 10:row * 10 + 10]
    return [[p.label for p in fields[:5]], [p.label for p in fields[5:]]]


def screen_order(row_names) -> list[str]:
    """A row's names from left to right on the screen."""
    left, right = row_names
    return left[::-1] + right


def extent(p: pd.Pad, margin=0.0) -> tuple[float, float]:
    """The half extents on the screen of a rotated ellipse (enlarged by margin)."""
    c, s = math.cos(p.angle), math.sin(p.angle)
    rx, ry = p.rx + margin, p.ry + margin
    return math.hypot(rx * c, ry * s), math.hypot(rx * s, ry * c)


def outline(p: pd.Pad, n=48) -> list[tuple[float, float]]:
    return [p.surface_point(p.rx * math.cos(2 * math.pi * k / n), p.ry * math.sin(2 * math.pi * k / n))
            for k in range(n)]


class LayoutTest(unittest.TestCase):
    def test_order_and_mirror(self):
        """Pads in the order row, hand (left, right), finger (thumb .. little); the left hand the
        mirror image of the right about the surface's middle."""
        for changes in ({}, {"hands_rows": 4, "hands_spread": 3, "hands_arc": 2, "hands_thumb": 0.5},
                        {"hands_calibration": (0.3, 0.05, 0.0, 0.0, -0.25, 0.18)}):
            surface = hands(**changes)
            rows = surface.pads and len(surface.pads) // 10
            self.assertEqual(len(surface.groups), 2 * rows)
            for r in range(rows):
                left, right = surface.pads[r * 10:r * 10 + 5], surface.pads[r * 10 + 5:r * 10 + 10]
                for a, b in zip(left, right):
                    self.assertAlmostEqual(a.cx + b.cx, surface.aspect, places=9)
                    self.assertAlmostEqual(a.cy, b.cy, places=9)
                    self.assertAlmostEqual(a.angle, -b.angle, places=9)
                    self.assertEqual((a.rx, a.ry), (b.rx, b.ry))
                # The right hand: the thumb innermost and lowest, the middle finger highest, the
                # little finger outermost; the fingers left to right
                thumb, index, middle, ring, little = right
                self.assertTrue(thumb.cx < index.cx < middle.cx < ring.cx < little.cx, changes)
                if not changes:
                    self.assertEqual(min(right, key=lambda p: p.cy), middle)
                    self.assertEqual(max(right, key=lambda p: p.cy), thumb)
                    self.assertGreater(little.cy, ring.cy)
                    self.assertLess(thumb.angle, 0)  # the thumb leans inwards, the little finger outwards
                    self.assertGreater(little.angle, 0)
                self.assertLess(little.rx, middle.rx)
                group = surface.groups[2 * r + 1]
                self.assertEqual((group["row"], group["hand"], group["fields"]),
                                 (r, "right", list(range(r * 10 + 5, r * 10 + 10))))
            # Row 0 at the bottom
            if rows > 1:
                self.assertGreater(surface.pads[0].cy, surface.pads[10].cy)

    def test_consecutive(self):
        """Ascending left to right: left little .. thumb degrees 1-5, right thumb .. little 6-10."""
        surface = hands()
        self.assertEqual(screen_order(names(surface)), "C3 D3 E3 F3 G3 A3 B3 C4 D4 E4".split())
        self.assertEqual(screen_order(names(surface, 2)), "C5 D5 E5 F5 G5 A5 B5 C6 D6 E6".split())
        self.assertEqual([p.role for p in surface.pads[:10]].count("tonic"), 2)
        self.assertEqual(surface.pads[4].role, "tonic")  # the left little finger: C3
        self.assertEqual(surface.pads[4].degree, 0)
        self.assertEqual(surface.pads[9].degree, 2)       # E4
        minor = hands(scale="minor pentatonic", tonic="A")
        self.assertEqual(screen_order(names(minor)), "A3 C4 D4 E4 G4 A4 C5 D5 E5 G5".split())
        self.assertEqual(names(minor, 1)[0][4], "A4")  # the octave: 5 degrees up

    def test_mirror(self):
        """Two five-finger positions, ascending left to right in each hand, the left an octave
        below the right."""
        surface = hands(hands_assign="mirror")
        self.assertEqual(screen_order(names(surface)), "C3 D3 E3 F3 G3 C4 D4 E4 F4 G4".split())
        minor = hands(hands_assign="mirror", scale="minor pentatonic", tonic="A")
        self.assertEqual(screen_order(names(minor)), "A3 C4 D4 E4 G4 A4 C5 D5 E5 G5".split())

    def test_mirror_symmetric(self):
        """Each hand from the thumb outwards degrees 1-5, the left an octave lower: the same
        fingering plays the same degrees."""
        surface = hands(hands_assign="mirror-symmetric")
        left, right = names(surface)
        self.assertEqual(left, "C3 D3 E3 F3 G3".split())
        self.assertEqual(right, "C4 D4 E4 F4 G4".split())
        self.assertEqual(Settings().updated(hands_assign="symmetric").hands_assign, "mirror-symmetric")

    def test_microtonal(self):
        """17-TET: the fields' pitches are the scale's steps (a MIDI note and a detune), all
        different; the octave is 17 degrees."""
        s = Settings().updated(surface="hands", scale="17-TET")
        surface = pd.hands_surface(s, DUET)
        steps = SCALES["17-TET"].steps
        left, right = surface.pads[:5], surface.pads[5:10]
        order = left[::-1] + right
        for k, pad in enumerate(order):
            self.assertAlmostEqual(pad.pitch, 48 + steps[k], places=4)
            self.assertLessEqual(abs(pad.detune), 5000)
        self.assertEqual(len({round(p.pitch, 3) for p in surface.pads}), 30)
        self.assertAlmostEqual(surface.pads[14].pitch - surface.pads[4].pitch, 12.0, places=3)  # row + octave
        self.assertEqual(order[1].label, "C#3-29")

    def test_row_offsets(self):
        major, minor, tet = SCALES["major"], SCALES["minor pentatonic"], SCALES["17-TET"]
        self.assertEqual([pd.row_offset_degrees(major, v) for v in ("octave", "fifth", "fourth", "2")], [7, 4, 3, 2])
        self.assertEqual([pd.row_offset_degrees(minor, v) for v in ("octave", "fifth", "fourth")], [5, 3, 2])
        self.assertEqual([pd.row_offset_degrees(tet, v) for v in ("octave", "fifth", "fourth")], [17, 10, 7])
        self.assertEqual(pd.row_offset_degrees(SCALES["Bohlen-Pierce"], "octave"), 13)
        fifth = hands(hands_row_offset="fifth")
        self.assertEqual(screen_order(names(fifth, 1))[:3], "G3 A3 B3".split())
        self.assertEqual(screen_order(names(fifth, 2))[0], "D4")
        three = hands(hands_row_offset=3)
        self.assertEqual(screen_order(names(three, 1))[0], "F3")
        pent = hands(hands_row_offset="octave", scale="major pentatonic")
        self.assertEqual(screen_order(names(pent, 1))[0], "C4")

    def test_fits_and_sizes(self):
        """Every field (and its faint outline) on the surface; at 1280 x 800 the smallest field
        is a good touch target (>= 44 px across) with 1..4 rows; rows separated more than
        neighbouring fingers; no field overlaps another."""
        for aspect, h in ((DUET, 648), (1280 / 726, 726), (800 / 380, 380), (720 / 1100, 1100), (1.0, 600)):
            for rows in (1, 2, 3, 4):
                for changes in ({}, {"hands_spread": 6, "hands_size": 0.3}, {"hands_arc": 0, "hands_thumb": 2},
                                {"hands_arc": 2, "hands_thumb": 0.5, "hands_spread": 0.8}):
                    surface = hands(aspect, hands_rows=rows, **changes)
                    margin = surface.groups[0]["margin"]
                    for p in surface.pads:
                        hx, hy = extent(p, margin)
                        self.assertTrue(-1e-9 <= p.cx - hx and p.cx + hx <= aspect + 1e-9, (aspect, rows, changes))
                        self.assertTrue(-1e-9 <= p.cy - hy and p.cy + hy <= 1 + 1e-9, (aspect, rows, changes))
                    if aspect == DUET:
                        self.assertGreaterEqual(surface.smallest_field() * h, 44, (rows, changes))
                    for a in surface.pads:
                        edge = outline(a)
                        for b in surface.pads:
                            if a is not b and abs(a.cx - b.cx) < 3 * a.ry and abs(a.cy - b.cy) < 3 * a.ry:
                                self.assertFalse(any(b.contains(*b.local(x, y)) for x, y in edge),
                                                 (aspect, rows, changes, a.label, b.label))
        # The default fills a 1280 x 800 window's height with three rows
        surface = hands()
        top = min(p.cy - extent(p)[1] for p in surface.pads)
        bottom = max(p.cy + extent(p)[1] for p in surface.pads)
        self.assertGreater(bottom - top, 0.9)
        # The pitch: hands_size of the shorter side unless that doesn't fit
        one = hands(hands_rows=1)
        self.assertAlmostEqual(one.pads[7].cx - one.pads[6].cx, 0.15, delta=0.01)
        small = hands(hands_rows=1, hands_size=0.1)
        self.assertAlmostEqual(math.hypot(small.pads[7].cx - small.pads[6].cx, small.pads[7].cy - small.pads[6].cy),
                               0.1 * math.hypot(1, pd.HAND_ARC), places=6)

    def test_gaps(self):
        """The gap between the fields of neighbouring rows is larger than between neighbouring
        fingers."""
        surface = hands(hands_rows=2)

        def gap(a, b):
            return min(math.hypot(x0 - x1, y0 - y1) for x0, y0 in outline(a, 90) for x1, y1 in outline(b, 90))
        fingers = min(gap(surface.pads[i], surface.pads[i + 1]) for i in range(5, 9))
        rows = min(gap(a, b) for a in surface.pads[:10] for b in surface.pads[10:])
        self.assertGreater(rows, 1.3 * fingers)

    def test_calibration(self):
        """Three touches of one hand (little, middle, thumb) give back the hand they were taken
        of: the pitch, the tilt, the thumb; a left hand mirrored."""
        g = pd.HandGeometry(0.12, 1.0, (-1.6, -1.4), 0.2)
        touches = pd.calibration_touches(g)
        back = pd.calibration_geometry(touches, 1.0)
        self.assertAlmostEqual(back.pitch, g.pitch)
        self.assertAlmostEqual(back.tilt, g.tilt)
        self.assertAlmostEqual(back.thumb[0], g.thumb[0])
        self.assertAlmostEqual(back.thumb[1], g.thumb[1])
        lx, ly, mx, my, tx, ty = touches
        left = pd.calibration_geometry((-lx + 0.5, ly + 0.3, -mx + 0.5, my + 0.3, -tx + 0.5, ty + 0.3), 1.0)
        self.assertAlmostEqual(left.pitch, g.pitch)
        self.assertAlmostEqual(left.thumb[1], g.thumb[1])
        default = pd.HandGeometry(0.15, 1.0, pd.thumb_offset(1.0))
        same = pd.calibration_geometry(pd.calibration_touches(default))
        self.assertAlmostEqual(same.tilt, 0.0)
        self.assertAlmostEqual(same.thumb[0], -1.85)
        # In the settings: the layout takes its pitch from the touches (shrunk to fit as ever)
        s = Settings().updated(surface="hands", hands_rows=1, hands_calibration=pd.calibration_touches(
            pd.HandGeometry(0.1, 1.0, pd.thumb_offset(1.0))))
        surface = pd.hands_surface(s, DUET)
        self.assertAlmostEqual(surface.pads[7].cx - surface.pads[6].cx, 0.1, places=6)
        self.assertEqual(Settings().updated(hands_calibration="1 2 3 4 5 6").hands_calibration, (1, 2, 3, 4, 5, 6))
        self.assertIsNone(Settings().updated(hands_calibration="none").hands_calibration)
        with self.assertRaises(SettingsError):
            Settings().updated(hands_calibration="1 2 3")


class HitTest(unittest.TestCase):
    def test_between_fingers(self):
        """Between two neighbouring fingers the enlarged areas split the gap (the nearest in its
        radii); with the drawn fields only the gap is silent."""
        surface = hands()
        for i in (6, 7, 8):
            a, b = surface.pads[i], surface.pads[i + 1]
            mid = ((a.cx + b.cx) / 2 / surface.aspect, (a.cy + b.cy) / 2)
            got = surface.hit(*mid)
            self.assertIsNotNone(got)
            self.assertIn(got[0].index, (i, i + 1))
            # A little towards a: a
            x = (0.6 * a.cx + 0.4 * b.cx) / surface.aspect
            self.assertEqual(surface.hit(x, 0.6 * a.cy + 0.4 * b.cy)[0].index, i)
        drawn = hands(hands_hit_scale=1.0)
        a, b = drawn.pads[6], drawn.pads[7]
        self.assertIsNone(drawn.hit((a.cx + b.cx) / 2 / drawn.aspect, (a.cy + b.cy) / 2))

    def test_between_rows(self):
        """Just outside a field towards the row above it still plays (its active area); the
        fields of the next row get theirs."""
        surface = hands(hands_rows=2)
        for i in range(10):
            low = surface.pads[i]
            # Above the field's top (in its frame) by a fifth of its radius
            x, y = low.surface_point(0, -1.2 * low.ry)
            self.assertEqual(surface.hit(x / surface.aspect, y)[0].index, i)
            high = surface.pads[i + 10]
            x, y = high.surface_point(0, 1.2 * high.ry)
            self.assertEqual(surface.hit(x / surface.aspect, y)[0].index, i + 10)

    def test_scripted_cells(self):
        """cell=I,0 addresses field I: row * 10 + hand * 5 + finger."""
        inst = Instrument(RecordingOut(), Settings().updated(surface="hands"))
        inst.set_aspect(DUET)
        x, y = Controller(inst, None).position({"cell": [17, 0]})
        pad = inst.pads.pads[17]
        self.assertAlmostEqual(x * inst.aspect, pad.cx)
        self.assertAlmostEqual(y, pad.cy)
        self.assertEqual(pad.label, "C5")  # row 1, the right middle finger


class PlayTest(unittest.TestCase):
    def play(self, **changes):
        out = RecordingOut()
        inst = Instrument(out, Settings().updated(surface="hands", **changes))
        inst.set_aspect(DUET)
        return inst, out

    def test_note_and_expression(self):
        inst, out = self.play(pad_velocity="distance")
        pad = inst.pads.pads[7]
        x, y = inst.pads.point(7)
        inst.touch(TouchEvent(DOWN, 1, x, y))
        t = inst.touches[1]
        self.assertEqual((t.note, t.pad, t.velocity, t.timbre), (60, 7, 127, 0))
        # Out to the drawn edge (CC74 rises) and the margin outside it (127)
        x, y = pad.surface_point(pad.rx, 0)
        inst.touch(TouchEvent(MOVE, 1, x / inst.aspect, y))
        self.assertGreater(inst.touches[1].timbre, 80)
        x, y = pad.surface_point(pad.rx + inst.pads.timbre_margin, 0)
        inst.touch(TouchEvent(MOVE, 1, x / inst.aspect, y))
        self.assertEqual(inst.touches[1].timbre, 127)
        self.assertEqual(inst.lit()[(7, 0)], "held")
        self.assertEqual(inst.lit()[(14, 0)], "sounding")  # row 1's left little finger: C4 too

    def test_detune(self):
        """17-TET: the note starts bent by the field's detune; a pad bend adds to it."""
        inst, out = self.play(scale="17-TET", pad_bend="horizontal", pad_bend_range=1)
        pad = inst.pads.pads[1]  # the left ring finger: step 3 of 17
        self.assertNotEqual(pad.detune, 0)
        x, y = inst.pads.point(1)
        inst.touch(TouchEvent(DOWN, 1, x, y))
        t = inst.touches[1]
        self.assertAlmostEqual(t.pitch, pad.pitch)
        self.assertEqual(t.bend, bend_value(pad.detune / 10000, inst.midi.bend_range))
        self.assertEqual(inst.lit()[(1, 0)], "held")
        bend = [m for m in out.messages if m[0] & 0xF0 == 0xE0][-1]
        self.assertEqual(bend[1] | bend[2] << 7, t.bend)
        x2, y2 = pad.surface_point(pad.rx / 2, 0)
        inst.touch(TouchEvent(MOVE, 1, x2 / inst.aspect, y2))
        self.assertAlmostEqual(inst.touches[1].pitch, pad.pitch + 0.5, places=6)


class SettingsTest(unittest.TestCase):
    def test_values(self):
        s = Settings()
        self.assertEqual((s.hands_assign, s.hands_row_offset, s.hands_rows, s.hands_hit_scale),
                         ("consecutive", "octave", 3, 1.35))
        self.assertEqual(s.updated(hands_row_offset=5).hands_row_offset, "5")
        self.assertEqual(s.updated(hands_row_offset="7.0").hands_row_offset, "7")
        self.assertEqual(s.updated(hands_row_offset="Fifth").hands_row_offset, "fifth")
        for bad in ({"hands_row_offset": "sixth"}, {"hands_row_offset": 0}, {"hands_row_offset": 2.5},
                    {"hands_rows": 5}, {"hands_assign": "random"}, {"hands_size": 0.5}, {"hands_spread": 0.1},
                    {"hands_arc": 3}, {"hands_thumb": 0}, {"hands_hit_scale": 0.5}):
            with self.assertRaises(SettingsError, msg=bad):
                s.updated(**bad)

    def test_state_and_command_line(self):
        """The hands' options on the command line, saved and loaded; an older state (5) gets the
        defaults."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            args = app.parse_args(["--settings", path, "--mode", "hands", "--hands-assign", "mirror",
                                   "--hands-row-offset", "fifth", "--hands-rows", "2", "--hands-size", "0.12",
                                   "--hands-spread", "2.5", "--hands-arc", "0.5", "--hands-thumb", "1.5",
                                   "--hands-hit-scale", "1.5", "--hands-show-degrees"])
            s = app.load_settings(args)
            self.assertEqual((s.surface, s.hands_assign, s.hands_row_offset, s.hands_rows, s.hands_size,
                              s.hands_spread, s.hands_arc, s.hands_thumb, s.hands_hit_scale, s.hands_show_degrees),
                             ("hands", "mirror", "fifth", 2, 0.12, 2.5, 0.5, 1.5, 1.5, True))
            from ease_mpe import app_settings
            app_settings.save(path, s.updated(hands_calibration=(0.3, 0.05, 0, 0, -0.25, 0.18)).state())
            loaded = app.load_settings(app.parse_args(["--settings", path, "--hands-rows", "4"]))
            self.assertEqual((loaded.hands_assign, loaded.hands_rows, loaded.hands_calibration),
                             ("mirror", 4, (0.3, 0.05, 0, 0, -0.25, 0.18)))
        old = Settings().state()
        old["version"] = 5
        for key in [k for k in old["settings"] if k.startswith("hands_")]:
            del old["settings"][key]
        self.assertEqual(Settings.from_state(old), Settings())

    def test_degrees_display_only(self):
        """hands_show_degrees only changes the drawing: held notes play on."""
        inst = Instrument(RecordingOut(), Settings().updated(surface="hands"))
        inst.set_aspect(DUET)
        inst.touch(TouchEvent(DOWN, 1, *inst.pads.point(3)))
        inst.apply_settings(hands_show_degrees=True)
        self.assertIn(1, inst.touches)
        self.assertEqual(parse_note_name(inst.pads.pads[3].label), inst.touches[1].note)


if __name__ == "__main__":
    unittest.main()
