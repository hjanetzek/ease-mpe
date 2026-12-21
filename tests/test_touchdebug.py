# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The touch debug view's model (touchdebug.py, Qt-free): the history and its statistics, the
replay of a touch probe recording (tests/data/probe_duet.csv: the Duet's pressure settling within
0.3 s of a landing, then steady for a finger held still; taps), the plot ranges (the autoscale)
and the mapping's curve preview."""

import os
import tempfile
import unittest

from ease_mpe import touchdebug as td
from ease_mpe.instrument import Instrument
from ease_mpe.output import NullOut
from ease_mpe.settings import Settings
from ease_mpe.touch import TouchEvent

PROBE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "probe_duet.csv")


class ProbeTest(unittest.TestCase):
    def test_load(self):
        rows = td.load_probe_csv(PROBE)
        self.assertGreater(len(rows), 200)
        first = rows[0]
        self.assertEqual((first["slot"], first["tracking_id"], first["pressure"], first["touch_major"]),
                         (0, 120, 18, 8))
        self.assertIsNone(first["width_major"])
        self.assertEqual(rows, sorted(rows, key=lambda r: r["time"]))

    def test_bad_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
            f.write("a,b\n1,2\n")
        try:
            with self.assertRaises(td.ProbeError):
                td.load_probe_csv(f.name)
        finally:
            os.unlink(f.name)

    def test_events(self):
        events = td.probe_events(td.load_probe_csv(PROBE))
        kinds = [k for _, k, _ in events]
        self.assertEqual(kinds.count("down"), 4)  # the held finger and three taps
        self.assertEqual(kinds.count("up"), 4)
        self.assertEqual(events[0][0], 0.0)
        times = [t for t, _, _ in events]
        self.assertEqual(times, sorted(times))

    def test_replay_through_the_mapping(self):
        settings = Settings().updated(z_source="pressure", z_in_min=10, z_in_max=60, velocity_source="size",
                                      velocity_in_min=6, velocity_in_max=14)
        replay = td.ProbeReplay(td.load_probe_csv(PROBE), settings, 1.6, name="probe")
        replay.start(1_000_000)
        early = replay.advance(1_000_000 + 100_000)
        self.assertTrue(early and early[0]["kind"] == "down" and early[0]["device"])
        rest = replay.advance(1_000_000 + int(replay.duration * 1e6) + 1)
        self.assertFalse(replay.playing)
        samples = early + rest
        self.assertEqual(len(samples), len(replay.events))
        held = [s for s in samples if s["id"] == td.ProbeReplay.ID_BASE + 120 and s["playing"]]
        self.assertEqual(held[0]["velocity"], 1 + round((8 - 6) / 8 * 126))  # the strike's size
        self.assertEqual(held[-1]["z"], round(41 / 50 * 127))  # the frozen pressure 51
        self.assertEqual(held[-1]["slot"], 0)

    def test_follow_settings(self):
        replay = td.ProbeReplay(td.load_probe_csv(PROBE), Settings(), 1.0)
        replay.follow(Settings().updated(z_source="size"), 1.3)
        self.assertEqual(replay.instrument.settings.z_source, "size")
        self.assertAlmostEqual(replay.instrument.aspect, 1.3)


class HistoryTest(unittest.TestCase):
    def sample(self, kind, tid, t, pressure):
        return {"kind": kind, "id": tid, "time": t, "pressure": pressure, "touch_major": 10, "touch_minor": None}

    def test_series_stats_strike(self):
        h = td.TouchHistory(window=5)
        h.add([self.sample("down", 1, 1_000_000, 18)])
        h.add([self.sample("move", 1, 1_000_000 + k * 10_000, min(51, 18 + k)) for k in range(1, 60)])
        self.assertEqual(len(h.active), 1)
        series = h.series("pressure", 1_600_000)
        colour, points, held = series[0]
        self.assertTrue(held)
        self.assertEqual(points[-1], (0.0, 51.0))  # a held finger runs on to now
        self.assertEqual(h.strike(h.active[0], "pressure"), (18, 48))  # the value 300 ms after the strike
        self.assertEqual(h.value("area", h.active[0].last), 100)  # no minor: major squared
        st = h.stats("pressure", 0, 127)
        self.assertEqual((st["n"], st["min"], st["max"]), (60, 18, 51))
        self.assertEqual(max(st["hist"]), 1.0)
        h.add([self.sample("up", 1, 1_700_000, 51)])
        self.assertEqual(h.active, [])
        h.prune(1_700_000 + 6_000_000)
        self.assertEqual(h.all_traces(), [])

    def test_held_still_keeps_its_last_value(self):
        h = td.TouchHistory(window=2)
        h.add([self.sample("down", 3, 1_000_000, 40)])
        h.prune(10_000_000)
        self.assertEqual(len(h.active), 1)
        self.assertEqual(h.series("pressure", 10_000_000)[0][1][-1], (0.0, 40.0))

    def test_nice_ceil(self):
        self.assertEqual([td.nice_ceil(v) for v in (0.3, 7, 12, 118, 240, 600)], [1, 10, 20, 200, 250, 1000])


