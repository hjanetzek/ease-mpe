# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The output modes (mpe_out.py) and the MIDI output interface (output.py). Channels 0-based."""

import unittest

from ease_mpe.mpe_out import BEND_CENTRE, ChannelOut, MpeOut, bend_semitones, bend_value, split_note
from ease_mpe.output import CallbackOut, MidiOut, RecordingOut, TapOut, as_output
from ease_mpe.settings import Settings, SettingsError


def h(*messages: str) -> list[bytes]:
    return [bytes.fromhex(m) for m in messages]


class MpeOutTest(unittest.TestCase):
    def setUp(self):
        self.rec = RecordingOut()
        self.sent = self.rec.messages
        self.out = MpeOut(self.rec, Settings(member_count=2))

    def test_configuration(self):
        self.out.start()
        expected = h(
            # MCM: RPN 6 on the master channel (0), 2 member channels, null RPN
            "B0 65 00", "B0 64 06", "B0 06 02", "B0 65 7F", "B0 64 7F",
            # RPN 0 (bend range) 48 on the members 1, 2
            "B1 65 00", "B1 64 00", "B1 06 30", "B1 26 00", "B1 65 7F", "B1 64 7F",
            "B2 65 00", "B2 64 00", "B2 06 30", "B2 26 00", "B2 65 7F", "B2 64 7F",
            # ±2 on the master
            "B0 65 00", "B0 64 00", "B0 06 02", "B0 26 00", "B0 65 7F", "B0 64 7F")
        self.assertEqual(self.sent, expected)

    def test_configuration_15_members(self):
        rec = RecordingOut()
        MpeOut(rec, Settings()).start()
        self.assertEqual(rec.messages[2], bytes.fromhex("B0 06 0F"))
        self.assertEqual(len(rec.messages), 5 + 15 * 6 + 6)
        self.assertEqual(rec.messages[-7], bytes.fromhex("BF 64 7F"))

    def test_upper_zone(self):
        rec = RecordingOut()
        out = MpeOut(rec, Settings(master=15, member_count=3))
        self.assertEqual((out.master, out.member_channels), (15, [14, 13, 12]))
        out.start()
        self.assertEqual(rec.messages[:3], h("BF 65 00", "BF 64 06", "BF 06 03"))

    def test_excluded_channels_and_mcm_span(self):
        s = Settings(member_count=4, exclude_channels=(2,))
        self.assertEqual(s.members(), [1, 3, 4, 5])
        # The zone spans to the farthest member: 5 channels above the master
        self.assertEqual(s.mcm_size(), 5)
        rec = RecordingOut()
        out = MpeOut(rec, s)
        out.start()
        self.assertEqual(rec.messages[2], bytes.fromhex("B0 06 05"))
        self.assertNotIn(bytes.fromhex("B2 06 30"), rec.messages)
        channels = [out.note_on(k, 60, 100)[0] for k in range(4)]
        self.assertEqual(channels, [1, 3, 4, 5])

    def test_explicit_members_and_odd_master(self):
        s = Settings(master=4, member_channels=(5, 6, 9))
        self.assertEqual(s.members(), [5, 6, 9])
        self.assertIsNone(s.mcm_size())
        rec = RecordingOut()
        MpeOut(rec, s).start()
        # No MCM for a zone that isn't standard: only the bend ranges, members first
        self.assertEqual(rec.messages[:3], h("B5 65 00", "B5 64 00", "B5 06 30"))
        self.assertEqual(len(rec.messages), 4 * 6)
        with self.assertRaises(SettingsError):
            Settings().updated(master=0, exclude_channels=list(range(1, 16)))

    def test_no_master_channel(self):
        # zynthian's global MIDI master channel 0 drops the zone's master: master None
        s = Settings(master=None, member_channels=tuple(range(1, 16)))
        self.assertEqual(s.members(), list(range(1, 16)))
        self.assertIsNone(s.mcm_size())
        rec = RecordingOut()
        out = MpeOut(rec, s)
        out.start()
        for k in range(16):
            out.note_on(k, 60, 100)
        out.all_off()
        self.assertEqual({m[0] & 0x0F for m in rec.messages}, set(range(1, 16)))
        self.assertEqual(len(rec.messages), 15 * 6 + 16 * 4 + 1 + 15)  # bend ranges, notes, a steal, offs
        self.assertIsNone(out.zone()["master"])
        # Without explicit members: as for master 0, channel 0 unused
        self.assertEqual(Settings(master=None, member_count=3).members(), [1, 2, 3])

    def test_no_config(self):
        rec = RecordingOut()
        MpeOut(rec, Settings(send_config=False)).start()
        self.assertEqual(rec.messages, [])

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
        # The rest / initial values before the Note On, on the note's member channel
        self.assertEqual(self.out.note_on("a", 60, 100, bend=8363, timbre=10), (1, None))
        self.assertEqual(self.sent, h("E1 2B 41", "B1 4A 0A", "D1 00", "91 3C 64"))

    def test_updates_skip_repeats(self):
        self.out.note_on("a", 60, 100)
        self.sent.clear()
        self.out.update("a", bend=BEND_CENTRE, timbre=64)
        self.out.update("a", bend=16383)
        self.out.update("a", timbre=127)
        self.out.update("nobody", bend=0)
        self.assertEqual(self.sent, h("E1 7F 7F", "B1 4A 7F"))

    def test_stealing(self):
        self.out.note_on("a", 60, 100)
        self.out.note_on("b", 62, 100)
        self.sent.clear()
        chan, stolen = self.out.note_on("c", 64, 100)
        self.assertEqual((chan, stolen), (1, "a"))
        self.assertEqual(self.sent[0], bytes.fromhex("81 3C 40"))

    def test_note_off_and_all_off(self):
        self.out.note_on("a", 60, 100)
        self.out.note_on("b", 64, 100)
        self.sent.clear()
        self.out.note_off("a")
        self.out.all_off()
        self.assertEqual(self.sent, h("81 3C 40", "82 40 40"))
        self.assertEqual(self.out.sounding, {})


