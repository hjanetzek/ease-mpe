# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""End to end without ALSA and Qt: scripted touches (the control commands, as --touch runs them)
into the instrument, the MIDI bytes out of a fake output."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from ease_mpe.control import Controller
from ease_mpe.instrument import Instrument, glide_curve
from ease_mpe.mpe_out import bend_value
from ease_mpe.settings import Settings, SettingsError
from ease_mpe.touch import ScriptError, parse_touch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class InstantLoop:
    """call_later runs at once (the glide's steps, a tap's hold)."""

    def call_later(self, seconds, fn):
        fn()

    def post(self, fn):
        fn()

    def quit(self, code=0):
        pass


def bend_bytes(channel: int, value: int) -> bytes:
    return bytes([0xE0 | (channel - 1), value & 0x7F, value >> 7])


class Rig:
    def __init__(self, **settings):
        self.sent: list[bytes] = []
        self.instrument = Instrument(self.sent.append, Settings().updated(**settings))
        self.controller = Controller(self.instrument, InstantLoop())

    def run(self, *actions: str) -> None:
        for text in actions:
            responses = []
            self.controller.handle(parse_touch(text).request(), responses.append)
            assert responses and responses[0]["ok"], responses

    def take(self) -> list[bytes]:
        sent = list(self.sent)
        self.sent.clear()
        return sent


class GlideCurveTest(unittest.TestCase):
    def test_curve(self):
        note = lambda col: 60 + 2 * col  # noqa: E731 - whole tones
        self.assertEqual(glide_curve(0, note, 0.3), 60)
        self.assertEqual(glide_curve(0.15, note, 0.3), 60)
        self.assertEqual(glide_curve(0.85, note, 0.3), 62)
        self.assertAlmostEqual(glide_curve(0.5, note, 0.3), 61)
        self.assertEqual(glide_curve(-0.1, note, 0.3), 60)
        self.assertAlmostEqual(glide_curve(-0.5, note, 0.3), 59)
        # Without a band: linear
        self.assertAlmostEqual(glide_curve(0.25, note, 0.0), 60.5)