class DebugModelTest(unittest.TestCase):
    def test_tick_ranges_mapping(self):
        inst = Instrument(NullOut(), Settings().updated(z_source="pressure", z_in_min=0, z_in_max=300))
        dbg = td.TouchDebug(inst)
        dbg.show(True)
        self.assertTrue(inst.sampling)
        x = 6.25 / 12  # a quarter into column 6
        inst.touch(TouchEvent("down", 1, x, 0.5, 40, 9, 7, 1_000_000))
        inst.touch(TouchEvent("move", 1, x, 0.5, 80, 9, 7, 1_010_000))
        self.assertTrue(dbg.tick(1_020_000))
        self.assertEqual(len(dbg.history.active), 1)
        self.assertEqual(dbg.mapping_value("z"), "pressure")
        self.assertIsNone(dbg.mapping_value("velocity"))
        self.assertEqual(dbg.plot_range("pressure"), (0.0, 300.0))  # the mapping's range stays on the plot
        dbg.set_device_info({"has_pressure": True, "pressure_min": 0, "pressure_max": 127})
        self.assertEqual(dbg.plot_range("pressure"), (0.0, 300.0))
        self.assertEqual(dbg.mapped("z", 150), 64)
        self.assertEqual(dbg.mapped("velocity", 150), 100)  # fixed
        self.assertAlmostEqual(dbg.history.value("cell_x", dbg.history.active[0].last), 0.25)
        dbg.show(False)
        self.assertFalse(inst.sampling)


    def area_session(self, settings: Settings):
        """Two fingers on the Duet (its axes: major and minor 0..255): areas 24..120, touch major
        6..12 (the live session of 2026-12-21)."""
        inst = Instrument(NullOut(), settings)
        dbg = td.TouchDebug(inst)
        dbg.show(True)
        dbg.set_device_info({"has_pressure": True, "pressure_min": 0, "pressure_max": 127, "has_major": True,
                             "major_max": 255, "has_minor": True, "minor_max": 255})
        t = 1_000_000
        inst.touch(TouchEvent("down", 1, 0.3, 0.5, 45, 6, 4, t))
        for k, (major, minor) in enumerate(((8, 6), (10, 8), (12, 10), (10, 10), (8, 8))):
            inst.touch(TouchEvent("move", 1, 0.3, 0.5, 60 + k * 8, major, minor, t + 10_000 * (k + 1)))
        dbg.tick(t + 100_000)
        return inst, dbg

    def test_autoscale(self):
        inst, dbg = self.area_session(Settings())
        self.assertEqual(dbg.full_range("area"), (0.0, 65025.0))
        self.assertEqual(dbg.scale("area"), td.SCALE_AUTO)
        lo, hi = dbg.plot_range("area")
        # Follows the values 24..120 with some headroom, not 0..255²
        self.assertLessEqual(lo, 24 - 5)
        self.assertGreaterEqual(lo, 0)
        self.assertGreaterEqual(hi, 120 + 5)
        self.assertLessEqual(hi, 160)
        self.assertEqual(dbg.plot_range("touch_major"), (4.0, 14.0))
        self.assertEqual(dbg.plot_range("pressure"), (40.0, 100.0))
        # full: the device's range; fixed: the range when fixed, also as the values change
        dbg.set_scale("area", td.SCALE_FULL)
        self.assertEqual(dbg.plot_range("area"), (0.0, 65025.0))
        dbg.set_scale("area", td.SCALE_AUTO)
        held = dbg.plot_range("area")
        dbg.set_scale("area", td.SCALE_FIXED)
        inst.touch(TouchEvent("move", 1, 0.3, 0.5, 90, 30, 20, 1_200_000))
        dbg.tick(1_210_000)
        self.assertEqual(dbg.plot_range("area"), held)
        dbg.set_scale("area", td.SCALE_AUTO)
        self.assertGreaterEqual(dbg.plot_range("area")[1], 600)
        with self.assertRaises(ValueError):
            dbg.set_scale("area", "log")
        # The window empty: the last auto range stays
        dbg.tick(20_000_000)
        self.assertGreaterEqual(dbg.plot_range("area")[1], 600)

    def test_autoscale_keeps_the_mapping_on_the_plot(self):
        _, dbg = self.area_session(Settings().updated(z_source="area", z_in_min=50, z_in_max=300))
        lo, hi = dbg.plot_range("area")
        self.assertLessEqual(lo, 24)
        self.assertGreaterEqual(hi, 300)
        self.assertLess(hi, 1000)
        dbg.set_scale("area", td.SCALE_FIXED)
        dbg.instrument.apply_settings(z_in_max=2000)
        self.assertGreaterEqual(dbg.plot_range("area")[1], 2000)

    def test_auto_range(self):
        self.assertEqual(td.auto_range(24, 120, (0, 65025)), (0.0, 150.0))
        self.assertEqual(td.auto_range(0.2, 0.8, (0, 1)), (0.0, 1.0))
        self.assertEqual(td.auto_range(50, 50, (0, 127)), (47.5, 52.5))
        self.assertEqual([td.nice_step(v) for v in (0.03, 0.7, 1.2, 19.2, 300)], [0.05, 1, 2, 20, 500])

    def test_curve_preview(self):
        """The user's Duet mapping: area 50..90, curve 1.4, out 0..127, over the area's plot."""
        _, dbg = self.area_session(Settings().updated(z_source="area", z_in_min=50, z_in_max=90, z_curve=1.4,
                                                      z_out_min=0, z_out_max=127, z_smooth=80))
        p = dbg.curve_preview("z")
        self.assertEqual((p["key"], p["in_min"], p["in_max"], p["out_min"], p["out_max"]), ("area", 50, 90, 0, 127))
        self.assertEqual((p["lo"], p["hi"]), dbg.plot_range("area"))
        self.assertEqual(len(p["points"]), 65)
        for raw, out in p["points"]:
            level = min(1.0, max(0.0, (raw - 50) / 40))
            self.assertEqual(out, round(127 * level ** 1.4), raw)
        # A curve, not a step: a good share of the points lies between the ends
        between = [out for _, out in p["points"] if 0 < out < 127]
        self.assertGreaterEqual(len(between), 10)
        self.assertEqual(dbg.mapped("z", 70), round(127 * 0.5 ** 1.4))
        self.assertIsNone(dbg.curve_preview("velocity"))


if __name__ == "__main__":
    unittest.main()
