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
from ease_mpe.touch import DOWN, MOVE, UP, TouchEvent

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
        for changes in ({}, {"hands_rotate": 0},
                        {"hands_rows": 4, "hands_spread": 3, "hands_arc": 2, "hands_thumb": 0.5},
                        {"hands_rotate": 40, "hands_spread": 0, "hands_row_fan": 3},
                        {"hands_calibration": (30, 5, 0.0, 0.0, -25, 18)}):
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
                if changes.get("hands_rotate", 0) < 40:
                    self.assertTrue(thumb.cx < index.cx < middle.cx < ring.cx < little.cx, changes)
                else:
                    self.assertTrue(index.cx < middle.cx < ring.cx < little.cx, changes)
                if changes == {"hands_rotate": 0}:
                    # Upright: the middle finger highest, the little finger below the ring finger
                    self.assertEqual(min(right, key=lambda p: p.cy), middle)
                    self.assertEqual(max(right, key=lambda p: p.cy), thumb)
                    self.assertGreater(little.cy, ring.cy)
                    self.assertLess(thumb.angle, 0)  # the thumb leans inwards, the little finger outwards
                    self.assertGreater(little.angle, 0)
                if not changes:
                    # Turned 20 degrees towards the middle: the ring finger highest, the little
                    # finger above the index finger, every field leaning 20 degrees further in
                    self.assertEqual(min(right, key=lambda p: p.cy), ring)
                    self.assertEqual(max(right, key=lambda p: p.cy), thumb)
                    self.assertLess(little.cy, index.cy)
                    self.assertLess(middle.angle, 0)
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
                                {"hands_arc": 2, "hands_thumb": 0.5, "hands_spread": 0.8},
                                {"hands_rotate": 0, "hands_row_fan": 0, "hands_spread": 0},
                                {"hands_rotate": 45, "hands_row_fan": 3, "hands_spread": 0.1},
                                {"hands_rotate": -15, "hands_row_fan": 1}):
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
        # The default fills a 1280 x 800 window's width with three rows (the lowest row's hands
        # far apart) and nearly its height
        surface = hands()
        left = min(p.cx - extent(p)[0] for p in surface.pads)
        right = max(p.cx + extent(p)[0] for p in surface.pads)
        top = min(p.cy - extent(p)[1] for p in surface.pads)
        bottom = max(p.cy + extent(p)[1] for p in surface.pads)
        self.assertGreater(right - left, 0.9 * DUET)
        self.assertGreater(bottom - top, 0.85)
        # The pitch: hands_size of the shorter side unless that doesn't fit
        one = hands(hands_rows=1)
        self.assertAlmostEqual(math.hypot(one.pads[7].cx - one.pads[6].cx, one.pads[7].cy - one.pads[6].cy),
                               0.15 * math.hypot(1, pd.HAND_ARC), places=6)
        self.assertEqual(one.fit["pitch"], 0.15)
        self.assertFalse(one.fit["shrunk"])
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
        # In the settings (mm): the layout takes its pitch from the touches over the surface's
        # height in mm, upright as they were (the rotation ignored)
        s = Settings().updated(surface="hands", hands_rows=1, hands_rotate=30, hands_calibration=pd.calibration_touches(
            pd.HandGeometry(11.0, 1.0, pd.thumb_offset(1.0))))
        surface = pd.hands_surface(s, DUET, 110.0)
        self.assertAlmostEqual(surface.pads[7].cx - surface.pads[6].cx, 0.1, places=6)
        self.assertAlmostEqual(surface.pads[7].cy - surface.pads[6].cy, -0.1 * pd.HAND_ARC, places=6)
        self.assertEqual(Settings().updated(hands_calibration="10 2 0 0 -15 20").hands_calibration,
                         (10, 2, 0, 0, -15, 20))
        self.assertIsNone(Settings().updated(hands_calibration="none").hands_calibration)
        for bad in ("1 2 3", "0.3 0.05 0 0 -0.25 0.18", "10 2 0 0 nan 20"):
            with self.assertRaises(SettingsError, msg=bad):
                Settings().updated(hands_calibration=bad)


