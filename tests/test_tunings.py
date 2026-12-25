# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Tunings (tunings.py): Scala files, the built-in tunings' values, the retuning on every surface
(notes and initial bends), the keygrid's glide over tuned cells, a scale with its own pitches,
channel mode, the host's API and the saved state."""

import math
import os
import tempfile
import unittest
from unittest import mock

from ease_mpe import pads as pd
from ease_mpe import tunings as tn
from ease_mpe.instrument import Instrument
from ease_mpe.mpe_out import bend_value
from ease_mpe.output import RecordingOut
from ease_mpe.settings import STATE_VERSION, Settings, SettingsError
from ease_mpe.touch import DOWN, MOVE, TouchEvent

JUST_THIRD = 1200 * math.log2(5 / 4)  # 386.31 cents


def play(aspect=1.0, **changes):
    out = RecordingOut()
    inst = Instrument(out, Settings().updated(**changes))
    inst.set_aspect(aspect)
    return inst, out


def strike(inst, x, y, tid=1) -> dict:
    inst.touch(TouchEvent(DOWN, tid, x, y))
    return next(t for t in inst.touches_info() if t["id"] == tid)


class ScalaTest(unittest.TestCase):
    def test_cents_ratios_comments(self):
        text = ("! just.scl\n!\nA just major scale  \n 7\n! the pitches\n 9/8\n 5/4 the third\n 4/3\n"
                " 701.955\n 5/3\n 1088.2694 cents\n 2\n")
        t = tn.parse_scl(text, "just")
        self.assertEqual(t.description, "A just major scale")
        self.assertEqual(t.size, 7)
        self.assertAlmostEqual(t.steps[1], JUST_THIRD, places=6)
        self.assertAlmostEqual(t.steps[3], 701.955)
        self.assertAlmostEqual(t.period, 1200.0)
        self.assertFalse(t.retuning)
        self.assertEqual(t.scale().degrees, 7)
        self.assertAlmostEqual(t.scale().steps[2], JUST_THIRD / 100)

    def test_empty_description_and_crlf(self):
        t = tn.parse_scl("!x\r\n\r\n 2\r\n 3/2\r\n 2/1\r\n", "x")
        self.assertEqual((t.description, t.size), ("", 2))

    def test_bad_files(self):
        for text, why in (("", "count"), ("desc\n", "count"), ("desc\nmany\n", "not a number"),
                          ("desc\n 3\n 9/8\n 2/1\n", "3 pitches announced"), ("desc\n 2\n 9/8\n x/y\n", "ratio"),
                          ("desc\n 2\n 5/4\n 9/8\n", "ascend"), ("desc\n 1\n -3/2\n", "above 0"),
                          ("desc\n 2\n 1.2.3\n 2/1\n", "cents"), ("desc\n 0\n", "count")):
            with self.subTest(text=text), self.assertRaises(tn.TuningError) as cm:
                tn.parse_scl(text, "bad")
            self.assertIn(why, str(cm.exception))

    def test_round_trip(self):
        t = tn.BUILTIN["meantone"]
        again = tn.parse_scl(tn.scl_text(t), t.name)
        for a, b in zip(t.steps, again.steps):
            self.assertAlmostEqual(a, b, places=5)


