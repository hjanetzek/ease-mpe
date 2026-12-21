# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The touch debug view's model (touchdebug.py, Qt-free): the history and its statistics, the
replay of a touch probe recording (tests/data/probe_duet.csv: the Duet's pressure settling within
0.3 s, then frozen; taps), the plot ranges and the mapping preview."""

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


if __name__ == "__main__":
    unittest.main()