class TurnedTest(unittest.TestCase):
    """The hands turned towards each other (hands_rotate), their gap (hands_spread) and the rows'
    fan (hands_row_fan): the thumbs side by side in the highest row, the rows interlocking."""

    def test_gap_and_fan(self):
        """The highest row's innermost fields hands_spread pitches apart; each row below
        hands_row_fan pitches wider."""
        for spread, fan in ((0.3, 2.0), (0.0, 0.0), (1.0, 0.5)):
            surface = hands(hands_spread=spread, hands_row_fan=fan)
            pitch = surface.fit["pitch"]
            gaps = []
            for r in range(3):
                left, right = surface.pads[r * 10:r * 10 + 5], surface.pads[r * 10 + 5:r * 10 + 10]
                inner_right = min(p.cx - extent(p)[0] for p in right)
                inner_left = max(p.cx + extent(p)[0] for p in left)
                gaps.append((inner_right - inner_left) / pitch)
            self.assertAlmostEqual(gaps[2], spread, places=6)
            self.assertAlmostEqual(gaps[1], spread + fan, places=6)
            self.assertAlmostEqual(gaps[0], spread + 2 * fan, places=6)
        # The default: the thumbs of the highest row side by side, a third of a pitch apart
        surface = hands()
        lt, rt = surface.pads[20], surface.pads[25]
        self.assertLess((rt.cx - lt.cx) / surface.fit["pitch"], 1.4)

    def test_turned(self):
        """Turning a hand anticlockwise (the right; the left clockwise) about its palm: the fields
        keep their shape, every field leans further in, the outer fingers rise."""
        upright = pd.HandGeometry(1.0, 1.0, pd.thumb_offset(1.0), 0.0).fields()
        turned = pd.HandGeometry(1.0, 1.0, pd.thumb_offset(1.0), -math.radians(20)).fields()
        for (x0, y0, rx0, ry0, a0), (x1, y1, rx1, ry1, a1) in zip(upright, turned):
            self.assertEqual((rx0, ry0), (rx1, ry1))
            self.assertAlmostEqual(a1, a0 - math.radians(20))
        # The little finger rises against the middle finger, the thumb drops
        self.assertLess(turned[4][1] - turned[2][1], upright[4][1] - upright[2][1])
        self.assertGreater(turned[0][1] - turned[2][1], upright[0][1] - upright[2][1])
        # Distances within the hand stay (a rotation)
        for i in range(5):
            for j in range(5):
                self.assertAlmostEqual(math.dist(upright[i][:2], upright[j][:2]),
                                       math.dist(turned[i][:2], turned[j][:2]))
        self.assertAlmostEqual(pd.HandGeometry(tilt=-math.radians(20)).rotate, 20.0)

    def test_rows_interlock(self):
        """The turned hands' rows in a V interlock: the row step is much smaller than the upright
        rows' of the first build (hands 0.68 pitches apart, no fan), and the fields at 1280 x 800
        are larger with three rows and with four."""
        old = Settings().updated(surface="hands", hands_rotate=0, hands_row_fan=0, hands_spread=0.68)
        new = Settings().updated(surface="hands")
        old_rows, old_offsets = pd.hands_layout(pd.hand_geometry(old), 3, old.hands_spread, old.hands_row_fan)
        new_rows, new_offsets = pd.hands_layout(pd.hand_geometry(new), 3, new.hands_spread, new.hands_row_fan)
        old_step, new_step = old_offsets[0] - old_offsets[1], new_offsets[0] - new_offsets[1]
        self.assertAlmostEqual(old_step, 2.17, delta=0.02)
        self.assertLess(new_step, 0.75 * old_step)
        # Without the fan the turned rows would stack higher than the upright ones
        _, flat = pd.hands_layout(pd.hand_geometry(new), 3, new.hands_spread, 0.0)
        self.assertGreater(flat[0] - flat[1], old_step)
        # The fields (the smallest, the little finger's) at 1280 x 800: about 70 / 53 px before
        for rows, before in ((3, 70.3), (4, 53.4)):
            self.assertAlmostEqual(hands(hands_rows=rows, hands_rotate=0, hands_row_fan=0,
                                         hands_spread=0.68).smallest_field() * 648, before, delta=0.3)
        self.assertGreater(hands(hands_rows=3).smallest_field() * 648, 73)
        self.assertGreater(hands(hands_rows=4).smallest_field() * 648, 62)

    def test_rows_apart(self):
        """Neighbouring rows' fields at least HANDS_ROW_GAP apart (less a sampling tolerance), more
        than the fingers' gap, also turned and fanned."""
        for changes in ({}, {"hands_rotate": 45, "hands_row_fan": 3, "hands_rows": 4}, {"hands_rotate": -15}):
            surface = hands(**changes)
            pitch = surface.fit["pitch"]
            rows = surface.fit["rows"]

            def gap(a, b):
                return min(math.hypot(x0 - x1, y0 - y1) for x0, y0 in outline(a, 90) for x1, y1 in outline(b, 90))
            for r in range(rows - 1):
                low, high = surface.pads[r * 10:r * 10 + 10], surface.pads[r * 10 + 10:r * 10 + 20]
                least = min(gap(a, b) for a in low for b in high if math.dist((a.cx, a.cy), (b.cx, b.cy)) < 3 * pitch)
                self.assertGreater(least / pitch, pd.HANDS_ROW_GAP - 0.03, changes)


