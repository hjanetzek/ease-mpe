# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

import math
import unittest

from ease_mpe.scaler import (IN_SCALE, OUTSIDE, SCALES, SEMITONES, STEPS, TONIC, Scale, ScaleError, Scaler,
                             equal_temperament, note_name)


class ScaleTest(unittest.TestCase):
    def test_major_offsets_and_periods(self):
        major = SCALES["major"]
        self.assertEqual(major.degrees, 7)
        self.assertEqual(major.period, 12)
        self.assertEqual([major.offset(d) for d in range(8)], [0, 2, 4, 5, 7, 9, 11, 12])
        # The next period and below the tonic
        self.assertEqual(major.offset(9), 16)
        self.assertEqual(major.offset(-1), -1)
        self.assertEqual(major.offset(-7), -12)
        # A fractional degree is interpolated
        self.assertAlmostEqual(major.offset(2.5), 4.5)
        self.assertAlmostEqual(major.offset(-0.5), -0.5)

    def test_degree_of(self):
        major = SCALES["major"]
        self.assertEqual(major.degree_of(0), 0)
        self.assertEqual(major.degree_of(12), 0)
        self.assertEqual(major.degree_of(-1), 6)
        self.assertEqual(major.degree_of(16), 2)
        self.assertIsNone(major.degree_of(1))

    def test_17_tet(self):
        tet = equal_temperament("17", 17)
        self.assertEqual(tet.degrees, 17)
        self.assertAlmostEqual(tet.offset(1), 12 / 17)
        self.assertAlmostEqual(tet.offset(17), 12)
        self.assertAlmostEqual(tet.offset(18), 12 + 12 / 17)
        s = Scaler(tet, octave=4, row_offset=7, row_unit=STEPS, key_unit=STEPS)
        self.assertAlmostEqual(s.note(0, 0), 60)
        self.assertAlmostEqual(s.note(0, 1), 60 + 12 / 17)
        # 7 steps of 17-TET per row: about 4.94 semitones
        self.assertAlmostEqual(s.note(1, 0), 60 + 7 * 12 / 17)
        self.assertEqual(s.role(60 + 3 * 12 / 17), IN_SCALE)

    def test_non_octave_period(self):
        bp = SCALES["Bohlen-Pierce"]
        tritave = 12 * math.log2(3)
        self.assertAlmostEqual(bp.period, tritave)
        self.assertAlmostEqual(bp.offset(13), tritave)
        self.assertAlmostEqual(bp.offset(-13), -tritave)
        s = Scaler(bp, octave=4, key_unit=STEPS)
        self.assertEqual(s.role(60 + tritave), TONIC)
        # The octave is not a period of BP
        self.assertEqual(s.role(72), OUTSIDE)

    def test_invalid(self):
        with self.assertRaises(ScaleError):
            Scale("bad", (0,))
        with self.assertRaises(ScaleError):
            Scale("bad", (1, 12))
        with self.assertRaises(ScaleError):
            Scale("bad", (0, 4, 3, 12))
        with self.assertRaises(ScaleError):
            Scaler(row_unit="cents")


class ScalerTest(unittest.TestCase):
    def test_chromatic_fourths(self):
        s = Scaler(SCALES["major"], tonic=0, octave=4, row_offset=5, row_unit=SEMITONES, key_unit=SEMITONES)
        self.assertEqual(s.base, 60)
        self.assertEqual(s.note(0, 0), 60)
        self.assertEqual(s.note(0, 1), 61)
        self.assertEqual(s.note(1, 0), 65)
        self.assertEqual(s.note(2, 3), 73)
        self.assertEqual(s.role(60), TONIC)
        self.assertEqual(s.role(72), TONIC)
        self.assertEqual(s.role(62), IN_SCALE)
        self.assertEqual(s.role(61), OUTSIDE)

    def test_in_key_rows_in_steps(self):
        # In-key: a column is a degree; rows 3 degrees apart (a fourth from the tonic)
        s = Scaler(SCALES["major"], tonic=2, octave=4, row_offset=3, row_unit=STEPS, key_unit=STEPS)
        self.assertEqual(s.base, 62)
        self.assertEqual([s.note(0, k) - 62 for k in range(8)], [0, 2, 4, 5, 7, 9, 11, 12])
        self.assertEqual(s.note(1, 0) - 62, 5)
        # Row 1 key 1: degree 4 -> 7; row 2 key 0: degree 6 -> 11 (not 10: in-key, not a fixed interval)
        self.assertEqual(s.note(1, 1) - 62, 7)
        self.assertEqual(s.note(2, 0) - 62, 11)
        for row in range(3):
            for key in range(8):
                self.assertNotEqual(s.role(s.note(row, key)), OUTSIDE)

    def test_in_key_rows_in_semitones(self):
        s = Scaler(SCALES["major"], octave=4, row_offset=5, row_unit=SEMITONES, key_unit=STEPS)
        self.assertEqual(s.note(1, 1), 60 + 2 + 5)

    def test_chromatic_rows_in_steps(self):
        s = Scaler(SCALES["minor"], octave=4, row_offset=2, row_unit=STEPS, key_unit=SEMITONES)
        # Two degrees of minor: a minor third
        self.assertEqual(s.note(1, 0), 63)
        self.assertEqual(s.note(2, 1), 61 + 7)

    def test_octave_and_tonic(self):
        s = Scaler(SCALES["major"], tonic=9, octave=2)
        self.assertEqual(s.note(0, 0), 45)
        self.assertEqual(s.role(57), TONIC)

    def test_note_name(self):
        self.assertEqual(note_name(60), "C4")
        self.assertEqual(note_name(61), "C#4")
        self.assertEqual(note_name(48 + 12 / 17), "C#3-29")
        self.assertEqual(note_name(-1), "B-2")


if __name__ == "__main__":
    unittest.main()
