# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The thunder layout (pads.py "The thunder layout", README "Thunder layout"): the polygon pads'
hit and distance, the geometry (mirror symmetry, inside the panel, no overlaps, the overlay's
default notes), the feathers' slide, the hexagons' XYZ controllers, the function buttons, the
presets (the programmer's bar and a key, the CC preset, channel mode), the settings and the
command line."""

import json
import unittest

from ease_mpe import pads as pd
from ease_mpe.instrument import Instrument
from ease_mpe.main import parse_args, settings_from_args
from ease_mpe.output import RecordingOut
from ease_mpe.settings import Settings, SettingsError
from ease_mpe.touch import TouchEvent

ASPECT = 1280 / 648
SQUARE = ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0))
# The overlay's "Default Note Numbers"
DEFAULTS = {"1": 67, "2": 69, "3": 71, "4": 72, "S": 43, "6": 84, "7": 83, "8": 81, "9": 79,
            "C": 48, "D": 50, "E": 52, "F": 53, "G": 55, "I": 57, "L": 67, "M": 65, "N": 64, "O": 62, "P": 60,
            "K": 69, "H": 40, "J": 36}


def surface(aspect=ASPECT, **changes):
    return pd.build_surface(Settings().updated(surface="thunder", **changes), aspect)


def by_label(sf, label):
    return sf.pads[pd.THUNDER_ORDER.index(label)]


def corners(pad):
    return [pad.surface_point(x, y) for x, y in pad.vertices]


def separated(a, b) -> bool:
    """Two convex polygons (surface points) apart: a separating axis among their edges' normals."""
    for poly in (a, b):
        for i in range(len(poly)):
            (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % len(poly)]
            nx, ny = y1 - y0, x0 - x1
            pa = [nx * x + ny * y for x, y in a]
            pb = [nx * x + ny * y for x, y in b]
            if max(pa) <= min(pb) + 1e-12 or max(pb) <= min(pa) + 1e-12:
                return True
    return False


class PolygonTest(unittest.TestCase):
    def test_square(self):
        """The square's distance is the max norm; the margin moves the edges out along their normals."""
        for (x, y), want in (((0.0, 0.0), 0.0), ((0.5, 0.2), 0.5), ((1.0, 0.3), 1.0), ((-0.4, -1.5), 1.5),
                             ((2.0, 2.0), 2.0)):
            self.assertAlmostEqual(pd.polygon_distance(SQUARE, x, y, 0.0), want)
        self.assertAlmostEqual(pd.polygon_distance(SQUARE, 1.25, 0.0, 0.25), 1.0)
        self.assertAlmostEqual(pd.polygon_distance(SQUARE, 0.75, 0.0, 0.5), 0.5)
        # Orientation doesn't matter
        self.assertAlmostEqual(pd.polygon_distance(tuple(reversed(SQUARE)), 0.3, -0.7, 0.1),
                               pd.polygon_distance(SQUARE, 0.3, -0.7, 0.1))

    def test_triangle_scale(self):
        """The distance is the scale factor about the centre: a point on the polygon scaled by s
        has distance s (exact for convex polygons), on every edge."""
        tri = ((0.0, -1.0), (1.2, 0.8), (-0.9, 0.6))
        for i in range(3):
            (x0, y0), (x1, y1) = tri[i], tri[(i + 1) % 3]
            for f in (0.1, 0.5, 0.9):
                x, y = x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
                for s in (0.3, 1.0, 1.7):
                    self.assertAlmostEqual(pd.polygon_distance(tri, s * x, s * y, 0.0), s)

    def test_pad_hit(self):
        """A polygon pad: inside its drawn shape, its enlarged area, the nearest by h."""
        a = pd.Pad(0, 60, 0.3, 0.5, 0.1, 0.1, shape=pd.SHAPE_POLYGON,
                   vertices=tuple((0.1 * x, 0.1 * y) for x, y in SQUARE))
        b = pd.Pad(1, 62, 0.6, 0.5, 0.1, 0.1, shape=pd.SHAPE_POLYGON,
                   vertices=((0.0, -0.1), (0.1, 0.1), (-0.1, 0.1)))
        self.assertTrue(a.contains(0.099, 0.099))
        self.assertFalse(a.contains(0.101, 0.0))
        sf = pd.PadSurface("test", 1.0, [a, b], hit_scale=1.0)
        self.assertIs(sf.hit(0.39, 0.5)[0], a)
        self.assertIsNone(sf.hit(0.45, 0.5))
        sf.hit_scale = 2.5
        self.assertIs(sf.hit(0.43, 0.5)[0], a)  # h 1.3 of a, 3.4 of b: only a's area
        self.assertIs(sf.hit(0.49, 0.5)[0], a)  # 1.9 and 2.2: the nearer by h
        self.assertIs(sf.hit(0.52, 0.5)[0], b)  # 2.2 and 1.6


class GeometryTest(unittest.TestCase):
    def test_pads(self):
        sf = surface()
        self.assertEqual(len(sf.pads), 34)
        self.assertEqual([p.label for p in sf.pads[9:18]], ["1", "2", "3", "4", "S", "6", "7", "8", "9"])
        for p in sf.pads:
            self.assertEqual(p.shape, pd.SHAPE_POLYGON)
            self.assertTrue(3 <= len(p.vertices) <= pd.MAX_VERTICES)
            # Convex around the centre (the C model refuses anything else), either orientation
            n = len(p.vertices)
            (x0, y0), (x1, y1) = p.vertices[:2]
            sign = 1 if x0 * y1 - y0 * x1 > 0 else -1
            for i in range(n):
                (x0, y0), (x1, y1), (x2, y2) = p.vertices[i], p.vertices[(i + 1) % n], p.vertices[(i + 2) % n]
                self.assertGreater(sign * (x0 * y1 - y0 * x1), 0, p.label)
                self.assertGreaterEqual(sign * ((x1 - x0) * (y2 - y1) - (y1 - y0) * (x2 - x1)), 0, p.label)

    def test_default_notes(self):
        sf = surface()
        self.assertEqual({p.label: p.note for p in sf.pads if p.action == pd.ACTION_NOTE}, DEFAULTS)
        self.assertEqual([p.label for p in sf.pads if p.action == pd.ACTION_XYZ], ["A", "B"])
        self.assertEqual(by_label(sf, "A").ccs, (16, 17, 18))
        self.assertEqual(by_label(sf, "B").ccs, (19, 20, 21))
        self.assertEqual([p.ccs for p in sf.pads[:9] if p.action == pd.ACTION_BUTTON],
                         [(c,) for c in range(22, 30)])
        self.assertEqual(sf.pads[4].action, pd.ACTION_MODIFIER)
        self.assertEqual({p.label: p.preset for p in sf.pads if p.preset},
                         {"1": 1, "2": 2, "3": 3, "4": 4, "S": 5, "6": 6, "7": 7, "8": 8, "9": 9})

    def test_inside_panel_and_aspect(self):
        for aspect in (ASPECT, 1.0, 0.6, 3.0):
            sf = surface(aspect)
            x, y, w, h = sf.panel
            self.assertAlmostEqual(w / h, 586 / 340)
            self.assertLessEqual(w, aspect + 1e-9)
            self.assertLessEqual(h, 1.0 + 1e-9)
            self.assertAlmostEqual(x + w / 2, aspect / 2)
            for p in sf.pads:
                for cx, cy in corners(p):
                    self.assertTrue(x <= cx <= x + w and y <= cy <= y + h, (aspect, p.label))

    def test_no_overlaps(self):
        sf = surface()
        for i, a in enumerate(sf.pads):
            for b in sf.pads[i + 1:]:
                self.assertTrue(separated(corners(a), corners(b)), (a.label, b.label))

    def test_mirror(self):
        """The right half is the left's mirror image about the panel's centre line."""
        sf = surface()
        mid = sf.aspect / 2
        for right, left in pd.THUNDER_RIGHT:
            r, lp = by_label(sf, right), by_label(sf, left)
            self.assertAlmostEqual(r.cx, 2 * mid - lp.cx)
            self.assertAlmostEqual(r.cy, lp.cy)
            self.assertEqual(sorted((round(-x, 9), round(y, 9)) for x, y in r.vertices),
                             sorted((round(x, 9), round(y, 9)) for x, y in lp.vertices))
            if lp.axis is not None:
                self.assertAlmostEqual(r.axis[0], -lp.axis[0])
                self.assertAlmostEqual(r.axis[1], lp.axis[1])
        for label in ("bar", "S", "H", "J"):
            p = by_label(sf, label)
            self.assertAlmostEqual(p.cx, mid, places=9)

    def test_hit_every_key(self):
        sf = surface()
        for p in sf.pads:
            hit = sf.hit(p.cx / sf.aspect, p.cy)
            self.assertIs(hit[0], p, p.label)
        # Outside the panel: nothing (the enlarged areas reach a little beyond its keys only)
        self.assertIsNone(sf.hit(0.01, 0.5))

    def test_feathers_slide_from_the_hatch(self):
        """Every feather's slide runs from its lower (hatched) end upwards, through its centre."""
        sf = surface()
        feathers = [p for p in sf.pads if p.kind == pd.KIND_FEATHER]
        self.assertEqual(sorted(p.label for p in feathers), sorted("CDEFGILMNOPK"))
        for p in feathers:
            ax, ay, lo, hi, half = p.axis
            self.assertLess(ay, 0, p.label)  # the far end above
            self.assertLess(lo, 0)
            self.assertGreater(hi, 0)
            self.assertAlmostEqual(pd.polygon_distance(p.vertices, ax * lo, ay * lo, 0.0), 1.0)
            self.assertAlmostEqual(pd.polygon_distance(p.vertices, ax * hi, ay * hi, 0.0), 1.0)
            self.assertAlmostEqual(pd.along(p, ax * lo, ay * lo), 0.0)
            self.assertAlmostEqual(pd.along(p, ax * hi, ay * hi), 1.0)
            self.assertAlmostEqual(pd.along(p, 0.0, 0.0), -lo / (hi - lo))
            self.assertEqual(pd.along(p, ax * 2 * hi, ay * 2 * hi), 1.0)  # clamped


class PresetTest(unittest.TestCase):
    def test_parse(self):
        p = pd.parse_thunder_preset("scale=dorian tonic=D mode=channel transpose=-12")
        self.assertEqual((p.scale, p.tonic, p.mode, p.transpose), ("dorian", 2, "channel", -12))
        self.assertEqual(pd.parse_thunder_preset("mode=cc").mode, "cc")
        for bad in ("scale=nope", "mode=x", "tonic=H", "transpose=99", "what"):
            with self.assertRaises(pd.ThunderError):
                pd.parse_thunder_preset(bad)
        with self.assertRaises(SettingsError):
            Settings().updated(thunder_presets="scale=nope")

    def test_scales(self):
        """Presets 2-4: each key's degree from P in their scale; distinct where the default is."""
        sf = surface(thunder_preset=2)
        notes = {p.label: p.note for p in sf.pads if p.note is not None}
        self.assertEqual((notes["P"], notes["O"], notes["N"], notes["M"], notes["L"], notes["K"]),
                         (60, 62, 64, 67, 69, 72))  # C major pentatonic up from C4
        self.assertEqual((notes["I"], notes["G"], notes["J"]), (55, 52, 26))
        dorian = {p.label: p.note for p in surface(thunder_preset=3).pads if p.note is not None}
        self.assertEqual((dorian["P"], dorian["J"], dorian["6"]), (62, 38, 86))
        whole = {p.label: p.note for p in surface(thunder_preset=4).pads if p.note is not None}
        self.assertEqual((whole["P"], whole["O"], whole["J"]), (60, 62, 32))
        self.assertEqual(pd.thunder_preset_title(pd.THUNDER_PRESETS[2]), "D dorian")
        self.assertEqual(pd.thunder_preset_title(pd.THUNDER_PRESETS[8]), "C whole tone, channel")

    def test_mode(self):
        """Setting the preset sets its MIDI mode on the thunder surface (not from a saved state,
        not with a mode given, not on other surfaces)."""
        s = Settings().updated(surface="thunder")
        self.assertEqual(s.updated(thunder_preset=6).mode, "channel")
        self.assertEqual(s.updated(thunder_preset=6).updated(thunder_preset=2).mode, "mpe")
        self.assertEqual(s.updated(thunder_preset=7, mode="mpe").mode, "mpe")
        self.assertEqual(Settings().updated(thunder_preset=6).mode, "mpe")
        self.assertEqual(s.updated(thunder_preset=5).mode, "mpe")  # cc: as it was
        saved = s.updated(thunder_preset=6).updated(mode="mpe").state()
        self.assertEqual(Settings.from_state(json.loads(json.dumps(saved))).mode, "mpe")

    def test_state_round_trip(self):
        s = Settings().updated(surface="thunder", thunder_preset=3, thunder_hex_cc="1 2 3 4 5 6",
                               thunder_button_cc=[30, 31, 32, 33, 34, 35, 36, 37], thunder_cc_channel=9,
                               thunder_feather_bend=0.5, thunder_hit_scale=1.5,
                               thunder_presets="scale=minor tonic=A mode=channel;mode=cc")
        back = Settings.from_state(json.loads(json.dumps(s.state())))
        self.assertEqual(back, s)
        self.assertEqual(back.thunder_preset_texts[:2], ("scale=minor tonic=A mode=channel", "mode=cc"))
        self.assertEqual(back.thunder_preset_texts[2:], pd.THUNDER_PRESETS[2:])
        for bad in ({"thunder_preset": 10}, {"thunder_hex_cc": "1 2 3"}, {"thunder_button_cc": "1 2 3 4 5 6 7 200"},
                    {"thunder_feather_bend": 13}, {"thunder_hit_scale": 2.5}, {"thunder_cc_channel": 16}):
            with self.assertRaises(SettingsError):
                Settings().updated(**bad)

    def test_command_line(self):
        s = settings_from_args(parse_args(["--mode", "thunder", "--thunder-preset", "7", "--thunder-feather-bend",
                                           "--thunder-hex-cc", "1,2,3,4,5,6", "--thunder-cc-channel", "3"]))
        self.assertEqual((s.surface, s.mode, s.thunder_preset, s.thunder_feather_bend), ("thunder", "channel", 7, 1.0))
        self.assertEqual((s.thunder_hex_cc, s.thunder_cc_channel), ((1, 2, 3, 4, 5, 6), 2))
        s = settings_from_args(parse_args(["--mode", "thunder", "--thunder-preset", "7", "--midi-mode", "mpe"]))
        self.assertEqual(s.mode, "mpe")
        base = Settings().updated(surface="thunder")
        self.assertEqual(settings_from_args(parse_args(["--thunder-preset", "8"]), base).mode, "channel")
        s = settings_from_args(parse_args(["--mode", "thunder", "--thunder-feather-bend", "0.5"]))
        self.assertEqual(s.thunder_feather_bend, 0.5)


class PlayTest(unittest.TestCase):
    def setUp(self):
        self.rec = RecordingOut()

    def inst(self, **changes) -> Instrument:
        inst = Instrument(self.rec, Settings().updated(surface="thunder", **changes))
        inst.set_aspect(ASPECT)
        self.rec.messages.clear()
        return inst

    def touch(self, inst, kind, tid, label, lx=0.0, ly=0.0, **raw):
        p = by_label(inst.pads, label)
        px, py = p.surface_point(lx, ly)
        inst.touch(TouchEvent(kind, tid, px / inst.aspect, py, raw.get("pressure"), raw.get("size")))

    def along_point(self, inst, label, t, across=0.0):
        ax, ay, lo, hi, half = by_label(inst.pads, label).axis
        d = lo + (hi - lo) * t
        return ax * d - ay * across * half, ay * d + ax * across * half

    def cc(self, controller=None):
        return [(m[0], m[1], m[2]) for m in self.rec.messages if m[0] & 0xF0 == 0xB0
                and (controller is None or m[1] == controller)]

    def test_feather_slide(self):
        """A feather: CC74 0 at its hatched end, 127 at the far end; the note stays."""
        inst = self.inst()
        self.touch(inst, "down", 1, "D", *self.along_point(inst, "D", 0.0))
        self.assertEqual(self.rec.messages[-1][:2], bytes([0x91, 50]))
        self.assertEqual(self.cc(74)[-1][2], 0)
        values = []
        for k in range(1, 11):
            self.touch(inst, "move", 1, "D", *self.along_point(inst, "D", k / 10))
            values.append(inst.touches[1].timbre)
        self.assertEqual(values, [round(127 * k / 10) for k in range(1, 11)])
        self.assertEqual(self.cc(74)[-1][2], 127)
        # Beyond the far end: clamped
        self.touch(inst, "move", 1, "D", *self.along_point(inst, "D", 1.4))
        self.assertEqual(inst.touches[1].timbre, 127)
        self.assertEqual([m for m in self.rec.messages if m[0] & 0xF0 == 0xE0 and m[1:] != bytes([0, 64])], [])

    def test_feather_bend(self):
        """thunder_feather_bend: across the feather (right: up), from the touch-down point."""
        inst = self.inst(thunder_feather_bend=2)
        self.touch(inst, "down", 1, "M", *self.along_point(inst, "M", 0.5, -0.3))
        self.assertEqual(inst.touches[1].pitch, 65)
        self.touch(inst, "move", 1, "M", *self.along_point(inst, "M", 0.5, 0.2))
        self.assertAlmostEqual(inst.touches[1].pitch, 65 + 2 * 0.5, places=3)
        self.touch(inst, "move", 1, "M", *self.along_point(inst, "M", 0.5, 1.5))
        self.assertAlmostEqual(inst.touches[1].pitch, 67, places=3)  # clamped to one half width
        # pad_bend doesn't reach the feathers; it does the keys
        inst = self.inst(pad_bend="horizontal")
        self.touch(inst, "down", 2, "E", *self.along_point(inst, "E", 0.5))
        self.touch(inst, "move", 2, "E", *self.along_point(inst, "E", 0.5, 0.8))
        self.assertEqual(inst.touches[2].pitch, 52)

    def test_key_distance(self):
        """The keys: CC74 from the centre (0) to the edge and the margin beyond it (127)."""
        inst = self.inst(pad_timbre_margin=0)
        self.touch(inst, "down", 1, "H")
        self.assertEqual(inst.touches[1].timbre, 0)
        h = by_label(inst.pads, "H")
        x, y = h.vertices[2]
        self.touch(inst, "move", 1, "H", x / 2, y / 2)
        self.assertEqual(inst.touches[1].timbre, 64)
        self.touch(inst, "move", 1, "H", x, y)
        self.assertEqual(inst.touches[1].timbre, 127)

    def test_hexagon_xyz(self):
        """A hexagon: X, Y and Z as three controllers on the master channel, no note; changes
        only; Z 0 when it lifts."""
        inst = self.inst(z_source="pressure", z_in_max=100)
        a = by_label(inst.pads, "A")
        self.touch(inst, "down", 1, "A", 0.0, 0.0, pressure=50)
        self.assertEqual(self.cc(), [(0xB0, 16, 64), (0xB0, 17, 64), (0xB0, 18, 64)])
        self.assertEqual([m for m in self.rec.messages if m[0] & 0xF0 in (0x90, 0x80)], [])
        self.rec.messages.clear()
        self.touch(inst, "move", 1, "A", a.rx, 0.0, pressure=50)  # right: X only
        self.assertEqual(self.cc(), [(0xB0, 16, 127)])
        self.touch(inst, "move", 1, "A", a.rx, -a.ry, pressure=100)  # up, harder
        self.assertEqual(self.cc()[1:], [(0xB0, 17, 127), (0xB0, 18, 127)])
        info = inst.touches_info()[0]
        self.assertEqual((info["note"], info["timbre"], info["extra"], info["z"]), (-1, 127, 127, 127))
        self.rec.messages.clear()
        self.touch(inst, "up", 1, "A")
        self.assertEqual(self.cc(), [(0xB0, 18, 0)])
        # B on its own controllers, on thunder_cc_channel; Z off: X and Y only
        inst = self.inst(thunder_cc_channel=4)
        self.touch(inst, "down", 2, "B", 0.0, 0.0)
        self.touch(inst, "up", 2, "B")
        self.assertEqual(self.cc(), [(0xB4, 19, 64), (0xB4, 20, 64)])

    def test_function_buttons(self):
        inst = self.inst()
        self.touch(inst, "down", 1, "play")
        self.touch(inst, "up", 1, "play")
        self.assertEqual(self.cc(), [(0xB0, 26, 127), (0xB0, 26, 0)])
        self.touch(inst, "down", 2, "bar")  # the programmer's bar alone: silent
        self.touch(inst, "up", 2, "bar")
        self.assertEqual(len(self.rec.messages), 2)
        inst = self.inst(mode="channel", channel=None)  # nothing playable: no controllers
        self.touch(inst, "down", 1, "back")
        self.assertEqual(self.rec.messages, [])

    def test_preset_selection(self):
        """The bar held, key 6 struck: preset 6 (channel mode on channel 1), silently; then key 1
        plays G4 (67) on channel 1."""
        inst = self.inst()
        self.touch(inst, "down", 1, "D")  # a note held: released by the change
        self.touch(inst, "down", 2, "bar")
        self.touch(inst, "down", 3, "6")
        self.assertEqual((inst.settings.thunder_preset, inst.settings.mode), (6, "channel"))
        self.assertEqual([m[:2] for m in self.rec.messages if m[0] & 0xF0 == 0x90], [bytes([0x91, 50])])
        self.assertEqual(inst.touches, {})
        self.rec.messages.clear()
        self.touch(inst, "down", 4, "1")
        self.assertEqual(self.rec.messages[-1], bytes([0x90, 67, 100]))
        # The bar again and S: preset 5, the controllers
        self.touch(inst, "down", 5, "bar")
        self.touch(inst, "down", 6, "S")
        self.assertEqual(inst.settings.thunder_preset, 5)
        self.assertEqual(inst.pads.fit["mode"], "cc")

    def test_cc_preset(self):
        """Preset 5: the keys momentary controllers, the feathers sliders (0 at the hatched end),
        no notes."""
        inst = self.inst(thunder_preset=5)
        self.touch(inst, "down", 1, "2")
        self.touch(inst, "up", 1, "2")
        self.assertEqual(self.cc(), [(0xB0, 53, 127), (0xB0, 53, 0)])
        self.rec.messages.clear()
        self.touch(inst, "down", 2, "P", *self.along_point(inst, "P", 0.0))
        self.touch(inst, "move", 2, "P", *self.along_point(inst, "P", 0.5))
        self.touch(inst, "move", 2, "P", *self.along_point(inst, "P", 0.5001))  # the same value: not sent
        self.touch(inst, "move", 2, "P", *self.along_point(inst, "P", 1.0))
        self.touch(inst, "up", 2, "P")
        self.assertEqual(self.cc(), [(0xB0, 113, 0), (0xB0, 113, 64), (0xB0, 113, 127)])
        self.assertEqual([m for m in self.rec.messages if m[0] & 0xF0 == 0x90], [])

    def test_lit(self):
        """Held keys light; a controller touch lights its pad only (no note sounds)."""
        inst = self.inst()
        self.touch(inst, "down", 1, "A")
        self.touch(inst, "down", 2, "1")  # G4: L sounds too
        lit = inst.lit()
        self.assertEqual(lit[(32, 0)], "held")
        self.assertEqual(lit[(9, 0)], "held")
        self.assertEqual(lit[(pd.THUNDER_ORDER.index("L"), 0)], "sounding")
        self.assertNotIn((pd.THUNDER_ORDER.index("J"), 0), lit)


if __name__ == "__main__":
    unittest.main()
