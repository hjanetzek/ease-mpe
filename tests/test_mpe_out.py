# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

import unittest

from ease_mpe.mpe_out import BEND_CENTRE, MpeOut, bend_semitones, bend_value, split_note


def h(*messages: str) -> list[bytes]:
    return [bytes.fromhex(m) for m in messages]


class MpeOutTest(unittest.TestCase):
    def setUp(self):
        self.sent: list[bytes] = []
        self.out = MpeOut(self.sent.append, members=2)

    def test_configuration(self):
        self.out.start()
        expected = h(
            # MCM: RPN 6 on the master channel (1), 2 member channels, null RPN
            "B0 65 00", "B0 64 06", "B0 06 02", "B0 65 7F", "B0 64 7F",
            # RPN 0 (bend range) 48 on the members 2, 3
            "B1 65 00", "B1 64 00", "B1 06 30", "B1 26 00", "B1 65 7F", "B1 64 7F",
            "B2 65 00", "B2 64 00", "B2 06 30", "B2 26 00", "B2 65 7F", "B2 64 7F",
            # ±2 on the master
            "B0 65 00", "B0 64 00", "B0 06 02", "B0 26 00", "B0 65 7F", "B0 64 7F")
        self.assertEqual(self.sent, expected)

    def test_configuration_15_members(self):
        sent = []
        MpeOut(sent.append).start()
        self.assertEqual(sent[2], bytes.fromhex("B0 06 0F"))
        self.assertEqual(len(sent), 5 + 15 * 6 + 6)
        self.assertEqual(sent[-7], bytes.fromhex("BF 64 7F"))

    def test_bend_values(self):
        self.assertEqual(bend_value(0, 48), BEND_CENTRE)
        self.assertEqual(bend_value(1, 48), 8363)  # 8192 + 8192 / 48
        self.assertEqual(bend_value(-1, 48), 8021)
        self.assertEqual(bend_value(12, 48), 8192 + 2048)
        self.assertEqual(bend_value(48, 48), 16383)  # clamped
        self.assertEqual(bend_value(-48, 48), 0)
        self.assertEqual(bend_value(60, 48), 16383)
        self.assertEqual(bend_value(1, 2), 12288)
        self.assertAlmostEqual(bend_semitones(8363, 48), 1.0, places=2)

    def test_split_note(self):
        self.assertEqual(split_note(60.0), (60, 0.0))
        note, rest = split_note(60.7)
        self.assertEqual(note, 61)
        self.assertAlmostEqual(rest, -0.3)

    def test_note_on_order(self):
        self.out.note_on(3, 60, 100, bend=8363, timbre=10)
        self.assertEqual(self.sent, h("E2 2B 41", "B2 4A 0A", "D2 00", "92 3C 64"))

    def test_updates_skip_repeats(self):
        self.out.note_on(2, 60, 100)
        self.sent.clear()
        self.assertFalse(self.out.bend(2, BEND_CENTRE))
        self.assertTrue(self.out.bend(2, 16383))
        self.assertFalse(self.out.timbre(2, 64))
        self.assertTrue(self.out.timbre(2, 127))
        self.assertEqual(self.sent, h("E1 7F 7F", "B1 4A 7F"))

    def test_note_off_and_all_off(self):
        self.out.note_on(2, 60, 100)
        self.out.note_on(3, 64, 100)
        self.sent.clear()
        self.out.note_off(2, 60)
        self.out.all_off()
        self.assertEqual(self.sent, h("81 3C 40", "82 40 40"))
        self.assertEqual(self.out.sounding, {})


if __name__ == "__main__":
    unittest.main()
