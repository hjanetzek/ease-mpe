# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The expression mapping (expression.py): the formulas, --map, the settings' checks, the velocity
and Z through the Python Instrument (the native model's parity is in test_native.py)."""

import math
import unittest

from ease_mpe import expression as ex
from ease_mpe.instrument import Instrument
from ease_mpe.output import RecordingOut
from ease_mpe.settings import Settings, SettingsError
from ease_mpe.touch import TouchEvent


class FormulaTest(unittest.TestCase):
    def test_raw_value(self):
        self.assertEqual(ex.raw_value("pressure", 40, 9, 6), 40)
        self.assertEqual(ex.raw_value("size", 40, 9, 6), 9)
        self.assertEqual(ex.raw_value("minor", 40, 9, 6), 6)
        self.assertEqual(ex.raw_value("area", 40, 9, 6), 54)
        self.assertEqual(ex.raw_value("area", 40, 9, None), 81)  # no minor: a round contact
        self.assertIsNone(ex.raw_value("area", 40, None, 6))
        self.assertIsNone(ex.raw_value("pressure", -1, 9, 6))
        self.assertIsNone(ex.raw_value("off", 40, 9, 6))

    def test_old_velocity_formula(self):
        """Curve 1 and the output 1..127 give the formula of the first velocity mapping."""
        s = Settings().updated(velocity_source="pressure", velocity_in_min=10, velocity_in_max=60)
        for raw in range(0, 128):
            f = (raw - 10) / 50
            self.assertEqual(ex.velocity(s, raw, None, None), 1 + round(max(0.0, min(1.0, f)) * 126))
        self.assertEqual(ex.velocity(s, None, 5, 5), 100)  # no value: the fixed velocity

    def test_curve_and_range(self):
        s = Settings().updated(velocity_source="size", velocity_in_min=0, velocity_in_max=40, velocity_curve=2,
                               velocity_out_min=20, velocity_out_max=120)
        self.assertEqual(ex.velocity(s, None, 20, None), 20 + round(0.25 * 100))
        self.assertEqual(ex.output(1.0, 0.5, 127, 0), 0)  # inverted

    def test_smoothing(self):
        s = Settings().updated(z_source="pressure", z_in_max=100, z_smooth=10)
        z = ex.ZFollower()
        z.follow(s, 0, None, None, 1_000_000)
        self.assertEqual(z.value, 0)
        z.follow(s, 100, None, None, 1_010_000)  # one time constant: 1 - 1/e of the way
        self.assertAlmostEqual(z.level, 1 - math.exp(-1))
        level = z.level
        z.follow(s, 100, None, None, 1_010_000)  # no time passed: unchanged
        self.assertEqual(z.level, level)
        z.follow(s, None, None, None, 1_100_000)  # no value: unchanged
        self.assertEqual(z.level, level)


class MapSpecTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(ex.parse_map("pressure:z:0-80:curve=0.7"),
                         {"z_source": "pressure", "z_target": "pressure", "z_in_min": 0.0, "z_in_max": 80.0,
                          "z_curve": 0.7})
        self.assertEqual(ex.parse_map("size:velocity:2-12:out=30-110"),
                         {"velocity_source": "size", "velocity_in_min": 2.0, "velocity_in_max": 12.0,
                          "velocity_out_min": 30, "velocity_out_max": 110})
        self.assertEqual(ex.parse_map("area:cc11:smooth=40ms:strike"),
                         {"z_source": "area", "z_target": "cc", "z_cc": 11, "z_smooth": 40.0, "z_continuous": False})
        self.assertEqual(ex.parse_map("major:cc74")["z_target"], "timbre")
        self.assertEqual(ex.parse_map("off:velocity"), {"velocity_source": "fixed"})
        for bad in ("pressure", "foo:z", "pressure:nowhere", "pressure:z:80", "pressure:z:curve=x",
                    "pressure:z:wat=1", "pressure:velocity:strike"):
            with self.assertRaises(ex.MapError, msg=bad):
                ex.parse_map(bad)

    def test_round_trip(self):
        for spec in ("pressure:z:0-80:curve=0.7", "area:cc11:10-900:out=127-0:smooth=40:strike",
                     "size:timbre:3-40", "minor:velocity:2-30:curve=2:out=20-120"):
            which = "velocity" if ":velocity:" in spec else "z"
            settings = Settings().updated(**ex.parse_map(spec))
            self.assertEqual(ex.describe_map(settings, which), spec)

    def test_settings_checks(self):
        with self.assertRaises(SettingsError):
            Settings().updated(z_source="pressure", z_target="cc", z_cc=20, surface="handpan", pad_angle_cc=21)
        with self.assertRaises(SettingsError):
            Settings().updated(z_cc=74)
        with self.assertRaises(SettingsError):
            Settings().updated(z_in_min=10, z_in_max=10)
        with self.assertRaises(SettingsError):
            Settings().updated(velocity_out_min=0)
        # the keygrid ignores the pads' angle CC: no conflict there
        Settings().updated(z_source="pressure", z_target="cc", z_cc=20, pad_angle_cc=21)


class InstrumentZTest(unittest.TestCase):
    def play(self, **changes):
        rec = RecordingOut()
        inst = Instrument(rec, Settings().updated(**changes))
        return inst, rec

    def test_channel_pressure(self):
        inst, rec = self.play(z_source="pressure", z_in_max=100)
        inst.touch(TouchEvent("down", 1, 0.05, 0.9, 50, None, None, 1000))
        inst.touch(TouchEvent("move", 1, 0.05, 0.9, 100, None, None, 2000))
        inst.touch(TouchEvent("move", 1, 0.05, 0.9, None, None, None, 3000))
        self.assertEqual([m.hex(" ") for m in rec.messages],
                         ["e1 00 40", "b1 4a 40", "d1 40", "91 30 64", "d1 7f"])
        self.assertEqual((inst.touches_info()[0]["z"], inst.touches_info()[0]["pressure"]), (127, 127))

    def test_strike_only_cc_on_pads(self):
        inst, rec = self.play(surface="drums", z_source="size", z_target="cc", z_cc=11, z_in_max=40,
                              z_continuous=False)
        inst.set_aspect(1.0)
        x, y = inst.pads.point(0)
        inst.touch(TouchEvent("down", 1, x, y, None, 20, None, 1000))
        inst.touch(TouchEvent("move", 1, x, y, None, 40, None, 2000))
        self.assertIn(bytes([0xB1, 11, 64]), rec.messages)
        self.assertNotIn(bytes([0xB1, 11, 127]), rec.messages)

    def test_unknown_value_keeps_y(self):
        """Z to CC74 without a contact value (Qt touches on Wayland): Y's CC74 as before."""
        inst, rec = self.play(z_source="pressure", z_target="timbre")
        inst.touch(TouchEvent("down", 1, 0.05, 0.9))
        inst.touch(TouchEvent("move", 1, 0.05, 0.8))
        self.assertEqual(inst.touches_info()[0]["z"], None)
        self.assertEqual(inst.touches_info()[0]["timbre"], round(64 + 0.6 * 64))


if __name__ == "__main__":
    unittest.main()