class ChannelOutTest(unittest.TestCase):
    def setUp(self):
        self.rec = RecordingOut()
        self.out = ChannelOut(self.rec, Settings(mode="channel", channel=3))

    def test_config_is_the_bend_range(self):
        self.out.start()
        self.assertEqual(self.rec.messages, h("B3 65 00", "B3 64 00", "B3 06 02", "B3 26 00", "B3 65 7F", "B3 64 7F"))
        rec = RecordingOut()
        ChannelOut(rec, Settings(mode="channel", send_config=False)).start()
        self.assertEqual(rec.messages, [])

    def test_latest_touch_owns_the_expression(self):
        out, sent = self.out, self.rec.messages
        out.note_on("a", 60, 100, bend=9000, timbre=70)
        self.assertEqual(sent, h("E3 28 46", "B3 4A 46", "D3 00", "93 3C 64"))
        sent.clear()
        out.note_on("b", 64, 90, bend=BEND_CENTRE, timbre=64)
        self.assertEqual(sent, h("E3 00 40", "B3 4A 40", "93 40 5A"))
        sent.clear()
        # The older note moves: nothing goes out (b is the latest)
        out.update("a", bend=9100)
        self.assertEqual(sent, [])
        out.update("b", timbre=80)
        self.assertEqual(sent, h("B3 4A 50"))
        sent.clear()
        # b ends: a's expression (with its move) comes back
        out.note_off("b")
        self.assertEqual(sent, h("83 40 40", "E3 0C 47", "B3 4A 46"))
        sent.clear()
        # the last one ends: the rest values
        out.note_off("a")
        self.assertEqual(sent, h("83 3C 40", "E3 00 40", "B3 4A 40"))

    def test_same_note_twice_sounds_once(self):
        out, sent = self.out, self.rec.messages
        out.note_on("a", 60, 100)
        out.note_on("b", 60, 100)
        self.assertEqual([m for m in sent if m[0] == 0x93], h("93 3C 64"))
        out.note_off("a")
        self.assertEqual([m for m in sent if m[0] == 0x83], [])
        out.note_off("b")
        self.assertEqual([m for m in sent if m[0] == 0x83], h("83 3C 40"))


class OutputInterfaceTest(unittest.TestCase):
    def test_default_encoders(self):
        sent = []
        out = CallbackOut(sent.append)
        out.note_on(0, 60, 100)
        out.note_off(15, 60)
        out.pitch_bend(2, 16383)
        out.cc(1, 74, 200)
        out.channel_pressure(4, 5)
        out.poly_pressure(5, 61, 7)
        self.assertEqual(sent, h("90 3C 64", "8F 3C 40", "E2 7F 7F", "B1 4A 7F", "D4 05", "A5 3D 07"))
        with self.assertRaises(ValueError):
            out.note_on(16, 60, 100)

    def test_semantic_adapter_and_raw_fallback(self):
        class Adapter(MidiOut):
            def __init__(self):
                self.log = []

            def note_on(self, chan, note, velocity):
                self.log.append(("on", chan, note, velocity))

            def raw(self, data):
                self.log.append(("raw", data))

        a = Adapter()
        a.note_on(1, 60, 100)
        a.note_off(1, 60)
        self.assertEqual(a.log, [("on", 1, 60, 100), ("raw", bytes.fromhex("81 3C 40"))])

    def test_tap_sees_the_bytes_of_semantic_calls(self):
        target = RecordingOut()
        tapped = []
        tap = TapOut(target, tapped.append)
        tap.note_on(2, 60, 100)
        tap.rpn(0, 6, 15)
        self.assertEqual(target.calls[0], ("note_on", 2, 60, 100))
        self.assertEqual(tapped, target.messages)
        self.assertEqual(len(tapped), 6)

    def test_as_output(self):
        self.assertIsInstance(as_output(None), MidiOut)
        self.assertIsInstance(as_output(print), CallbackOut)
        with self.assertRaises(TypeError):
            as_output(42)


if __name__ == "__main__":
    unittest.main()
