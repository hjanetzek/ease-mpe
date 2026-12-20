# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

import unittest

from ease_mpe.mapper import Keygrid
from ease_mpe.scaler import OUTSIDE, SCALES, STEPS, TONIC, Scaler


class KeygridTest(unittest.TestCase):
    def setUp(self):
        self.grid = Keygrid(4, 3, Scaler(SCALES["major"], octave=4, row_offset=5))

    def test_cells(self):
        g = self.grid
        self.assertEqual(len(g.cells), 12)
        c = g.cell(0, 0)
        self.assertEqual((c.col, c.row, c.mrow, c.mkey, c.note, c.role), (0, 0, 0, 0, 60, TONIC))
        self.assertEqual(g.cell(1, 0).role, OUTSIDE)
        self.assertEqual(g.cell(3, 2).note, 60 + 3 + 10)
        self.assertIsNone(g.cell(4, 0))
        self.assertIsNone(g.cell(0, -1))

    def test_hit(self):
        g = self.grid
        # Bottom-left corner: y from the top, so near 1
        hit = g.hit(0.01, 0.99)
        self.assertEqual((hit.cell.col, hit.cell.row), (0, 0))
        self.assertAlmostEqual(hit.fx, 0.04)
        self.assertAlmostEqual(hit.fy, 0.03)
        # Top-right
        hit = g.hit(0.99, 0.0)
        self.assertEqual((hit.cell.col, hit.cell.row), (3, 2))
        self.assertAlmostEqual(hit.fy, 1.0)
        # The centre of cell (1, 1)
        hit = g.hit(1.5 / 4, 1 - 1.5 / 3)
        self.assertEqual((hit.cell.col, hit.cell.row), (1, 1))
        self.assertAlmostEqual(hit.fx, 0.5)
        self.assertAlmostEqual(hit.fy, 0.5)
        # On the border between columns 1 and 2: column 2
        self.assertEqual(g.hit(0.5, 0.5).cell.col, 2)
        for x, y in ((-0.01, 0.5), (1.0, 0.5), (0.5, -0.1), (0.5, 1.0)):
            self.assertIsNone(g.hit(x, y))

    def test_positions(self):
        g = self.grid
        self.assertAlmostEqual(g.column_position(1.5 / 4), 1.0)
        self.assertAlmostEqual(g.row_position(1 - 1.5 / 3), 1.5)

    def test_hidden_outside(self):
        g = Keygrid(12, 1, Scaler(SCALES["major"], octave=4), show_outside=False)
        playable = [c.note for c in g.cells if c.playable]
        self.assertEqual(playable, [60, 62, 64, 65, 67, 69, 71])
        self.assertFalse(g.cell(1, 0).visible)
        # The hit test still finds the hidden cell; it is not playable
        self.assertFalse(g.hit(1.5 / 12, 0.5).cell.playable)

    def test_in_key(self):
        g = Keygrid(7, 2, Scaler(SCALES["major"], octave=4, row_offset=3, row_unit=STEPS, key_unit=STEPS))
        self.assertEqual([c.note for c in g.cells[:7]], [60, 62, 64, 65, 67, 69, 71])
        self.assertEqual(g.cell(0, 1).note, 65)
        self.assertTrue(all(c.role != OUTSIDE for c in g.cells))

    def test_out_of_midi_range(self):
        g = Keygrid(2, 1, Scaler(SCALES["chromatic"], octave=9, tonic=7))
        self.assertTrue(g.cell(0, 0).playable)  # 127
        self.assertFalse(g.cell(1, 0).playable)  # 128

    def test_layout_again(self):
        g = self.grid
        g.scaler.tonic = 2
        g.layout()
        self.assertEqual(g.cell(0, 0).note, 62)


if __name__ == "__main__":
    unittest.main()