class InstrumentTest(unittest.TestCase):
    def test_note_with_initial_expression(self):
        rig = Rig()
        rig.run("down id=1 cell=0,0")
        # Bottom-left: C3 = 48 (octave 3), first member channel 2
        self.assertEqual(rig.take(), [bytes.fromhex(m) for m in ("E1 00 40", "B1 4A 40", "D1 00", "91 30 64")])
        rig.run("up id=1")
        self.assertEqual(rig.take(), [bytes.fromhex("81 30 40")])

    def test_glide_one_cell_is_one_semitone(self):
        rig = Rig()
        rig.run("down id=1 cell=0,0", "glide id=1 cell=1,0 ms=0 steps=5")
        sent = rig.take()
        self.assertEqual(sent[-1], bend_bytes(2, bend_value(1, 48)))
        # Only bends (Y did not change)
        self.assertTrue(all(m[0] == 0xE1 for m in sent[4:]))
        # Further to the next centre: two semitones; the note stays 48
        rig.run("move id=1 cell=2,0")
        self.assertEqual(rig.take(), [bend_bytes(2, bend_value(2, 48))])
        self.assertEqual(rig.instrument.touches[1].note, 48)

    def test_glide_back_below_and_beyond_the_grid(self):
        rig = Rig()
        rig.run("down id=1 cell=0,0", "move id=1 x=0.0 y=0.9")
        # Half a cell left of the centre: half a semitone down (v=-0.5: B2 + (C3 - B2) * 0.5)
        self.assertAlmostEqual(rig.instrument.touches[1].pitch, 47.5)

    def test_snap_lands_in_tune(self):
        rig = Rig()
        rig.run("down id=1 cell=3,2 fx=0.95 fy=0.05")
        sent = rig.take()
        self.assertEqual(sent[0], bend_bytes(2, 8192))
        self.assertEqual(sent[-1][1], 48 + 10 + 3)

    def test_in_tune_band(self):
        rig = Rig(in_tune=0.4)
        rig.run("down id=1 cell=4,1 fx=0.3")
        rig.take()
        # Within ±0.2 cell widths of the touch-down point: nothing is sent
        rig.run("move id=1 cell=4,1 fx=0.48", "move id=1 cell=4,1 fx=0.12")
        self.assertEqual(rig.take(), [])
        # Beyond: the ramp (0.3 cells right of the touch-down: (0.3 - 0.2) / 0.6 semitones)
        rig.run("move id=1 cell=4,1 fx=0.6")
        self.assertAlmostEqual(rig.instrument.touches[1].pitch - 57, 1 / 6, places=6)

    def test_no_snap_absolute(self):
        rig = Rig(snap=False)
        rig.run("down id=1 cell=0,0 fx=0.9")
        # v = 0.4: (0.4 - 0.15) / 0.7 semitones above C3, sent with the Note On of C3
        sent = rig.take()
        self.assertEqual(sent[0], bend_bytes(2, bend_value(0.25 / 0.7, 48)))
        self.assertEqual(sent[-1], bytes.fromhex("91 30 64"))

    def test_y_drag(self):
        rig = Rig()
        rig.run("down id=1 cell=0,1 fy=0.2")
        rig.take()
        rig.run("move id=1 cell=0,1 fy=0.7")
        self.assertEqual(rig.take(), [bytes.fromhex("B1 4A 60")])  # 64 + 0.5 * 64
        rig.run("move id=1 cell=0,3 fy=0.7")
        self.assertEqual(rig.take(), [bytes.fromhex("B1 4A 7F")])  # clamped
        rig.run("move id=1 cell=0,0 fy=0.0")
        self.assertEqual(rig.take(), [bytes.fromhex("B1 4A 00")])

    def test_y_absolute(self):
        rig = Rig(y_mode="absolute")
        rig.run("down id=1 cell=0,1 fy=0.25")
        self.assertEqual(rig.take()[1], bytes.fromhex("B1 4A 20"))
        rig.run("move id=1 cell=0,1 fy=1.0")
        self.assertEqual(rig.take(), [bytes.fromhex("B1 4A 7F")])
        # Above the landing cell's row: clamped
        rig.run("move id=1 cell=0,2 fy=0.5")
        self.assertEqual(rig.take(), [])

    def test_in_key_glide(self):
        rig = Rig(layout="in-key", row_offset=3, row_unit="steps", columns=8)
        # E3 -> F3 is a semitone in C major, F3 -> G3 a whole tone
        rig.run("down id=1 cell=2,0", "move id=1 cell=3,0")
        self.assertEqual(rig.take()[-1], bend_bytes(2, bend_value(1, 48)))
        rig.run("move id=1 cell=4,0")
        self.assertEqual(rig.take()[-1], bend_bytes(2, bend_value(3, 48)))

    def test_microtonal_note_on(self):
        rig = Rig(scale="17-TET", layout="in-key", row_offset=7, row_unit="steps")
        rig.run("down id=1 cell=1,0")
        sent = rig.take()
        # 48 + 12/17 = 48.71: Note On 49 with a bend of -0.29 semitones
        self.assertEqual(sent[0], bend_bytes(2, bend_value(48 + 12 / 17 - 49, 48)))
        self.assertEqual(sent[-1], bytes.fromhex("91 31 64"))

    def test_hidden_cells_do_not_play(self):
        rig = Rig(show_outside=False)
        rig.run("down id=1 cell=1,0")
        self.assertEqual(rig.take(), [])
        self.assertEqual(rig.instrument.touches, {})

    def test_two_fingers_two_channels(self):
        rig = Rig()
        rig.run("down id=1 cell=0,0", "down id=2 cell=4,0", "up id=1", "down id=3 cell=7,0")
        notes_on = [(m[0] & 0x0F, m[1]) for m in rig.take() if m[0] & 0xF0 == 0x90]
        # Channel 2 was released last: the third note gets channel 4
        self.assertEqual(notes_on, [(1, 48), (2, 52), (3, 55)])

    def test_stealing(self):
        rig = Rig(member_count=2)
        rig.take()
        rig.run("down id=1 cell=0,0", "down id=2 cell=2,0")
        rig.take()
        rig.run("down id=3 cell=4,0")
        sent = rig.take()
        # The oldest note (id 1 on channel 2) ends first, then the new note takes its channel
        self.assertEqual(sent[0], bytes.fromhex("81 30 40"))
        self.assertEqual(sent[-1], bytes.fromhex("91 34 64"))
        # The stolen finger moves and lifts: silence
        rig.run("move id=1 cell=1,0", "up id=1")
        self.assertEqual(rig.take(), [])

    def test_settings_change_releases_and_reconfigures(self):
        rig = Rig()
        rig.run("down id=1 cell=0,0")
        rig.take()
        responses = []
        rig.controller.handle({"cmd": "set", "member_count": 4, "tonic": "D"}, responses.append)
        self.assertTrue(responses[0]["ok"], responses)
        sent = rig.take()
        self.assertEqual(sent[0], bytes.fromhex("81 30 40"))
        self.assertIn(bytes.fromhex("B0 06 04"), sent)
        self.assertEqual(rig.instrument.grid.cell(0, 0).note, 50)
        rig.controller.handle({"cmd": "set", "scale": "nope"}, responses.append)
        self.assertFalse(responses[-1]["ok"])

    def test_config_again(self):
        rig = Rig(member_count=2)
        responses = []
        rig.controller.handle({"cmd": "config"}, responses.append)
        self.assertTrue(responses[0]["ok"])
        self.assertEqual(rig.take()[:3], [bytes.fromhex(m) for m in ("B0 65 00", "B0 64 06", "B0 06 02")])

    def test_dump(self):
        rig = Rig(columns=3, rows=2)
        rig.run("down id=7 cell=1,0")
        state = rig.instrument.dump_state()
        # Rows top first; row 1 starts at F3 (fourths)
        self.assertEqual(state["cells"], [["F3:scale", "F#3:outside", "G3:scale"],
                                          ["C3:tonic", "C#3:outside*", "D3:scale"]])
        self.assertEqual(state["touches"][0]["id"], 7)
        self.assertEqual(state["touches"][0]["channel"], 1)
        self.assertTrue(state["midi"][-1].startswith("91 31 64"))
        json.dumps(state)

    def test_lit_same_note_in_other_rows(self):
        rig = Rig()
        rig.run("down id=1 cell=5,0")  # F3; also at (0, 1)
        self.assertEqual(rig.instrument.lit(), {(5, 0): "held", (0, 1): "sounding"})

    def test_settings_errors(self):
        with self.assertRaises(SettingsError):
            Settings().updated(in_tune=0.95)
        with self.assertRaises(SettingsError):
            Settings().updated(colour="red")
        self.assertEqual(Settings().updated(tonic="Bb").tonic, 10)
        self.assertEqual(Settings().updated(layout="in_key").layout, "in-key")