class CalibrationTest(unittest.TestCase):
    """The calibration: three touches (little, middle, thumb) of one hand, their roles, the hand,
    the geometry in mm, the procedure (hold, restart, timeout, cancel), the layout from it."""

    def touches(self, pitch=19.0, rotate=10.0, thumb=1.0, left=False, at=(120.0, 40.0)):
        """A hand's three touch points in mm on the screen (little, middle, thumb), its middle
        finger at ``at``."""
        g = pd.HandGeometry(pitch, 1.0, pd.thumb_offset(thumb), -math.radians(rotate))
        lx, ly, mx, my, tx, ty = pd.calibration_touches(g)
        sign = -1 if left else 1
        return [(at[0] + sign * lx, at[1] + ly), at, (at[0] + sign * tx, at[1] + ty)]

    def test_geometry_with_rotation(self):
        """calibration_geometry gives back the pitch, the rotation and the thumb of
        calibration_touches, turned either way; a left hand's touches mirrored the same."""
        for rotate in (-15, 0, 10, 25, 40):
            for thumb in (0.6, 1.0, 1.6):
                g = pd.HandGeometry(18.0, 1.0, pd.thumb_offset(thumb), -math.radians(rotate))
                back = pd.calibration_geometry(pd.calibration_touches(g))
                self.assertAlmostEqual(back.pitch, 18.0)
                self.assertAlmostEqual(back.rotate, rotate)
                # The thumb where it is drawn (pushed away from the index finger if too near)
                self.assertAlmostEqual(back.tips()[0][0], g.tips()[0][0])
                self.assertAlmostEqual(back.tips()[0][1], g.tips()[0][1])

    def test_assign(self):
        """The three points in any order: the middle finger (the widest corner), the thumb and the
        little finger; the hand detected, upright or turned inwards (or a little outwards); with
        the hand given, turned up to 60 degrees either way."""
        for left in (False, True):
            for rotate in (-5, 0, 15, 30, 60):
                for thumb in (0.6, 1.0, 1.6):
                    points = self.touches(rotate=rotate, thumb=thumb, left=left)
                    for order in ((0, 1, 2), (2, 0, 1), (1, 2, 0), (2, 1, 0)):
                        shuffled = [points[i] for i in order]
                        hand, values, roles = pd.assign_calibration(shuffled)
                        self.assertEqual(hand, "left" if left else "right", (rotate, thumb, order))
                        self.assertEqual([shuffled[i] for i in roles], points)
                        g = pd.calibration_geometry(values)
                        self.assertAlmostEqual(g.pitch, 19.0)
                        self.assertAlmostEqual(g.rotate, rotate)
            for rotate in (-40, -15, 45, 60):
                points = self.touches(rotate=rotate, left=left)
                hand = "left" if left else "right"
                got, values, roles = pd.assign_calibration(points[::-1], hand)
                self.assertEqual(got, hand)
                self.assertEqual(roles, (2, 1, 0))
                self.assertAlmostEqual(pd.calibration_geometry(values).rotate, rotate)
        with self.assertRaises(ValueError):
            pd.assign_calibration([(0, 0), (1, 1)])

    def run_calibration(self, inst, points_mm, hold=1.2, step=0.02, ids=(1, 2, 3), up=True):
        """Three downs at points (mm on a surface inst.surface_mm high), held for ``hold`` seconds
        of the instrument's clock (polled), then ups."""
        height = inst.surface_mm or pd.DEFAULT_SURFACE_MM
        width = height * inst.aspect
        for touch_id, (x, y) in zip(ids, points_mm):
            inst.touch(TouchEvent(DOWN, touch_id, x / width, y / height))
        t = 0.0
        while t < hold:
            self.now[0] += step
            t += step
            inst.poll()
        if up:
            for touch_id, (x, y) in zip(ids, points_mm):
                inst.touch(TouchEvent(UP, touch_id, x / width, y / height))
            inst.poll()

    def instrument(self, **changes):
        out = RecordingOut()
        inst = Instrument(out, Settings().updated(surface="hands", **changes))
        inst.set_aspect(DUET)
        self.now = [100.0]
        inst.clock = lambda: self.now[0]
        return inst, out

    def test_procedure(self):
        """Start, three fingers held still a second: done, the calibration saved in the settings
        (mm), the layout from it; no MIDI meanwhile; the fingers lifting after it play nothing."""
        inst, out = self.instrument(hands_rows=1)
        inst.set_surface_mm(110.0, "evdev")
        inst.touch(TouchEvent(DOWN, 9, *inst.pads.point(7)))  # held: ends at the start
        before = len(out.messages)
        inst.start_calibration()
        self.assertEqual(inst.touches, {})
        released = len(out.messages)
        self.assertGreater(released, before)
        self.assertTrue(inst.calibrating)
        self.assertEqual(inst.calibration_info()["phase"], "waiting")
        points = self.touches(pitch=14.0, rotate=12.0, at=(110.0, 50.0))
        self.run_calibration(inst, points)
        self.assertEqual(len(out.messages), released)  # nothing played
        self.assertFalse(inst.calibrating)
        cal = inst.settings.hands_calibration
        self.assertIsNotNone(cal)
        g = pd.calibration_geometry(cal)
        self.assertAlmostEqual(g.pitch, 14.0, delta=0.05)
        self.assertAlmostEqual(g.rotate, 12.0, delta=0.2)
        self.assertIn("right hand, evdev", inst.calibration_note)
        # The layout: the calibrated pitch in surface units, its rotation
        self.assertTrue(inst.pads.fit["calibrated"])
        self.assertAlmostEqual(inst.pads.fit["pitch"], 14.0 / 110.0, delta=0.001)
        self.assertAlmostEqual(inst.pads.fit["rotate"], 12.0, delta=0.2)
        # Playing again
        inst.touch(TouchEvent(DOWN, 4, *inst.pads.point(7)))
        self.assertIn(4, inst.touches)

    def test_hold_restarts_and_waits(self):
        """A finger moving farther than STILL_MM starts the hold over; a fourth finger waits; the
        average is taken over the hold."""
        inst, out = self.instrument()
        inst.start_calibration("right")
        points = self.touches(at=(100.0, 50.0))
        height = pd.DEFAULT_SURFACE_MM
        width = height * DUET
        for i, (x, y) in enumerate(points):
            inst.touch(TouchEvent(DOWN, i, x / width, y / height))
        for _ in range(30):
            self.now[0] += 0.02
            inst.poll()
        self.assertEqual(inst.calibration_info()["phase"], "holding")
        self.assertGreater(inst.calibration_info()["progress"], 0.5)
        x, y = points[1]
        inst.touch(TouchEvent(MOVE, 1, (x + 10) / width, y / height))  # 10 mm: over
        self.assertEqual(inst.calibration_info()["progress"], 0.0)
        inst.touch(TouchEvent(MOVE, 1, x / width, y / height))  # back: over again
        inst.touch(TouchEvent(DOWN, 7, 0.1, 0.1))
        self.assertEqual(inst.calibration_info()["phase"], "waiting")
        inst.touch(TouchEvent(UP, 7, 0.1, 0.1))
        for _ in range(30):
            self.now[0] += 0.02
            inst.poll()
            # A jitter of 1 mm keeps the hold
            inst.touch(TouchEvent(MOVE, 0, (points[0][0] + (_ % 2)) / width, points[0][1] / height))
        self.assertTrue(inst.calibrating)
        for _ in range(25):
            self.now[0] += 0.02
            inst.poll()
        self.assertFalse(inst.calibrating)
        g = pd.calibration_geometry(inst.settings.hands_calibration)
        self.assertAlmostEqual(g.pitch, 19.0, delta=0.5)  # the little finger's jitter averaged in
        self.assertEqual(out.messages, [])

    def test_timeout_cancel_reset(self):
        inst, out = self.instrument()
        inst.start_calibration(timeout=5)
        for _ in range(300):
            self.now[0] += 0.02
            inst.poll()
        self.assertFalse(inst.calibrating)
        self.assertIn("timed out", inst.calibration_note)
        self.assertIsNone(inst.settings.hands_calibration)
        inst.start_calibration()
        inst.cancel_calibration()
        self.assertFalse(inst.calibrating)
        self.assertEqual(inst.calibration_note, "")
        # Leaving the hands cancels it; elsewhere it doesn't start
        inst.start_calibration()
        inst.apply_settings(surface="drums")
        self.assertFalse(inst.calibrating)
        with self.assertRaises(SettingsError):
            inst.start_calibration()
        inst.apply_settings(surface="hands", hands_calibration=(30, 5, 0, 0, -25, 18))
        self.assertTrue(inst.pads.fit["calibrated"])
        inst.reset_calibration()
        self.assertIsNone(inst.settings.hands_calibration)
        self.assertFalse(inst.pads.fit["calibrated"])
        with self.assertRaises(SettingsError):
            inst.start_calibration("both")

    def test_left_hand(self):
        """A left hand's touches: detected, stored as a right hand's (mirrored); the layout the
        same as the right hand's."""
        inst, _ = self.instrument(hands_rows=1)
        inst.start_calibration()
        self.run_calibration(inst, self.touches(pitch=15.0, rotate=18.0, left=True, at=(60.0, 40.0)))
        self.assertIn("left hand", inst.calibration_note)
        left = inst.settings.hands_calibration
        inst2, _ = self.instrument(hands_rows=1)
        inst2.start_calibration("right")
        self.run_calibration(inst2, self.touches(pitch=15.0, rotate=18.0, at=(160.0, 40.0)))
        for a, b in zip(left, inst2.settings.hands_calibration):
            self.assertAlmostEqual(a, b, delta=0.02)

    def test_physical_units(self):
        """The calibration in mm survives the window: the same hand on a surface of another size
        in pixels (or a window resized) has the same size in mm; the surface's size in mm (the
        touch device's resolution or the screen's DPI) turns it into surface units."""
        cal = pd.calibration_touches(pd.HandGeometry(16.0, 1.0, pd.thumb_offset(1.0), -math.radians(15)))
        s = Settings().updated(surface="hands", hands_rows=1, hands_calibration=cal)
        for aspect, height_mm in ((DUET, 110.0), (DUET, 80.0), (1.0, 200.0), (0.6, 300.0)):
            surface = pd.hands_surface(s, aspect, height_mm)
            self.assertFalse(surface.fit["shrunk"], (aspect, height_mm))
            pitch_mm = surface.fit["pitch"] * height_mm
            self.assertAlmostEqual(pitch_mm, 16.0, places=6)
            self.assertAlmostEqual(surface.fit["rotate"], 15.0, places=6)
        # Unknown: DEFAULT_SURFACE_MM
        self.assertAlmostEqual(pd.hands_surface(s, DUET).fit["pitch"], 16.0 / pd.DEFAULT_SURFACE_MM)
        # The instrument lays out again when the size in mm changes
        inst, _ = self.instrument(hands_rows=1, hands_calibration=cal)
        inst.set_surface_mm(100.0)
        self.assertAlmostEqual(inst.pads.fit["pitch"], 0.16)
        inst.set_surface_mm(200.0, "evdev")
        self.assertAlmostEqual(inst.pads.fit["pitch"], 0.08)
        self.assertEqual(inst.mm_source, "evdev")

    def test_rows_that_fit(self):
        """A calibrated hand keeps its size: of the rows asked for as many as fit (the status says
        so), one row too large shrunk."""
        cal = pd.calibration_touches(pd.HandGeometry(18.0, 1.0, pd.thumb_offset(1.0), -math.radians(20)))
        s = Settings().updated(surface="hands", hands_rows=4, hands_calibration=cal)
        fits = {}
        for height_mm in (90.0, 110.0, 160.0, 400.0):
            surface = pd.hands_surface(s, DUET, height_mm)
            fits[height_mm] = surface.fit["rows"]
            self.assertEqual(len(surface.pads), 10 * surface.fit["rows"])
            self.assertAlmostEqual(surface.fit["pitch"] * height_mm, 18.0, places=6)
            self.assertFalse(surface.fit["shrunk"])
            self.assertEqual(surface.fit["requested"], 4)
        self.assertEqual(sorted(fits.values()), list(fits.values()))
        self.assertEqual((fits[90.0], fits[110.0], fits[400.0]), (1, 2, 4))
        tiny = pd.hands_surface(s, DUET, 40.0)
        self.assertEqual(tiny.fit["rows"], 1)
        self.assertTrue(tiny.fit["shrunk"])

    def test_preview(self):
        """While held, the overlay's preview: the fingers named, the derived hand's five fields
        on the touches (the little finger's and the middle finger's fields at their points)."""
        inst, _ = self.instrument()
        inst.start_calibration()
        points = self.touches(pitch=17.0, rotate=10.0, at=(120.0, 60.0))
        height = pd.DEFAULT_SURFACE_MM
        width = height * DUET
        for i, (x, y) in zip((5, 6, 7), points[::-1]):
            inst.touch(TouchEvent(DOWN, i, x / width, y / height))
        info = inst.calibration_info()
        self.assertEqual(info["hand"], "right")
        self.assertEqual([f["finger"] for f in info["fingers"]], ["thumb", "middle", "little"])
        self.assertEqual(len(info["fields"]), 5)
        little, middle = info["fields"][4], info["fields"][2]
        self.assertAlmostEqual(little["cx"], points[0][0] / height, places=6)
        self.assertAlmostEqual(little["cy"], points[0][1] / height, places=6)
        self.assertAlmostEqual(middle["cx"], points[1][0] / height, places=6)
        self.assertAlmostEqual(info["pitch_mm"], 17.0, places=6)
        self.assertAlmostEqual(info["rotate"], 10.0, places=6)

    def test_control_command(self):
        """calibrate over the control socket's commands: start, status, cancel, reset; refused
        off the hands."""
        from ease_mpe.loop import PlainLoop
        inst, _ = self.instrument()
        loop = PlainLoop()
        controller = Controller(inst, loop)
        answers = []

        def run(request):
            controller.handle(request, answers.append)
        run({"cmd": "calibrate", "hand": "left"})
        self.assertTrue(answers[-1]["ok"], answers[-1])
        self.assertEqual(answers[-1]["calibration"]["choice"], "left")
        self.assertTrue(inst.calibrating)
        run({"cmd": "calibrate", "action": "cancel"})
        self.assertFalse(inst.calibrating)
        inst.apply_settings(hands_calibration=(30, 5, 0, 0, -25, 18))
        run({"cmd": "calibrate", "action": "reset"})
        self.assertIsNone(answers[-1]["hands_calibration"])
        run({"cmd": "calibrate", "hand": "both"})
        self.assertFalse(answers[-1]["ok"])
        inst.apply_settings(surface="keygrid")
        run({"cmd": "calibrate"})
        self.assertFalse(answers[-1]["ok"])
        self.assertIn("hands", answers[-1]["error"])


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
        self.assertEqual((s.hands_assign, s.hands_row_offset, s.hands_rows, s.hands_hit_scale, s.hands_rotate,
                          s.hands_row_fan, s.hands_spread), ("consecutive", "octave", 3, 1.35, 20.0, 2.0, 0.3))
        self.assertEqual(s.updated(hands_row_offset=5).hands_row_offset, "5")
        self.assertEqual(s.updated(hands_row_offset="7.0").hands_row_offset, "7")
        self.assertEqual(s.updated(hands_row_offset="Fifth").hands_row_offset, "fifth")
        for bad in ({"hands_row_offset": "sixth"}, {"hands_row_offset": 0}, {"hands_row_offset": 2.5},
                    {"hands_rows": 5}, {"hands_assign": "random"}, {"hands_size": 0.5}, {"hands_spread": -0.1},
                    {"hands_spread": 7}, {"hands_arc": 3}, {"hands_thumb": 0}, {"hands_hit_scale": 0.5},
                    {"hands_rotate": 61}, {"hands_rotate": -16}, {"hands_row_fan": -1}, {"hands_row_fan": 3.5}):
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
                                   "--hands-hit-scale", "1.5", "--hands-show-degrees", "--hands-rotate", "30",
                                   "--hands-row-fan", "1.5"])
            s = app.load_settings(args)
            self.assertEqual((s.surface, s.hands_assign, s.hands_row_offset, s.hands_rows, s.hands_size,
                              s.hands_spread, s.hands_arc, s.hands_thumb, s.hands_hit_scale, s.hands_show_degrees,
                              s.hands_rotate, s.hands_row_fan),
                             ("hands", "mirror", "fifth", 2, 0.12, 2.5, 0.5, 1.5, 1.5, True, 30.0, 1.5))
            from ease_mpe import app_settings
            app_settings.save(path, s.updated(hands_calibration=(30, 5, 0, 0, -25, 18)).state())
            loaded = app.load_settings(app.parse_args(["--settings", path, "--hands-rows", "4"]))
            self.assertEqual((loaded.hands_assign, loaded.hands_rows, loaded.hands_calibration, loaded.hands_rotate),
                             ("mirror", 4, (30, 5, 0, 0, -25, 18), 30.0))
        old = Settings().state()
        old["version"] = 5
        for key in [k for k in old["settings"] if k.startswith("hands_")]:
            del old["settings"][key]
        self.assertEqual(Settings.from_state(old), Settings())
        six = Settings().state()
        six["version"] = 6
        del six["settings"]["hands_rotate"], six["settings"]["hands_row_fan"]
        self.assertEqual(Settings.from_state(six), Settings())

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
