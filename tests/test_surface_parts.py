# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The combined view's other parts (doc/CONTROL_SURFACE_PLAN.md §2, §10, phase 4) against a fake
norns (tests/fake_norns.py: grid, arc, K1-K3, E1-E3, a display), Qt-free: the layout by the
client's features and the user's switches, the host flags, the buttons (the held mask before
each event, K1 held with K2), the knobs (a circular drag, a vertical one, fine with a second
finger), the arc (ticks, fine, the centre key), the parts' events while the client starts, a
hidden part letting go, the display read only on a new frame. With the native engine: the
device's touches outside the grid come back as samples and reach the parts, the parts' events
are posted to the engine (one producer), in order with the touches, and the engine writes them
byte for byte as the Python host does (the ring, the held block, the held buttons)."""

import ctypes
import math
import os
import shutil
import tempfile
import unittest

from ease_mpe import native
from ease_mpe import surface_shm as shm
from ease_mpe.grid_host import GridHost
from ease_mpe.surface_layout import Parts as Spec, layout
from ease_mpe.surface_parts import FINE_KNOB, FINE_RING, KNOB_STEPS
from ease_mpe.touch import DOWN, MOVE, UP

from tests.fake_norns import FakeNorns, demo_frame

W, H = 1280, 720


class Clock:
    def __init__(self):
        self.ms = 1_000_000

    def __call__(self):
        return self.ms


def overlaps(a, b) -> bool:
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


class LayoutTest(unittest.TestCase):
    def check(self, lay, w, h):
        rects = [r for r in (lay.grid, lay.screen, lay.controls, lay.arc) if r is not None]
        for r in rects:
            self.assertGreaterEqual(r.x, -0.5, lay)
            self.assertGreaterEqual(r.y, -0.5, lay)
            self.assertLessEqual(r.x + r.w, w + 0.5, lay)
            self.assertLessEqual(r.y + r.h, h + 0.5, lay)
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                if {id(a), id(b)} != {id(lay.controls), id(lay.screen)}:  # a top strip's controls span the screen
                    self.assertFalse(overlaps(a, b), (a, b, lay))
        if lay.grid is not None:
            self.assertEqual(lay.key, lay.grid)
            cols = round(lay.grid.w / lay.key_size)
            self.assertEqual(lay.grid.w, lay.key_size * cols)  # whole keys, on whole pixels
            self.assertEqual(lay.grid.x, round(lay.grid.x))
            self.assertEqual(lay.grid.y, round(lay.grid.y))

    def test_grid_only_as_before(self):
        lay = layout(1280, 720, Spec((16, 8)))
        self.assertEqual(lay.arrangement, "grid")
        self.assertEqual(lay.key_size, 80)
        self.assertEqual((lay.grid.x, lay.grid.y, lay.grid.w, lay.grid.h), (0, 40, 1280, 640))
        self.assertEqual((lay.screen, lay.buttons, lay.knobs, lay.rings), (None, [], [], []))

    def test_norns_landscape(self):
        lay = layout(W, H, Spec((16, 8), 2.0, 3, 3, 4))
        self.check(lay, W, H)
        self.assertEqual(lay.arrangement, "top")
        self.assertAlmostEqual(lay.screen.w / lay.screen.h, 2.0)
        self.assertGreaterEqual(lay.screen.h, 150)  # not starved
        self.assertGreaterEqual(lay.key_size, 60)
        self.assertEqual((len(lay.buttons), len(lay.knobs), len(lay.rings)), (3, 3, 4))
        # norns' order: E1 and K1 left of the screen, E2 E3 over K2 K3 right of it
        self.assertLess(lay.knobs[0].x, lay.screen.x)
        self.assertLess(lay.buttons[0].x, lay.screen.x)
        self.assertLess(lay.knobs[0].y, lay.buttons[0].y)
        for i in (1, 2):
            self.assertGreater(lay.knobs[i].x, lay.screen.x + lay.screen.w)
            self.assertGreater(lay.buttons[i].x, lay.screen.x + lay.screen.w)
            self.assertLess(lay.knobs[i].y, lay.buttons[i].y)
        self.assertGreaterEqual(min(2 * c.r for c in lay.rings), 96)
        self.assertGreaterEqual(min(2 * c.r for c in lay.knobs), 52 * 0.78)

    def test_square_grid_takes_a_side_strip(self):
        lay = layout(W, H, Spec((16, 16), 2.0, 3, 3, 4))
        self.check(lay, W, H)
        self.assertEqual(lay.arrangement, "side")
        self.assertEqual(lay.key_size, 44)
        self.assertGreater(lay.screen.h, 150)

    def test_portrait_stacked(self):
        lay = layout(800, 1280, Spec((16, 8), 2.0, 3, 3, 4))
        self.check(lay, 800, 1280)
        self.assertLess(lay.screen.y + lay.screen.h, lay.grid.y)
        self.assertGreater(lay.rings[0].y, lay.grid.y + lay.grid.h)

    def test_parts_without_a_grid(self):
        lay = layout(W, H, Spec(None, 2.0, 3, 3, 0))
        self.assertEqual(lay.arrangement, "parts")
        self.assertIsNone(lay.grid)
        self.assertEqual((lay.key.w, lay.key.h), (W, H))
        self.assertGreater(lay.screen.h, 300)

    def test_many_sizes(self):
        for w, h in ((1280, 800), (1280, 720), (800, 480), (480, 320), (1920, 1200), (800, 1280), (600, 1024),
                     (200, 150)):
            for grid in ((16, 8), (8, 8), (16, 16), None):
                for screen, buttons, knobs, rings in ((2.0, 3, 3, 4), (2.0, 3, 3, 0), (None, 0, 0, 4),
                                                      (2.0, 0, 0, 0), (None, 3, 3, 0)):
                    lay = layout(w, h, Spec(grid, screen, buttons, knobs, rings))
                    self.check(lay, w, h)
                    self.assertEqual(len(lay.buttons), buttons, (w, h, grid))
                    self.assertEqual(len(lay.knobs), knobs)
                    self.assertEqual(len(lay.rings), rings)
                    self.assertEqual(lay.screen is not None, screen is not None)


class PartsCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ease-parts-")
        self.clock = Clock()
        self.norns = FakeNorns(self.dir, resources="/nowhere")
        self.norns.ready()
        self.c = self.norns.c
        self.h = GridHost(self.dir, clock=self.clock)
        self.h.set_active(True)
        self.h.set_visible(True)
        self.h.frame()
        self.h.frame_parts()
        self.h.set_view(W, H)
        self.c.pop_all()
        self.t = 1_000_000

    def tearDown(self):
        self.h.close()
        self.norns.remove()
        shutil.rmtree(self.dir, ignore_errors=True)

    # touches in the view's pixels (as RemoteSurface's touch area gives them: normalised to the key rect)
    def touch(self, kind, tid, px, py):
        k = self.h.layout.key
        self.t += 1000
        self.h.touch(kind, tid, (px - k.x) / k.w, (py - k.y) / k.h, self.t)

    def frame(self):
        self.h.flush()

    def events(self):
        return [(e.kind, e.x, e.value, e.flags) for e in self.c.pop_all()]

    def circle(self, tid, c, turns, steps=48, radius=0.8, start=0.0, lift=True):
        """A finger around circle c by `turns` (+ clockwise), a frame per step."""
        a0 = start * 2 * math.pi - math.pi / 2
        self.touch(DOWN, tid, c.x + radius * c.r * math.cos(a0), c.y + radius * c.r * math.sin(a0))
        for i in range(1, steps + 1):
            a = a0 + turns * 2 * math.pi * i / steps
            self.touch(MOVE, tid, c.x + radius * c.r * math.cos(a), c.y + radius * c.r * math.sin(a))
            self.frame()
        if lift:
            self.touch(UP, tid, c.x, c.y)
            self.frame()


class FlagsTest(PartsCase):
    def test_plugged_and_visible(self):
        all_flags = (shm.GRID_PLUGGED | shm.GRID_VISIBLE | shm.ARC_PLUGGED | shm.ARC_VISIBLE | shm.BUTTONS_PLUGGED
                     | shm.BUTTONS_VISIBLE | shm.KNOBS_PLUGGED | shm.KNOBS_VISIBLE | shm.DISPLAY_PLUGGED
                     | shm.DISPLAY_VISIBLE)
        self.assertEqual(self.c.host_flags, all_flags)
        self.h.set_show(display=False, arc=False)
        self.assertEqual(self.c.host_flags, all_flags & ~(shm.DISPLAY_VISIBLE | shm.ARC_VISIBLE))
        self.assertIsNone(self.h.layout.screen)
        self.assertEqual(self.h.layout.rings, [])
        self.h.set_show(controls=False)
        self.assertEqual(self.c.host_flags & (shm.BUTTONS_VISIBLE | shm.KNOBS_VISIBLE), 0)
        self.h.set_show(display=True, controls=True, arc=True)
        self.h.set_visible(False)  # hidden (the input gate): nothing visible, everything plugged
        self.assertEqual(self.c.host_flags, all_flags & ~(shm.GRID_VISIBLE | shm.ARC_VISIBLE | shm.BUTTONS_VISIBLE
                                                          | shm.KNOBS_VISIBLE | shm.DISPLAY_VISIBLE))

    def test_by_features(self):
        """A grid-only client: the grid fills the view, only GRID flags."""
        self.h.close()
        self.norns.remove()
        c = shm.Client.create(os.path.join(self.dir, "surface-demo-0.shm"), "demo", 0, features=shm.F_GRID)
        c.want(grid=(16, 8))
        c.set_state(shm.READY)
        h = GridHost(self.dir, clock=self.clock)
        try:
            h.set_active(True)
            h.set_visible(True)
            h.set_view(W, H)
            self.assertEqual(h.layout.arrangement, "grid")
            self.assertEqual(c.host_flags, shm.GRID_PLUGGED | shm.GRID_VISIBLE)
        finally:
            h.close()
            c.remove()


class ButtonsTest(PartsCase):
    def test_tap_and_mask(self):
        b = self.h.layout.buttons[1]
        self.touch(DOWN, 1, b.x, b.y)
        self.frame()
        self.assertEqual(self.c.read_buttons_held()[1], 0b010)
        self.touch(MOVE, 1, b.x + 3 * b.r, b.y)  # slid off: still held
        self.touch(UP, 1, b.x + 3 * b.r, b.y)
        self.frame()
        self.assertEqual(self.events(), [(shm.EV_BUTTON, 1, 1, 0), (shm.EV_BUTTON, 1, 0, 0)])
        self.assertEqual(self.c.read_buttons_held()[1], 0)

    def test_k1_held_with_k2(self):
        """Two fingers: K1 (the modifier) held while K2 goes down and up; the mask before each."""
        k1, k2 = self.h.layout.buttons[0], self.h.layout.buttons[1]
        masks = []
        orig = self.h.host.push

        def push(kind, *a, **kw):
            if kind == shm.EV_BUTTON:
                masks.append(self.h.host.s.buttons_held.buttons)
            return orig(kind, *a, **kw)
        self.h.host.push = push
        self.touch(DOWN, 1, k1.x, k1.y)
        self.touch(DOWN, 2, k2.x, k2.y)
        self.touch(UP, 2, k2.x, k2.y)
        self.touch(UP, 1, k1.x, k1.y)
        evs = self.c.pop_all()
        self.assertEqual([(e.kind, e.x, e.value, e.touch) for e in evs],
                         [(shm.EV_BUTTON, 0, 1, 0), (shm.EV_BUTTON, 1, 1, 1), (shm.EV_BUTTON, 1, 0, 1),
                          (shm.EV_BUTTON, 0, 0, 0)])
        self.assertEqual(masks, [0b01, 0b11, 0b01, 0b00])
        self.assertEqual(evs[0].time_ns, 1_001_000_000)  # the touch's time

    def test_two_fingers_one_button(self):
        b = self.h.layout.buttons[2]
        self.touch(DOWN, 1, b.x, b.y)
        self.touch(DOWN, 2, b.x + 2, b.y)
        self.touch(UP, 1, b.x, b.y)
        self.assertEqual(self.events(), [(shm.EV_BUTTON, 2, 1, 0)])
        self.touch(UP, 2, b.x, b.y)
        self.assertEqual(self.events(), [(shm.EV_BUTTON, 2, 0, 0)])

    def test_starting_still_sends(self):
        self.c.set_state(shm.STARTING)
        self.h.tick()
        self.assertEqual(self.h.info()["state"], shm.STARTING)
        b = self.h.layout.buttons[1]
        self.touch(DOWN, 1, b.x, b.y)
        self.touch(UP, 1, b.x, b.y)
        self.assertEqual(self.events(), [(shm.EV_BUTTON, 1, 1, 0), (shm.EV_BUTTON, 1, 0, 0)])

    def test_hidden_part_lets_go(self):
        k1 = self.h.layout.buttons[0]
        self.touch(DOWN, 1, k1.x, k1.y)
        self.h.set_show(controls=False)
        self.assertEqual(self.events(), [(shm.EV_BUTTON, 0, 1, 0), (shm.EV_BUTTON, 0, 0, 0)])
        self.assertEqual(self.c.read_buttons_held()[1], 0)
        self.touch(UP, 1, k1.x, k1.y)
        self.assertEqual(self.events(), [])
        # shown again, a button held, the surface hidden: EV_RESET, the mask cleared
        self.h.set_show(controls=True)
        self.touch(DOWN, 2, k1.x, k1.y)
        self.h.set_visible(False)
        self.assertEqual([e[0] for e in self.events()], [shm.EV_BUTTON, shm.EV_RESET])
        self.assertEqual(self.c.read_buttons_held()[1], 0)
        self.assertFalse(self.h.parts.holding())


class KnobsTest(PartsCase):
    def total(self, evs, kind=shm.EV_KNOB, index=None):
        return sum(v for k, x, v, f in evs if k == kind and (index is None or x == index))

    def test_circular(self):
        e2 = self.h.layout.knobs[1]
        self.circle(1, e2, 1.0)
        evs = self.events()
        self.assertEqual(self.total(evs), KNOB_STEPS)
        self.assertTrue(all(k == shm.EV_KNOB and x == 1 and f == 0 for k, x, v, f in evs))
        self.assertLessEqual(len(evs), 48)  # one per frame at most
        self.circle(1, e2, -0.5)
        self.assertEqual(self.total(self.events()), -KNOB_STEPS // 2)
        self.assertEqual(self.h.parts.knob_position[1], KNOB_STEPS // 2)

    def test_client_steps(self):
        self.c.set_controls([("K1", True, None), "K2", "K3"], ["E1", ("E2", 12), "E3"])
        self.h.frame_parts()
        self.circle(1, self.h.layout.knobs[1], 1.0)
        self.assertEqual(self.total(self.events()), 12)

    def test_vertical_in_the_centre(self):
        e1 = self.h.layout.knobs[0]
        self.touch(DOWN, 1, e1.x, e1.y)
        for i in range(1, 11):  # up by the knob's height: a quarter turn
            self.touch(MOVE, 1, e1.x, e1.y - 2 * e1.r * i / 10)
            self.frame()
        self.touch(UP, 1, e1.x, e1.y)
        self.assertEqual(self.total(self.events()), KNOB_STEPS // 4)

    def test_fine(self):
        """A second finger resting on the strip: a quarter of the steps, flagged FINE, none lost."""
        lay = self.h.layout
        e3 = lay.knobs[2]
        rest = (lay.screen.x + lay.screen.w + 2, lay.controls.y + lay.controls.h / 2)  # between E2 and K2
        self.assertTrue(lay.controls.contains(*rest))
        self.touch(DOWN, 9, *rest)
        self.circle(1, e3, 1.0, steps=96)
        evs = self.events()
        self.assertEqual(self.total(evs), round(KNOB_STEPS * FINE_KNOB))
        self.assertTrue(all(f == shm.EV_F_FINE for k, x, v, f in evs))
        self.touch(UP, 9, *rest)
        # a second finger on the same knob (after the one turning it) makes it fine too
        self.touch(DOWN, 1, e3.x, e3.y - 0.8 * e3.r)
        self.touch(DOWN, 8, e3.x + e3.r * 0.5, e3.y + e3.r * 0.5)
        for i in range(1, 97):
            a = -math.pi / 2 - 2 * math.pi * i / 96
            self.touch(MOVE, 1, e3.x + 0.8 * e3.r * math.cos(a), e3.y + 0.8 * e3.r * math.sin(a))
            self.frame()
        evs = self.events()
        self.assertEqual(self.total(evs), -round(KNOB_STEPS * FINE_KNOB))
        self.assertTrue(all(f == shm.EV_F_FINE for k, x, v, f in evs))

    def test_button_finger_is_not_fine(self):
        """K1 held while E2 turns (norns' alternate function): K1 is a button, not a rest."""
        k1 = self.h.layout.buttons[0]
        self.touch(DOWN, 9, k1.x, k1.y)
        self.circle(1, self.h.layout.knobs[1], 0.5)
        evs = self.events()
        self.assertEqual(evs[0], (shm.EV_BUTTON, 0, 1, 0))
        self.assertEqual(self.total(evs), KNOB_STEPS // 2)
        self.assertTrue(all(f == 0 for k, x, v, f in evs))


class ArcTest(PartsCase):
    def test_ticks(self):
        r = self.h.layout.rings[2]
        self.circle(1, r, 1.0, steps=64)
        evs = self.events()
        self.assertEqual(sum(v for k, x, v, f in evs if k == shm.EV_ENC and x == 2), shm.TICKS_PER_TURN)
        self.assertLessEqual(len(evs), 64)
        self.circle(1, r, -0.25, steps=16)
        self.assertEqual(sum(v for k, x, v, f in self.events()), -shm.TICKS_PER_TURN // 4)

    def test_one_event_per_frame_and_ring(self):
        r = self.h.layout.rings[0]
        self.touch(DOWN, 1, r.x, r.y - 0.8 * r.r)
        for i in range(1, 9):  # eight moves, one frame
            a = -math.pi / 2 + i * math.pi / 32
            self.touch(MOVE, 1, r.x + 0.8 * r.r * math.cos(a), r.y + 0.8 * r.r * math.sin(a))
        self.frame()
        evs = self.events()
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0][2], shm.TICKS_PER_TURN // 8)

    def test_fine(self):
        lay = self.h.layout
        r = lay.rings[1]
        corner = (lay.arc.x + 2, lay.arc.y + lay.arc.h - 2)  # the arc's background
        self.assertTrue(all(c.distance(*corner) > c.r * 1.15 for c in lay.rings))
        self.touch(DOWN, 9, *corner)
        self.circle(1, r, 1.0, steps=64)
        evs = self.events()
        self.assertEqual(sum(v for k, x, v, f in evs), round(shm.TICKS_PER_TURN * FINE_RING))
        self.assertTrue(all(f == shm.EV_F_FINE for k, x, v, f in evs))

    def test_centre_key(self):
        r = self.h.layout.rings[3]
        self.touch(DOWN, 1, r.x + 2, r.y)
        self.assertEqual(self.c.read_held()[2], 0b1000)
        self.touch(MOVE, 1, r.x + 0.3 * r.r, r.y + 0.2 * r.r)  # the key doesn't turn
        self.frame()
        self.touch(UP, 1, r.x, r.y)
        self.assertEqual(self.events(), [(shm.EV_ENC_KEY, 3, 1, 0), (shm.EV_ENC_KEY, 3, 0, 0)])
        self.assertEqual(self.c.read_held()[2], 0)

    def test_hidden_arc_lets_go(self):
        r = self.h.layout.rings[0]
        self.touch(DOWN, 1, r.x, r.y)
        self.h.set_show(arc=False)
        self.assertEqual(self.events(), [(shm.EV_ENC_KEY, 0, 1, 0), (shm.EV_ENC_KEY, 0, 0, 0)])
        self.assertEqual(self.c.read_held()[2], 0)

    def test_grid_touches_stay_the_grid(self):
        g = self.h.layout.grid
        self.touch(DOWN, 1, g.x + 5, g.y + 5)
        self.touch(MOVE, 1, g.x - 300, g.y - 300)  # off the grid, over the strip: still the grid's finger
        self.touch(UP, 1, g.x - 300, g.y - 300)
        self.assertEqual([(e[0], e[1], e[2]) for e in self.events()], [(shm.EV_KEY, 0, 1), (shm.EV_KEY, 0, 0)])


class DisplayTest(PartsCase):
    def test_read_on_a_new_frame_only(self):
        self.assertIsNone(self.h.display)
        self.assertEqual(self.h.display_info.format, shm.DISPLAY_NORNS_ND)
        self.assertEqual(self.h.frame_parts(), set())
        frame = demo_frame(1)
        self.c.publish_display(frame)
        self.assertEqual(self.h.frame_parts(), {"display"})
        self.assertEqual(self.h.display, (1, frame))
        self.assertEqual(self.h.frame_parts(), set())
        self.h.set_show(display=False)  # not read while hidden
        self.c.publish_display(demo_frame(2))
        self.assertEqual(self.h.frame_parts(), set())
        self.h.set_show(display=True)
        self.assertEqual(self.h.frame_parts(), {"display"})
        self.assertEqual(self.h.display[0], 2)


EV_SYN, EV_ABS = 0, 3
SLOT, X, Y, TID = 0x2F, 0x35, 0x36, 0x39


@unittest.skipUnless(native.available(), "libeasempe not available")
class NativePartsTest(unittest.TestCase):
    def setUp(self):
        self.dirs, self.hosts, self.norns, self.engines = [], [], [], []
        self.clock = Clock()

    def tearDown(self):
        for h in self.hosts:
            h.close()
        for e in self.engines:
            e.close()
        for n in self.norns:
            n.remove()
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def side(self):
        d = tempfile.mkdtemp(prefix="ease-parts-native-")
        self.dirs.append(d)
        n = FakeNorns(d, resources="")
        n.ready()
        self.norns.append(n)
        h = GridHost(d, clock=self.clock)
        self.hosts.append(h)
        h.set_active(True)
        h.set_visible(True)
        h.frame()
        h.frame_parts()
        h.set_view(W, H)
        n.c.pop_all()
        return n.c, h

    def engine(self):
        e = native.NativeEngine(device=None, rt_priority=0)
        self.engines.append(e)
        return e

    def test_device_touches_outside_the_grid(self):
        """The device's touches: on the grid the engine writes the keys; on K2 and E2 (outside the
        grid rect) they come back as samples, the host's parts take them and post the events to
        the engine, which stays the only writer."""
        c, h = self.side()
        engine = self.engine()
        lay = h.layout
        engine.set_device_info(native.device_info(W, H, slots=10))  # a device unit a pixel
        key = lay.key
        engine.set_transform(native.make_transform(screen=(W, H), grid_rect=(key.x, key.y, key.w, key.h)))
        engine.set_device_input(True)
        engine.set_sampling(True)
        h.set_native(engine)
        self.assertTrue(h.native_writes)
        c.pop_all()
        pushed = h.host.push
        writes = []
        h.host.push = lambda *a, **kw: writes.append(a) or pushed(*a, **kw)
        k2, e2, g = lay.buttons[1], lay.knobs[1], lay.grid
        t = [20, 0]

        def frame_(tid, x=None, y=None, slot=0):
            t[1] += 10_000
            evs = [(t[0], t[1], EV_ABS, SLOT, slot)]
            if tid is not None:
                evs.append((t[0], t[1], EV_ABS, TID, tid))
            if x is not None:
                evs += [(t[0], t[1], EV_ABS, X, round(x)), (t[0], t[1], EV_ABS, Y, round(y))]
            evs.append((t[0], t[1], EV_SYN, 0, 0))
            engine.feed_events(evs)

        def poll():
            engine.sync()
            h.samples(engine.read_samples())
            h.flush()
            engine.sync()

        frame_(1, g.x + 5, g.y + 5)  # a grid key (the engine)
        frame_(2, k2.x, k2.y, slot=1)  # K2: a sample for the parts
        poll()
        frame_(-1, slot=1)
        # E2 0.3 turns clockwise (7.2 detents)
        a0 = -math.pi / 2
        frame_(3, e2.x + 0.8 * e2.r * math.cos(a0), e2.y + 0.8 * e2.r * math.sin(a0), slot=2)
        poll()
        for i in range(1, 13):
            a = a0 + (0.6 * math.pi) * i / 12
            frame_(None, e2.x + 0.8 * e2.r * math.cos(a), e2.y + 0.8 * e2.r * math.sin(a), slot=2)
            poll()
        frame_(-1, slot=2)
        frame_(-1, slot=0)
        poll()
        evs = c.pop_all()
        self.assertEqual(writes, [])  # the Python host wrote nothing
        kinds = [(e.kind, e.x, e.value) for e in evs if e.kind != shm.EV_KNOB]
        self.assertEqual(kinds, [(shm.EV_KEY, 0, 1), (shm.EV_BUTTON, 1, 1), (shm.EV_BUTTON, 1, 0),
                                 (shm.EV_KEY, 0, 0)])
        self.assertEqual(sum(e.value for e in evs if e.kind == shm.EV_KNOB and e.x == 1), 7)
        self.assertEqual(c.read_buttons_held()[1], 0)
        button = next(e for e in evs if e.kind == shm.EV_BUTTON)
        self.assertEqual(button.time_ns, 20_020_000_000)  # the device frame's time

    def test_post_order_with_touches(self):
        """Mouse touches (to the engine) and a button (posted) keep their order."""
        c, h = self.side()
        engine = self.engine()
        h.set_native(engine)
        c.pop_all()
        lay = h.layout
        k = lay.key
        k1 = lay.buttons[0]

        def tp(kind, tid, px, py, t):
            h.touch(kind, tid, (px - k.x) / k.w, (py - k.y) / k.h, t)
        tp(DOWN, 1, k.x + 5, k.y + 5, 1_000)
        tp(DOWN, 2, k1.x, k1.y, 2_000)
        tp(UP, 1, k.x + 5, k.y + 5, 3_000)
        tp(UP, 2, k1.x, k1.y, 4_000)
        h.flush()
        engine.sync()
        self.assertEqual([(e.kind, e.value, e.time_ns) for e in c.pop_all()],
                         [(shm.EV_KEY, 1, 1_000_000), (shm.EV_BUTTON, 1, 2_000_000), (shm.EV_KEY, 0, 3_000_000),
                          (shm.EV_BUTTON, 0, 4_000_000)])

    def test_release_and_take_back(self):
        """The engine's release (the surface hidden) and the take-back put the posted buttons and
        ring keys up (EV_RESET, the held words cleared); the host writes again after the sync."""
        c, h = self.side()
        engine = self.engine()
        h.set_native(engine)
        c.pop_all()
        lay, k = h.layout, h.layout.key
        r = lay.rings[0]
        h.touch(DOWN, 1, (r.x - k.x) / k.w, (r.y - k.y) / k.h, 1_000)
        h.touch(DOWN, 2, (lay.buttons[2].x - k.x) / k.w, (lay.buttons[2].y - k.y) / k.h, 2_000)
        engine.sync()
        self.assertEqual(c.read_held()[2], 1)
        self.assertEqual(c.read_buttons_held()[1], 0b100)
        h.set_visible(False)
        engine.sync()
        self.assertEqual([e.kind for e in c.pop_all()], [shm.EV_ENC_KEY, shm.EV_BUTTON, shm.EV_RESET])
        self.assertEqual((c.read_held()[2], c.read_buttons_held()[1]), (0, 0))
        self.assertFalse(h.parts.holding())
        h.set_visible(True)
        h.touch(DOWN, 3, (r.x - k.x) / k.w, (r.y - k.y) / k.h, 3_000)
        h.set_native(None)  # the take-back: the engine lets go, then the host writes
        self.assertFalse(h.native_writes)
        self.assertEqual([e.kind for e in c.pop_all()], [shm.EV_ENC_KEY, shm.EV_RESET])
        self.assertEqual(c.read_held()[2], 0)
        h.touch(DOWN, 4, (r.x - k.x) / k.w, (r.y - k.y) / k.h, 4_000)
        self.assertEqual([(e.kind, e.value) for e in c.pop_all()], [(shm.EV_ENC_KEY, 1)])

    def test_parity(self):
        """The same buttons, knobs, rings and ring keys through the Python host and through the
        engine (posted): the rings' slots, the held blocks and the held buttons byte for byte."""
        import random
        cp, hp = self.side()
        cn, hn = self.side()
        engine = self.engine()
        hn.set_native(engine)
        self.assertTrue(hn.native_writes)
        self.assertFalse(hp.native_writes)
        lay = hp.layout
        targets = [(b.x, b.y) for b in lay.buttons] + [(r.x, r.y) for r in lay.rings]
        rnd = random.Random(7)
        down: dict[int, tuple[float, float]] = {}
        script = []  # (kind, id, x, y) in the view's pixels, None: a frame's end
        for step in range(400):
            if step % 7 == 6:
                script.append(None)
                continue
            tid = rnd.randrange(6)
            if tid not in down:
                if rnd.random() < 0.6:
                    x, y = rnd.choice(targets)
                else:  # a knob's or a ring's rim
                    c = rnd.choice(lay.knobs + lay.rings)
                    a = rnd.uniform(0, 2 * math.pi)
                    x, y = c.x + 0.8 * c.r * math.cos(a), c.y + 0.8 * c.r * math.sin(a)
                down[tid] = (x, y)
                script.append((DOWN, tid, x, y))
            elif rnd.random() < 0.5:
                script.append((UP, tid, *down.pop(tid)))
            else:
                x, y = down[tid]
                down[tid] = (x + rnd.uniform(-15, 15), y + rnd.uniform(-15, 15))
                script.append((MOVE, tid, *down[tid]))
        for h in (hp, hn):
            k = h.layout.key
            t = 1_000
            for item in script:
                t += 1_000
                if item is None:
                    h.flush()
                    continue
                kind, tid, x, y = item
                h.touch(kind, tid, (x - k.x) / k.w, (y - k.y) / k.h, t)
        hp.flush()
        hn.flush()
        engine.sync()
        self.assertGreater(cp.s.ring.head, 50)
        size = ctypes.sizeof(shm.SurfaceEvent)
        raw = {}
        for name, c in (("py", cp), ("native", cn)):
            slots = bytearray(ctypes.string_at(c.addr + shm.Surface.events.offset, shm.EVENTS * size))
            for i in range(shm.EVENTS):
                if slots[i * size + 8] == shm.EV_RESET:  # its time: the host's clock at the reset
                    slots[i * size:i * size + 8] = bytes(8)
            raw[name] = (c.s.ring.head, bytes(slots),
                         ctypes.string_at(c.addr + shm.Surface.held.offset, ctypes.sizeof(shm.SurfaceHeld)),
                         ctypes.string_at(c.addr + shm.Surface.buttons_held.offset,
                                          ctypes.sizeof(shm.SurfaceButtonsHeld)))
        self.assertEqual(raw["native"], raw["py"])
        # and the release: EV_RESET (its time aside) and the cleared words alike
        hp.set_visible(False)
        hn.set_visible(False)
        engine.sync()
        self.assertEqual(cn.s.ring.head, cp.s.ring.head)
        for c in (cp, cn):
            self.assertEqual((*c.read_held()[1:], c.read_buttons_held()[1]), (set(), 0, 0))


if __name__ == "__main__":
    unittest.main()