class ReleaseTest(unittest.TestCase):
    """The bulk release (screen hidden, settings changes, stop) and reset (doc/NATIVE.md "What is
    sent")."""

    def setUp(self):
        from ease_mpe.output import RecordingOut
        from ease_mpe.touch import TouchEvent
        self.out = RecordingOut()
        self.inst = Instrument(self.out, Settings())
        self.ev = TouchEvent

    def hexes(self):
        result = [m.hex(" ").upper() for m in self.out.messages]
        self.out.clear()
        return result

    def test_release_all_rest_values(self):
        self.inst.touch(self.ev("down", 1, 0.5 / 12, 1 - 0.5 / 6))   # C3 on channel 2
        self.inst.touch(self.ev("down", 2, 4.5 / 12, 1 - 0.5 / 6))   # E3 on channel 3
        self.inst.touch(self.ev("move", 1, 1.5 / 12, 1 - 0.5 / 6))   # +1 semitone
        self.inst.touch(self.ev("move", 2, 4.5 / 12, 1 - 0.75 / 6))  # CC74 up
        self.hexes()
        self.inst.release_all()
        # Note Offs in touch order, then per channel (Note On order) the rest values that differ
        self.assertEqual(self.hexes(), ["81 30 40", "82 34 40", "E1 00 40", "B2 4A 40"])
        self.inst.release_all()
        self.assertEqual(self.hexes(), [])

    def test_reset(self):
        self.inst.apply_settings(member_count=3)
        self.inst.touch(self.ev("down", 1, 0.5 / 12, 0.5))
        self.hexes()
        self.inst.reset()
        self.assertEqual(self.hexes(), ["81 3F 40", "B1 7B 00", "B2 7B 00", "B3 7B 00"])
        self.inst.apply_settings(mode="channel", channel=4)
        self.hexes()
        self.inst.reset()
        self.assertEqual(self.hexes(), ["B4 7B 00"])
        self.inst.apply_settings(channel=None)
        self.inst.reset()
        self.assertEqual(self.hexes(), [])


class VelocityTest(unittest.TestCase):
    """The velocity from the landing's raw pressure or contact size (off by default)."""

    def velocities(self, events, **changes):
        from ease_mpe.output import RecordingOut
        from ease_mpe.touch import TouchEvent
        out = RecordingOut()
        inst = Instrument(out, Settings().updated(**changes))
        for i, (pressure, size) in enumerate(events):
            inst.touch(TouchEvent("down", i, (i + 0.5) / 12, 0.5, pressure, size))
        return [c[3] for c in out.calls if c[0] == "note_on"]

    def test_sources(self):
        events = [(0, 5), (35, None), (60, 22), (None, 40), (200, -1)]
        self.assertEqual(self.velocities(events), [100] * 5)
        self.assertEqual(self.velocities(events, velocity_source="pressure", velocity_in_min=10, velocity_in_max=60),
                         [1, 64, 127, 100, 127])
        self.assertEqual(self.velocities(events, velocity_source="size", velocity_in_min=10, velocity_in_max=60),
                         [1, 100, 1 + round(12 / 50 * 126), 1 + round(30 / 50 * 126), 100])
        with self.assertRaises(SettingsError):
            Settings().updated(velocity_source="force")