class BuiltinTest(unittest.TestCase):
    def test_values(self):
        dev = {name: t.deviations() for name, t in tn.BUILTIN.items()}
        self.assertEqual(dev["12-TET"], (0.0,) * 12)
        self.assertAlmostEqual(dev["just 5-limit"][4], -13.686, places=3)    # E: 5/4
        self.assertAlmostEqual(dev["just 5-limit"][7], 1.955, places=3)      # G: 3/2
        self.assertAlmostEqual(dev["pythagorean"][4], 7.820, places=3)       # E: 81/64
        self.assertAlmostEqual(dev["pythagorean"][6], 11.730, places=3)      # F#: 729/512
        self.assertAlmostEqual(dev["meantone"][4], -13.686, places=3)        # the pure third
        self.assertAlmostEqual(dev["meantone"][7], -3.422, places=3)         # the narrowed fifth
        self.assertAlmostEqual(dev["meantone"][8], -27.373, places=3)        # G#
        self.assertAlmostEqual(tn.BUILTIN["werckmeister III"].cents[2], 192.180, places=3)
        self.assertAlmostEqual(tn.BUILTIN["werckmeister III"].cents[4], 390.225, places=3)
        self.assertAlmostEqual(tn.BUILTIN["werckmeister III"].cents[6], 588.270, places=3)  # 1024/729
        self.assertAlmostEqual(tn.BUILTIN["kirnberger III"].cents[4], JUST_THIRD, places=6)
        self.assertAlmostEqual(tn.BUILTIN["kirnberger III"].cents[9], 889.735, places=3)
        self.assertEqual(dev["maqam rast"][4], -50.0)
        self.assertEqual(dev["maqam rast"][11], -50.0)
        self.assertEqual(sum(abs(d) for d in dev["maqam rast"]), 100.0)
        self.assertEqual(dev["maqam bayati"][2], -50.0)
        for t in tn.BUILTIN.values():
            self.assertEqual(t.retuning, t.name != "shruti 22", t.name)
            self.assertAlmostEqual(t.period, 1200.0, places=9)
        self.assertEqual(tn.BUILTIN["shruti 22"].size, 22)
        self.assertNotIn("shruti 22", tn.tuning_names())
        self.assertIn("shruti 22", tn.scale_names())

    def test_scales(self):
        from ease_mpe.scaler import SCALES
        self.assertEqual(SCALES["24-TET"].degrees, 24)
        self.assertEqual(SCALES["31-TET"].degrees, 31)
        h = SCALES["harmonics 8-16"]
        self.assertEqual(h.degrees, 8)
        self.assertAlmostEqual(h.steps[2] * 100, JUST_THIRD)  # 10/8
        self.assertTrue(tn.twelve_tone(SCALES["major"]))
        self.assertFalse(tn.twelve_tone(SCALES["24-TET"]))
        self.assertFalse(tn.twelve_tone(SCALES["Bohlen-Pierce"]))

    def test_retuning_map(self):
        r = tn.Retuning(tn.BUILTIN["just 5-limit"], 62.0)  # on D
        self.assertAlmostEqual(r.pitch(62), 62)
        self.assertAlmostEqual(r.pitch(66), 66 - 0.13686, places=5)  # F#: D's third
        self.assertAlmostEqual(r.pitch(54), 54 - 0.13686, places=5)  # an octave lower
        self.assertAlmostEqual(r.pitch(61), 61 - 0.11731, places=5)  # C#: D's 15/8 below
        # Between two keys: interpolated (a glide runs from one tuned pitch to the next)
        self.assertAlmostEqual(r.pitch(65.5), (r.pitch(65) + r.pitch(66)) / 2)
        shifted = tn.Retuning(tn.BUILTIN["12-TET"], 60.0, 12 * math.log2(415 / 440))
        self.assertAlmostEqual(shifted.offset(69), -1.0127, places=4)


class SettingsTest(unittest.TestCase):
    def test_checks(self):
        s = Settings()
        self.assertEqual((s.tuning, s.tuning_root, s.tuning_reference_hz), ("12-TET", None, None))
        self.assertEqual(s.updated(tuning_root="D4").tuning_root, 62)
        self.assertIsNone(s.updated(tuning_root=62).updated(tuning_root="tonic").tuning_root)
        for bad in ({"tuning": "nope"}, {"tuning": "19-TET"}, {"tuning_root": 200},
                    {"tuning_reference_hz": 100}, {"scale": "nope"}, {"tuning": "file:/no/such.scl"},
                    {"host_tuning": "100 50", "host_tuning_name": "x"}, {"host_tuning": "100 1200"}):
            with self.subTest(bad=bad), self.assertRaises(SettingsError):
                s.updated(**bad)
        with self.assertRaises(SettingsError) as cm:
            s.updated(tuning="19-TET")
        self.assertIn("scale=", str(cm.exception))

    def test_files_and_user_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": tmp}):
                d = tn.user_dir()
                d.mkdir(parents=True)
                (d / "my ji.scl").write_text("mine\n12\n" + "\n".join(
                    ["16/15", "9/8", "6/5", "5/4", "4/3", "45/32", "3/2", "8/5", "5/3", "9/5", "15/8", "2/1"]))
                (d / "slendro.scl").write_text("five\n5\n240.\n480.\n720.\n960.\n2/1\n")
                (d / "broken.scl").write_text("x\n")
                (d / "pythagorean.scl").write_text("a built-in's name\n1\n2/1\n")
                self.assertIn("my ji", tn.tuning_names())
                self.assertNotIn("slendro", tn.tuning_names())
                self.assertIn("slendro", tn.scale_names())
                self.assertNotIn("broken", tn.scale_names())
                self.assertEqual(tn.find("pythagorean").source, "built-in")
                s = Settings().updated(tuning="my ji", scale="slendro")
                self.assertEqual(tn.find_scale(s.scale, s).degrees, 5)
                path = str(d / "slendro.scl")
                self.assertEqual(Settings().updated(scale=path).scale, "file:" + path)
                with self.assertRaises(SettingsError):
                    Settings().updated(tuning=path)  # 5 pitches: not a retuning
                # A saved state whose file is gone: the rest loads, scale and tuning stay base's
                state = Settings().updated(tuning="my ji", scale=path, tonic="D").state()
        restored = Settings.from_state(state)
        self.assertEqual((restored.tuning, restored.scale, restored.tonic), ("12-TET", "major", 2.0))


