# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The embedding API (doc/EMBEDDING.md): outputs swapped at runtime, the output modes through the
instrument, apply_channel_mode with zynthian's dict, the versioned state, notifications, the
velocity hook, a thread driving the instrument, the zyncore example adapter."""

import importlib.util
import json
import os
import threading
import unittest

from ease_mpe import Instrument, RecordingOut, Settings, SettingsError, TouchEvent, TouchSource
from ease_mpe.settings import STATE_FORMAT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cell_xy(inst, col, row):
    g = inst.grid
    return (col + 0.5) / g.columns, 1 - (row + 0.5) / g.rows


def down(inst, touch_id, col, row):
    inst.touch(TouchEvent("down", touch_id, *cell_xy(inst, col, row)))


def up(inst, touch_id):
    inst.touch(TouchEvent("up", touch_id, 0, 0))


class OutputSwapTest(unittest.TestCase):
    def test_swap_releases_on_the_old_and_configures_the_new(self):
        a, b = RecordingOut(), RecordingOut()
        inst = Instrument(a)
        down(inst, 1, 0, 0)
        a.clear()
        inst.output = b
        self.assertEqual(a.calls, [("note_off", 1, 48, 64)])
        self.assertEqual(b.messages[2], bytes.fromhex("B0 06 0F"))  # the MCM
        b.clear()
        down(inst, 2, 0, 0)
        self.assertEqual(b.calls[-1], ("note_on", 1, 48, 100))
        self.assertEqual(a.calls, [("note_off", 1, 48, 64)])

    def test_no_output_and_a_callable(self):
        inst = Instrument()
        down(inst, 1, 0, 0)
        sent = []
        inst.output = sent.append
        self.assertTrue(sent)


class ModesTest(unittest.TestCase):
    def test_channel_mode_through_the_instrument(self):
        out = RecordingOut()
        inst = Instrument(out, Settings(mode="channel", channel=2, send_config=False))
        down(inst, 1, 0, 0)
        down(inst, 2, 4, 0)
        self.assertEqual([c for c in out.calls if c[0] == "note_on"], [("note_on", 2, 48, 100), ("note_on", 2, 52, 100)])
        out.clear()
        # The older finger slides: nothing goes out; the newer one slides: channel-wide bend
        x, y = cell_xy(inst, 0, 0)
        inst.touch(TouchEvent("move", 1, x + 0.5 / 12, y))
        self.assertEqual(out.calls, [])
        x, y = cell_xy(inst, 4, 0)
        inst.touch(TouchEvent("move", 2, x + 1 / 12, y))
        self.assertEqual(out.calls, [("pitch_bend", 2, 12288)])  # +1 semitone of ±2
        out.clear()
        up(inst, 2)
        # Back to touch 1's expression (its slide: half a cell, 0.5 semitone past the band)
        self.assertEqual(out.calls[0], ("note_off", 2, 52, 64))
        self.assertEqual(out.calls[1][0:2], ("pitch_bend", 2))
        self.assertGreater(out.calls[1][2], 8192)
        self.assertEqual(inst.zone(), {"mode": "channel", "channel": 2, "bend_range": 2, "send_config": False,
                                       "playable": True})

    def test_apply_channel_mode_with_zynthians_dict(self):
        out = RecordingOut()
        inst = Instrument(out)
        down(inst, 1, 0, 0)
        out.clear()
        inst.apply_channel_mode({"mode": "mpe", "master": 0, "members": [1, 2, 3, 5], "channel": 0},
                                send_config=False)
        # The held note ended; no configuration (send_config off)
        self.assertEqual(out.calls, [("note_off", 1, 48, 64)])
        self.assertEqual(inst.zone()["members"], [1, 2, 3, 5])
        chans = []
        for i in range(5):
            down(inst, 10 + i, i, 1)
            chans.append(inst.touches[10 + i].channel)
        self.assertEqual(chans, [1, 2, 3, 5, 1])  # the fifth steals the oldest
        inst.apply_channel_mode({"mode": "channel", "master": 0, "members": [], "channel": 4})
        self.assertEqual(inst.zone()["channel"], 4)
        self.assertEqual(inst.touches, {})

    def test_mode_change_sends_the_config(self):
        out = RecordingOut()
        inst = Instrument(out)
        inst.apply_settings(exclude_channels=[15])
        self.assertIn(bytes.fromhex("B0 06 0E"), out.messages)
        self.assertNotIn(15, inst.zone()["members"])

    def test_bad_change_changes_nothing(self):
        inst = Instrument(RecordingOut())
        with self.assertRaises(SettingsError):
            inst.apply_settings(mode="channel", channel=16)
        self.assertEqual(inst.settings.mode, "mpe")


class ZynthianModesTest(unittest.TestCase):
    """The three cases of zynthian's mpe_input_mode (docs/modulation.md "Screens that send MPE")."""

    def test_mpe_without_master_15_members(self):
        out = RecordingOut()
        inst = Instrument(out)
        inst.apply_channel_mode({"mode": "mpe", "master": None, "members": list(range(1, 16)), "channel": None,
                                 "shared": {}})
        self.assertEqual(inst.zone()["master"], None)
        self.assertEqual(inst.zone()["members"], list(range(1, 16)))
        # The configuration again (send_config on): only the members' bend ranges, nothing on 0
        self.assertTrue(out.messages)
        for i in range(15):
            down(inst, i, i % 12, i // 12)
        for i in range(15):
            up(inst, i)
        self.assertNotIn(0, {m[0] & 0x0F for m in out.messages})
        self.assertEqual(sorted(t[1] for t in out.calls if t[0] == "note_on"), list(range(1, 16)))
        self.assertTrue(inst.playable)

    def test_shared_members_left_out(self):
        inst = Instrument(RecordingOut())
        info = {"mode": "mpe", "master": 0, "members": list(range(1, 16)), "channel": None,
                "shared": {"3": [7], 5: [2, 9], 6: []}}
        inst.apply_channel_mode(info, send_config=False)
        members = inst.zone()["members"]
        self.assertNotIn(3, members)
        self.assertNotIn(5, members)
        self.assertIn(6, members)  # no other chain
        self.assertEqual(len(members), 13)
        inst.apply_channel_mode(info, avoid_shared=False)
        self.assertEqual(inst.zone()["members"], list(range(1, 16)))
        # Every member shared: they're kept (rather nothing to play)
        inst.apply_channel_mode({"mode": "mpe", "master": 0, "members": [1, 2], "shared": {1: [4], 2: [4]}})
        self.assertEqual(inst.zone()["members"], [1, 2])

    def test_channel_none_is_not_playable(self):
        out = RecordingOut()
        inst = Instrument(out)
        seen = []
        inst.add_listener(seen.append)
        inst.apply_channel_mode({"mode": "channel", "master": None, "members": [], "channel": None, "shared": {}})
        self.assertFalse(inst.playable)
        self.assertIn("playable", seen)
        self.assertEqual(inst.zone(), {"mode": "channel", "channel": None, "bend_range": 2, "send_config": True,
                                       "playable": False})
        out.clear()
        down(inst, 1, 2, 1)
        x, y = cell_xy(inst, 3, 1)
        inst.touch(TouchEvent("move", 1, x, y))
        # The grid plays (lit, touches), no MIDI goes out
        self.assertEqual(inst.lit()[(2, 1)], "held")
        self.assertIsNone(inst.touches[1].channel)
        up(inst, 1)
        inst.start()
        self.assertEqual(out.calls, [])
        self.assertEqual(out.messages, [])
        # A chain takes the notes again
        seen.clear()
        inst.apply_channel_mode({"mode": "channel", "master": None, "members": [], "channel": 4, "shared": {}})
        self.assertTrue(inst.playable)
        self.assertIn("playable", seen)
        down(inst, 2, 0, 0)
        self.assertEqual(out.calls[-1], ("note_on", 4, 48, 100))


class DisplaySettingsTest(unittest.TestCase):
    def test_rings_keep_the_notes(self):
        """touch_rings / touch_ring_labels only change the drawing: held notes play on, nothing is
        sent, listeners get "settings"; touches carry the extra CC's value."""
        out = RecordingOut()
        inst = Instrument(out, Settings().updated(surface="drums", pad_angle_cc=20))
        seen = []
        inst.listeners.append(seen.append)
        x, y = inst.pads.point(5, 0.5, 0.9)
        inst.touch(TouchEvent("down", 1, x, y))
        self.assertEqual(inst.touches_info()[0]["extra"], 32)  # straight up: a quarter turn
        calls = len(out.calls)
        seen.clear()
        inst.apply_settings(touch_rings=False, touch_ring_labels=False)
        self.assertIn(1, inst.touches)
        self.assertEqual(len(out.calls), calls)
        self.assertEqual(seen, ["settings"])
        inst.apply_settings(touch_rings=True, scale="minor")  # with another key: released
        self.assertEqual(inst.touches, {})


class StateTest(unittest.TestCase):
    def test_round_trip(self):
        inst = Instrument(RecordingOut(), Settings().updated(scale="dorian", tonic="D", exclude_channels=[9],
                                                             mode="channel", channel=5))
        state = json.loads(json.dumps(inst.to_dict()))
        self.assertEqual((state["format"], state["version"]), (STATE_FORMAT, 10))
        other = Instrument(RecordingOut())
        other.from_dict(state)
        self.assertEqual(other.settings, inst.settings)

    def test_surfaces_round_trip(self):
        inst = Instrument(RecordingOut(), Settings().updated(
            surface="handpan", handpan_scale="F Pygmy", handpan_transpose=-2, handpan_slap="D#2",
            pad_velocity="distance", pad_angle_cc=75, pad_bend="radial", drum_notes="36 38 C#2", drum_rows=2,
            handpan_hit_scale=1.5, handpan_hit_max=0, handpan_show_hit=True, handpan_fill="on", drum_hit_scale=1.1,
            pad_timbre_margin=0.05))
        state = json.loads(json.dumps(inst.to_dict()))
        other = Instrument(RecordingOut())
        other.from_dict(state)
        self.assertEqual(other.settings, inst.settings)
        self.assertEqual(other.settings.drum_notes, (36, 38, 37))
        self.assertEqual(other.settings.handpan_slap, 39)
        self.assertEqual((other.settings.handpan_hit_scale, other.settings.handpan_fill), (1.5, True))

    def test_mapping_round_trip(self):
        inst = Instrument(RecordingOut(), Settings().updated(
            velocity_source="area", velocity_in_min=4, velocity_in_max=90, velocity_curve=0.6, velocity_out_min=20,
            velocity_out_max=110, z_source="pressure", z_target="cc", z_cc=11, z_in_min=10, z_in_max=80,
            z_curve=1.5, z_out_min=127, z_out_max=0, z_smooth=40, z_continuous=False))
        state = json.loads(json.dumps(inst.to_dict()))
        other = Instrument(RecordingOut())
        other.from_dict(state)
        self.assertEqual(other.settings, inst.settings)

    def test_version_3_state(self):
        """A state of version 3 (before the expression mapping): the mapping gets its defaults (off)."""
        inst = Instrument(RecordingOut(), Settings().updated(z_source="size", velocity_curve=2))
        inst.from_dict({"format": STATE_FORMAT, "version": 3, "settings": {"velocity_source": "pressure"}})
        d = Settings()
        self.assertEqual((inst.settings.velocity_source, inst.settings.z_source, inst.settings.velocity_curve),
                         ("pressure", "off", d.velocity_curve))

    def test_version_2_state(self):
        """A state of version 2 (before the hit areas): the hit settings get their defaults."""
        inst = Instrument(RecordingOut(), Settings().updated(handpan_hit_scale=2, handpan_show_hit=True))
        inst.from_dict({"format": STATE_FORMAT, "version": 2, "settings": {"surface": "handpan"}})
        d = Settings()
        self.assertEqual((inst.settings.surface, inst.settings.handpan_hit_scale, inst.settings.handpan_show_hit),
                         ("handpan", d.handpan_hit_scale, False))

    def test_version_1_state(self):
        """A state of version 1 (before the surfaces): its keys apply, the surfaces get their defaults."""
        inst = Instrument(RecordingOut(), Settings().updated(surface="drums", drum_columns=8))
        inst.from_dict({"format": STATE_FORMAT, "version": 1, "settings": {"scale": "minor", "octave": 2}})
        self.assertEqual((inst.settings.scale, inst.settings.octave), ("minor", 2))
        self.assertEqual((inst.settings.surface, inst.settings.drum_columns), ("keygrid", 4))

    def test_unknown_and_missing_keys(self):
        inst = Instrument(RecordingOut(), Settings(octave=5))
        inst.from_dict({"format": STATE_FORMAT, "version": 2, "settings": {"scale": "minor", "from_the_future": 1}})
        self.assertEqual(inst.settings.scale, "minor")
        self.assertEqual(inst.settings.octave, Settings().octave)
        with self.assertRaises(SettingsError):
            inst.from_dict({"format": "something else"})


class HooksTest(unittest.TestCase):
    def test_listeners(self):
        inst = Instrument(RecordingOut())
        seen = []
        inst.add_listener(seen.append)
        down(inst, 1, 0, 0)
        inst.apply_settings(tonic=2)
        self.assertIn("touches", seen)
        self.assertIn("midi", seen)
        self.assertIn("settings", seen)
        inst.remove_listener(seen.append)
        seen.clear()
        down(inst, 2, 0, 0)
        self.assertEqual(seen, [])

    def test_velocity_curve(self):
        out = RecordingOut()
        inst = Instrument(out)
        inst.velocity_curve = lambda event, velocity: 300 if event.id == 1 else velocity // 2
        down(inst, 1, 0, 0)
        down(inst, 2, 1, 0)
        self.assertEqual([c[3] for c in out.calls if c[0] == "note_on"], [127, 50])

    def test_touch_source(self):
        out = RecordingOut()
        inst = Instrument(out)
        source = TouchSource()
        source.connect(inst.touch)
        source.down(1, *cell_xy(inst, 0, 0))
        source.up(1, 0, 0)
        self.assertEqual([c[0] for c in out.calls if c[0].startswith("note")], ["note_on", "note_off"])

    def test_driven_from_threads(self):
        out = RecordingOut()
        inst = Instrument(out)

        def play(base):
            for i in range(50):
                down(inst, base + i, i % 12, (base // 100) % 6)
                up(inst, base + i)

        threads = [threading.Thread(target=play, args=(100 * k,)) for k in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        ons = [c for c in out.calls if c[0] == "note_on"]
        offs = [c for c in out.calls if c[0] == "note_off"]
        self.assertEqual((len(ons), len(offs)), (200, 200))
        self.assertEqual(inst.touches, {})


class ZynCoreExampleTest(unittest.TestCase):
    def test_adapter(self):
        spec = importlib.util.spec_from_file_location("zyncore_midi_out", os.path.join(ROOT, "examples",
                                                                                         "zyncore_midi_out.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        class FakeLib:
            def __init__(self):
                self.calls = []

            def __getattr__(self, name):
                def call(*args):
                    if name == "ui_send_midi_event":
                        args = (bytes(args[0]), args[1])
                    self.calls.append((name,) + args)
                return call

        lib = FakeLib()
        inst = Instrument(module.ZynCoreMidiOut(lib), Settings(member_count=2))
        inst.start()
        self.assertEqual(lib.calls[0], ("ui_send_ccontrol_change", 0, 101, 0))
        lib.calls.clear()
        down(inst, 1, 0, 0)
        up(inst, 1)
        self.assertEqual(lib.calls, [("ui_send_pitchbend_change", 1, 8192), ("ui_send_ccontrol_change", 1, 74, 64),
                                     ("ui_send_chan_press", 1, 0), ("ui_send_note_on", 1, 48, 100),
                                     ("ui_send_note_off", 1, 48, 64)])
        lib.calls.clear()
        inst.output.poly_pressure(3, 60, 10)
        self.assertEqual(lib.calls, [("ui_send_midi_event", bytes.fromhex("A3 3C 0A"), 3)])


if __name__ == "__main__":
    unittest.main()