class TouchScriptTest(unittest.TestCase):
    def test_parse(self):
        a = parse_touch("down id=2 x=0.25 y=0.5")
        self.assertEqual((a.kind, a.id, a.x, a.y), ("down", 2, 0.25, 0.5))
        a = parse_touch("glide id=1 cell=3,2 fx=0.2 ms=1s steps=4")
        self.assertEqual((a.cell, a.fx, a.fy, a.ms, a.steps), ((3, 2), 0.2, 0.5, 1000.0, 4))
        self.assertEqual(parse_touch("wait 250").ms, 250)
        self.assertEqual(parse_touch("tap cell=0,0").ms, 200)
        self.assertEqual(parse_touch("up id=3").request(), {"cmd": "up", "id": 3})
        for bad in ("hover id=1 x=0 y=0", "down x=0.1 y=0.1", "down id=1", "down id=1 x=0.1",
                    "down id=1 cell=1", "wait", "down id=1 x=a y=0", "down id=1 z=1"):
            with self.assertRaises(ScriptError, msg=bad):
                parse_touch(bad)

    def test_bad_cell_in_controller(self):
        rig = Rig()
        responses = []
        rig.controller.handle({"cmd": "down", "id": 1, "cell": [12, 0]}, responses.append)
        self.assertFalse(responses[0]["ok"])
        self.assertIn("no cell", responses[0]["error"])


class HeadlessRunTest(unittest.TestCase):
    """The command line without Qt and ALSA: --touch, --midi-out-file, --dump."""

    def test_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            midi = os.path.join(tmp, "midi.txt")
            dump = os.path.join(tmp, "dump.json")
            result = subprocess.run(
                [sys.executable, "-m", "ease_mpe", "--no-gui", "--no-alsa", "--members", "3", "--touch-delay", "0",
                 "--touch-gap", "0", "--quit-when-done", "--midi-out-file", midi, "--dump", dump,
                 "--touch", "down id=1 cell=0,0", "--touch", "glide id=1 cell=1,0 ms=20 steps=2",
                 "--touch", "down id=2 cell=5,0"],
                cwd=ROOT, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(midi) as f:
                lines = f.read().splitlines()
            with open(dump) as f:
                state = json.load(f)
        # MCM with 3 members, then the bend ranges
        self.assertEqual(lines[:3], ["B0 65 00", "B0 64 06", "B0 06 03"])
        body = lines[5 + 3 * 6 + 6:]
        self.assertEqual(body[:4], ["E1 00 40", "B1 4A 40", "D1 00", "91 30 64"])
        self.assertIn("E1 2B 41", body)  # +1 semitone
        self.assertEqual(body[-7:-3], ["E2 00 40", "B2 4A 40", "D2 00", "92 35 64"])
        # At the end (after the dump) everything is released, then the rest values where they
        # differ (touch 1 glided: its bend)
        self.assertEqual(body[-3:], ["81 30 40", "82 35 40", "E1 00 40"])
        self.assertEqual([t["id"] for t in state["touches"]], [1, 2])
        self.assertEqual(state["touches"][0]["bend"], 8363)

    def test_control_socket(self):
        import socket
        import time
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ctl.sock")
            proc = subprocess.Popen([sys.executable, "-m", "ease_mpe", "--no-gui", "--no-alsa", "--control", path,
                                     "--quit-after", "20"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                for _ in range(100):
                    if os.path.exists(path):
                        break
                    time.sleep(0.05)
                with socket.socket(socket.AF_UNIX) as sock:
                    sock.connect(path)
                    lines = sock.makefile("r")

                    def ask(request):
                        sock.sendall((json.dumps(request) + "\n").encode())
                        return json.loads(lines.readline())
                    self.assertTrue(ask({"cmd": "down", "id": 4, "cell": [0, 0], "req": 1})["ok"])
                    self.assertTrue(ask({"cmd": "glide", "id": 4, "cell": [1, 0], "ms": 30, "steps": 3})["ok"])
                    state = ask({"cmd": "dump"})["state"]
                    self.assertEqual(state["format"], "ease-mpe-state")
                    self.assertEqual(state["touches"][0]["bend"], 8363)
                    bad = ask({"cmd": "fly"})
                    self.assertFalse(bad["ok"])
                    self.assertTrue(ask({"cmd": "quit"})["ok"])
                self.assertEqual(proc.wait(timeout=10), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.communicate()

    def test_bad_touch(self):
        result = subprocess.run([sys.executable, "-m", "ease_mpe", "--no-gui", "--no-alsa", "--touch", "down id=1"],
                                cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2)
        self.assertIn("position", result.stderr)

    def test_help(self):
        result = subprocess.run([sys.executable, "-m", "ease_mpe", "--help"], cwd=ROOT, capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(result.returncode, 0)
        self.assertIn("--touch", result.stdout)


if __name__ == "__main__":
    unittest.main()