class SurfaceTest(unittest.TestCase):
    def test_equal_is_unchanged(self):
        """12-TET (also with a root): the same MIDI as without (no retuning at all)."""
        script = [(DOWN, 1, 0.21, 0.6), (MOVE, 1, 0.3, 0.55), (DOWN, 2, 0.7, 0.2), (MOVE, 2, 0.62, 0.3)]
        runs = []
        for changes in ({}, {"tuning": "12-TET", "tuning_root": 62}):
            inst, out = play(**changes)
            self.assertIsNone(inst.grid.tuning)
            for kind, tid, x, y in script:
                inst.touch(TouchEvent(kind, tid, x, y))
            inst.release_all()
            runs.append(out.messages)
        self.assertEqual(runs[0], runs[1])

    def test_keygrid_just(self):
        inst, out = play(tuning="just 5-limit", columns=12, rows=6, octave=4)
        cell = inst.grid.cell(4, 0)  # E4
        self.assertEqual(cell.name, "E4")
        self.assertAlmostEqual(cell.cents, -13.686, places=3)
        self.assertEqual(cell.role, "scale")
        t = strike(inst, (4 + 0.5) / 12, 1 - 0.5 / 6)
        self.assertEqual(t["note"], 64)
        self.assertEqual(t["bend"], bend_value(-0.13686, 48))
        self.assertEqual(out.calls[0][:2], ("pitch_bend", t["channel"]))
        self.assertEqual(out.calls[0][2], t["bend"])

    def test_keygrid_glide(self):
        """A glide of one cell lands on the neighbour's tuned pitch; half way it is between."""
        inst, _ = play(tuning="pythagorean", in_tune=0.0, octave=4)
        x0 = 3.5 / 12
        strike(inst, x0, 1 - 0.5 / 6)  # D#4: 32/27
        inst.touch(TouchEvent(MOVE, 1, x0 + 1 / 12, 1 - 0.5 / 6))
        t = inst.touches_info()[0]
        self.assertAlmostEqual(t["pitch"], 64 + 0.0782, places=3)  # E4: 81/64
        self.assertEqual(t["note"], 63)
        inst.touch(TouchEvent(MOVE, 1, x0 + 0.5 / 12, 1 - 0.5 / 6))
        self.assertAlmostEqual(inst.touches_info()[0]["pitch"], (63 - 0.0587 + 64 + 0.0782) / 2, places=3)

    def test_keygrid_in_key_root(self):
        inst, _ = play(tuning="just 5-limit", scale="major", tonic="D", layout="in-key", octave=4)
        third = inst.grid.cell(2, 0)  # F#4, D's major third
        self.assertEqual(third.name, "F#4")
        self.assertAlmostEqual(third.cents, -13.686, places=3)
        inst2, _ = play(tuning="just 5-limit", scale="major", tonic="D", layout="in-key", octave=4,
                        tuning_root="C4")
        self.assertAlmostEqual(inst2.grid.cell(2, 0).cents, -9.776, places=3)  # 45/32 above C

    def test_maqam_rounding(self):
        """A key 50 cents off keeps the nearest note (ties to even), the bend the rest."""
        inst, _ = play(tuning="maqam rast", octave=4)
        e = strike(inst, 4.5 / 12, 1 - 0.5 / 6)
        self.assertEqual((e["note"], e["pitch"]), (64, 63.5))
        b = strike(inst, 11.5 / 12, 1 - 0.5 / 6, tid=2)
        self.assertEqual((b["note"], b["pitch"]), (70, 70.5))

    def test_drums_handpan_thunder(self):
        inst, _ = play(surface="drums", tuning="just 5-limit")
        pad = inst.pads.pads[4]  # 40, E2
        self.assertEqual((pad.note, pad.detune), (40, round(-0.13686 * 10000)))
        t = strike(inst, *inst.pads.point(4))
        self.assertEqual((t["note"], t["bend"]), (40, bend_value(-0.13686, 48)))
        # The handpan's root is its ding (D Kurd: D)
        inst, _ = play(surface="handpan", tuning="just 5-limit")
        ding = inst.pads.pads[0]
        self.assertEqual((ding.note % 12, ding.detune), (2, 0))
        fifth = next(p for p in inst.pads.pads if p.note == ding.note + 7)
        self.assertEqual(fifth.detune, round(0.01955 * 10000))
        # The thunder: the preset's tonic (preset 3: D dorian)
        inst, _ = play(1280 / 648, surface="thunder", thunder_preset=3, tuning="just 5-limit")
        notes = [p for p in inst.pads.pads if p.action == "note" and p.note is not None]
        self.assertTrue(notes)
        for p in notes:
            self.assertEqual(p.detune, round(tn.Retuning(tn.BUILTIN["just 5-limit"], 62.0).offset(p.note) * 10000))

    def test_far_offset_moves_the_note(self):
        """A concert pitch two semitones down: the drum notes move by two, the rest is the bend."""
        inst, _ = play(surface="drums", tuning_reference_hz=392)
        pad = inst.pads.pads[0]
        offset = 12 * math.log2(392 / 440)  # -2.0
        self.assertEqual(pad.note, 36 + round(offset))
        self.assertEqual(pad.detune, round((offset - round(offset)) * 10000))
        self.assertAlmostEqual(pad.cents, offset * 100)

    def test_hands(self):
        inst, _ = play(1280 / 648, surface="hands", tuning="just 5-limit", scale="major", tonic="C")
        third = next(p for p in inst.pads.pads if p.label.startswith("E"))
        self.assertAlmostEqual(third.cents, -13.686, places=3)
        self.assertEqual(third.detune, round(-0.13686 * 10000))
        t = strike(inst, *inst.pads.point(third.index))
        self.assertEqual(t["bend"], bend_value(-0.13686, 48))
        self.assertEqual(inst.tuning_note, "")

    def test_scale_with_own_pitches(self):
        for surface, aspect in (("keygrid", 1.0), ("hands", 1.6)):
            inst, _ = play(aspect, surface=surface, tuning="just 5-limit", scale="17-TET", layout="in-key")
            self.assertIn("not applied", inst.tuning_note)
            self.assertFalse(inst.tuning_info()["applied"])
            plain, _ = play(aspect, surface=surface, scale="17-TET", layout="in-key")
            if surface == "keygrid":
                self.assertEqual([c.note for c in inst.grid.cells], [c.note for c in plain.grid.cells])
            else:
                self.assertEqual([p.detune for p in inst.pads.pads], [p.detune for p in plain.pads.pads])

    def test_channel_mode(self):
        """One bend for the channel: the latest note's tuning, and a status note."""
        inst, out = play(tuning="just 5-limit", mode="channel", channel=0, octave=4)
        self.assertIn("channel mode", inst.tuning_note)
        strike(inst, 0.5 / 12, 1 - 0.5 / 6, 1)  # C4: 0
        out.clear()
        strike(inst, 4.5 / 12, 1 - 0.5 / 6, 2)  # E4: -13.7 cents on ±2
        self.assertEqual(out.calls[0], ("pitch_bend", 0, bend_value(-0.13686, 2)))


class HostTest(unittest.TestCase):
    def test_set_tuning_round_trip(self):
        inst, _ = play(octave=4)
        cents = [0, 90, 204, 294, 408, 498, 612, 702, 792, 906, 996, 1110]  # a 3-limit set
        inst.set_tuning("zyn pyth", cents, root="C4")
        s = inst.settings
        self.assertEqual((s.tuning, s.host_tuning_name, s.tuning_root), ("zyn pyth", "zyn pyth", 60))
        self.assertEqual(s.host_tuning[-1], 1200.0)
        self.assertEqual(len(s.host_tuning), 12)
        self.assertAlmostEqual(inst.grid.cell(4, 0).cents, 8.0)
        state = inst.to_dict()
        self.assertEqual(state["version"], STATE_VERSION)
        other = Instrument(RecordingOut())
        other.from_dict(state)
        self.assertEqual(other.settings, inst.settings)
        self.assertAlmostEqual(other.grid.cell(4, 0).cents, 8.0)
        self.assertIn("zyn pyth", tn.tuning_names(other.settings))
        # Back to 12-TET: the host's tuning dropped
        inst.set_tuning()
        self.assertEqual((inst.settings.tuning, inst.settings.host_tuning), ("12-TET", ()))

    def test_set_tuning_as_scale_and_scl(self):
        inst, _ = play(layout="in-key")
        inst.set_tuning("slendro", [240, 480, 720, 960], 1200)
        self.assertEqual((inst.settings.scale, inst.settings.tuning), ("slendro", "12-TET"))
        self.assertEqual(inst.grid.scaler.scale.degrees, 5)
        self.assertIn("slendro", tn.scale_names(inst.settings))
        inst.set_tuning()
        self.assertEqual(inst.settings.scale, "major")
        inst.set_tuning(scl="! x\nJust from the host\n12\n" + "\n".join(
            ["16/15", "9/8", "6/5", "5/4", "4/3", "45/32", "3/2", "8/5", "5/3", "9/5", "15/8", "2/1"]))
        self.assertEqual(inst.settings.tuning, "Just from the host")
        self.assertAlmostEqual(inst.grid.cell(2, 0).cents, -13.686, places=3)  # in-key: E is degree 3
        inst.set_tuning("pythagorean")
        self.assertEqual(inst.settings.tuning, "pythagorean")
        for bad in ({"cents": [0, 200, 100]}, {"cents": [0, 100], "use": "sideways"}, {"scl": "x\n"}):
            with self.subTest(bad=bad), self.assertRaises(SettingsError):
                inst.set_tuning("bad", **bad)

    def test_control_commands(self):
        from ease_mpe.control import Controller
        from ease_mpe.loop import PlainLoop
        inst, _ = play()
        c = Controller(inst, PlainLoop())
        answers = []
        c.handle({"cmd": "tunings"}, answers.append)
        self.assertTrue(answers[-1]["ok"])
        self.assertIn("pythagorean", [t["name"] for t in answers[-1]["tunings"]])
        c.handle({"cmd": "tuning", "name": "host ji", "cents": [0, 112, 204, 316, 386, 498, 590, 702, 814, 884,
                                                                 1018, 1088]}, answers.append)
        self.assertTrue(answers[-1]["ok"], answers[-1])
        self.assertEqual(answers[-1]["tuning"]["name"], "host ji")
        c.handle({"cmd": "tuning", "cents": [0, 300, 100]}, answers.append)
        self.assertFalse(answers[-1]["ok"])
        c.handle({"cmd": "set", "tuning": "maqam rast"}, answers.append)
        self.assertEqual(inst.settings.tuning, "maqam rast")

    def test_dump(self):
        inst, _ = play(tuning="werckmeister III")
        dump = inst.dump_state()
        self.assertEqual(dump["tuning"]["name"], "werckmeister III")
        self.assertTrue(dump["tuning"]["applied"])
        inst, _ = play(surface="drums", tuning="werckmeister III")
        self.assertEqual(inst.dump_state()["tuning"]["size"], 12)


class PadInfoTest(unittest.TestCase):
    def test_cents_in_info(self):
        s = Settings().updated(surface="drums", tuning="pythagorean")
        surface = pd.build_surface(s, 1.0)
        self.assertAlmostEqual(surface.pads[4].info()["cents"], 7.82)


if __name__ == "__main__":
    unittest.main()
