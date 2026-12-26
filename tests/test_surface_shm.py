# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The remote surfaces' shared memory (native/include/easempe_surface.h, ease_mpe/surface_shm.py):
the ctypes mirror against the C layout (a C compiler; clang's cross targets), the protocol
between a client and a host in one process (also two threads each way), and a C client
(native/tests/test_surface.c --client) played by the Python host."""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from ease_mpe import surface_shm as shm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INCLUDE = os.path.join(ROOT, "native", "include")
C_TEST = os.path.join(ROOT, "native", "tests", "test_surface.c")

_built = {}


def build_c_test(tmp):
    """The C test program, built with the system's compiler (None without one)."""
    cc = shutil.which(os.environ.get("CC", "cc")) or shutil.which("gcc") or shutil.which("clang")
    if cc is None:
        return None
    out = os.path.join(tmp, "test_surface")
    r = subprocess.run([cc, "-std=gnu11", "-O2", "-Wall", "-Wextra", "-I", INCLUDE, C_TEST, "-o", out, "-lpthread"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return out


class LayoutTest(unittest.TestCase):
    def test_mirror_matches_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = build_c_test(tmp)
            if exe is None:
                self.skipTest("no C compiler")
            lines = subprocess.run([exe, "--offsets"], capture_output=True, text=True, check=True).stdout.split("\n")
        types = {"easempe_surface": shm.Surface, "easempe_surface_header": shm.SurfaceHeader,
                 "easempe_surface_block": shm.SurfaceBlock, "easempe_surface_grid": shm.SurfaceGrid,
                 "easempe_surface_arc": shm.SurfaceArc, "easempe_surface_group": shm.SurfaceGroup,
                 "easempe_surface_labels": shm.SurfaceLabels, "easempe_surface_held": shm.SurfaceHeld,
                 "easempe_surface_ring": shm.SurfaceRing, "easempe_surface_event": shm.SurfaceEvent}
        n = 0
        for line in filter(None, lines):
            name, offset, size = line.split()
            if "." in name:
                tname, field = name.split(".")
                desc = getattr(types[tname], field)
                self.assertEqual((desc.offset, desc.size), (int(offset), int(size)), name)
            else:
                self.assertEqual(ctypes.sizeof(types[name]), int(size), name)
            n += 1
        self.assertGreater(n, 80)

    def test_data_models(self):
        """The header's own _Static_asserts on x86_64, aarch64, armv7 and i686 (syntax only), in C
        and C++."""
        clang = shutil.which("clang")
        if clang is None:
            self.skipTest("no clang")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "layout.c")
            with open(path, "w") as f:
                f.write('#include "easempe_surface.h"\n'
                        '_Static_assert(sizeof(easempe_surface) == 17472, "file");\n'
                        '_Static_assert(_Alignof(easempe_surface_event) <= 8, "event");\n')
            for target in ("x86_64-linux-gnu", "aarch64-linux-gnu", "armv7-linux-gnueabihf", "i686-linux-gnu"):
                for lang in ("c", "c++"):
                    r = subprocess.run([clang, f"--target={target}", "-ffreestanding", "-fsyntax-only",
                                        "-DEASEMPE_SURFACE_NO_POSIX", "-x", lang, "-I", INCLUDE, path],
                                       capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, f"{target} {lang}: {r.stderr}")


class SurfaceCase(unittest.TestCase):
    """A client's file in a temporary directory; attach() makes the host."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("EASEMPE_SURFACE_DIR")
        os.environ["EASEMPE_SURFACE_DIR"] = self.tmp.name
        self.path = shm.surface_path("norns", 1, create=True)
        self.client = shm.Client.create(self.path, "norns", 1, title="norns 2")
        self.host = None

    def tearDown(self):
        if self.host is not None:
            self.host.detach()
        self.client.remove()
        if self.old is None:
            del os.environ["EASEMPE_SURFACE_DIR"]
        else:
            os.environ["EASEMPE_SURFACE_DIR"] = self.old
        self.tmp.cleanup()

    def attach(self):
        self.host = shm.Host.attach(self.path)
        return self.host


class ProtocolTest(SurfaceCase):
    def test_paths_and_scan(self):
        self.assertEqual(self.path, os.path.join(self.tmp.name, "surface-norns-1.shm"))
        self.assertFalse(os.path.exists(self.path + ".tmp"))
        self.assertEqual(os.path.getsize(self.path), shm.SIZE)
        found = shm.scan()
        self.assertEqual(found, [(self.path, "norns", 1, 0)])
        host = self.attach()
        self.assertEqual(shm.scan()[0][3], os.getpid())
        self.assertEqual(host.client["title"], "norns 2")

    def test_one_host(self):
        self.attach()
        with self.assertRaises(BlockingIOError):
            shm.Host.attach(self.path)
        first_id = self.host.s.header.host_id
        self.host.detach()
        self.host = None
        self.assertFalse(self.client.host_alive())
        host = self.attach()
        self.assertNotEqual(host.s.header.host_id, first_id)  # a new attach: a new id

    def test_wrong_version(self):
        self.client.s.header.version_major = shm.VERSION_MAJOR + 1
        with self.assertRaises(OSError) as e:
            shm.Host.attach(self.path)
        self.assertEqual(e.exception.errno, shm.errno.EPROTO)

    def test_presence(self):
        host = self.attach()
        self.assertTrue(self.client.host_alive())
        self.assertTrue(host.client_alive())
        host.set_flags(shm.GRID_PLUGGED | shm.GRID_VISIBLE)
        self.assertEqual(self.client.host_flags, shm.GRID_PLUGGED | shm.GRID_VISIBLE)
        # a lapsed heartbeat: gone, also its flags
        host.s.header.host_heartbeat_ms = shm.beat(shm.now_ms() - shm.LAPSE_MS - 1)
        self.assertFalse(self.client.host_alive())
        self.assertEqual(self.client.host_flags, 0)
        self.client.s.header.client_heartbeat_ms = shm.beat(shm.now_ms() - shm.LAPSE_MS - 1)
        self.assertFalse(host.client_alive())
        self.assertEqual(shm.scan(), [])
        self.client.heartbeat()
        self.assertTrue(host.client_alive())
        # the low 32 bits wrap
        self.assertTrue(shm.alive(shm.beat(0xFFFFFF00), 0x100000100))
        self.assertFalse(shm.alive(0, 5))
        self.assertEqual(shm.beat(1 << 32), 1)

    def test_wanted_and_requested(self):
        host = self.attach()
        self.client.want(grid=(16, 8), arc=4, events=shm.WANT_KEY_MOVE)
        self.assertEqual(host.client["grid"], (16, 8))
        self.assertEqual(host.client["arc"], 4)
        host.request(grid=(16, 16))
        self.assertEqual((self.client.s.header.grid_request_cols, self.client.s.header.grid_request_rows), (16, 16))

    def test_grid_frames(self):
        host = self.attach()
        self.assertEqual(host.seq("grid"), 0)
        level = [[(x + y) & 15 for x in range(16)] for y in range(8)]
        self.assertTrue(self.client.set_grid(level, 16, 8, intensity=12))
        self.assertEqual(host.seq("grid"), 2)
        self.assertFalse(self.client.set_grid(level, 16, 8, intensity=12))  # no change: seq stays
        self.assertEqual(host.seq("grid"), 2)
        g = host.read_grid()
        self.assertEqual((g.seq, g.cols, g.rows, g.intensity), (2, 16, 8, 12))
        self.assertEqual(g.level[3 * shm.GRID_COLS + 5], 8)
        self.assertEqual(g.level[3 * shm.GRID_COLS + 16], 0)  # outside the 16 columns
        self.assertTrue(self.client.set_grid(level, 16, 8, intensity=3))
        self.assertEqual(host.read_grid().seq, 4)
        # a writer in the middle: no copy
        self.client.s.grid.h.seq = 5
        self.assertIsNone(host.read_grid())

    def test_arc(self):
        host = self.attach()
        a = host.read_arc()
        self.assertEqual((a.rings, a.dot), (0, (-1.0,) * 4))
        rings = [[(i // 4) & 15 for i in range(64)] for _ in range(4)]
        self.assertTrue(self.client.set_arc(rings, dot=[0.25, None, 0.5], rings=4, intensity=9))
        a = host.read_arc()
        self.assertEqual((a.rings, a.intensity, a.level[64 + 9], a.dot), (4, 9, 2, (0.25, -1.0, 0.5, -1.0)))

    def test_labels(self):
        host = self.attach()
        self.assertTrue(self.client.set_labels(
            16, 8, keys={(2, 1): "rec", (3, 1): "überlang", (4, 1): "abcdefgü"}, title="REC  track 3",
            groups=[(8, 1, 14, 6, "speed"), (0, 7, 3, 7, "rows", shm.GROUP_REGION)], rings=["cut", "spd"],
            script="mlr", script_kind=shm.SCRIPT_OVERLAY))
        lb = host.read_labels()
        self.assertEqual((lb.cols, lb.rows, lb.title, lb.script, lb.script_kind), (16, 8, "REC  track 3", "mlr", 2))
        self.assertEqual(lb.keys[(2, 1)], "rec")
        self.assertEqual(lb.keys[(3, 1)], "überlan")  # 8 bytes
        self.assertEqual(lb.keys[(4, 1)], "abcdefg")  # cut at a character
        self.assertEqual(len(lb.keys), 3)
        self.assertEqual(lb.groups, [shm.Group(8, 1, 14, 6, shm.GROUP_OUTLINE, "speed"),
                                     shm.Group(0, 7, 3, 7, shm.GROUP_REGION, "rows")])
        self.assertEqual(lb.rings, ["cut", "spd", "", ""])
        seq = lb.seq
        self.assertFalse(self.client.set_labels(
            16, 8, keys={(2, 1): "rec", (3, 1): "überlang", (4, 1): "abcdefgü"}, title="REC  track 3",
            groups=[(8, 1, 14, 6, "speed"), (0, 7, 3, 7, "rows", shm.GROUP_REGION)], rings=["cut", "spd"],
            script="mlr", script_kind=shm.SCRIPT_OVERLAY))
        self.assertEqual(host.seq("labels"), seq)
        self.client.set_labels(16, 8, keys=[["a", "b"], ["c"]])  # rows of names
        self.assertEqual(host.read_labels().keys, {(0, 0): "a", (1, 0): "b", (0, 1): "c"})

    def test_events(self):
        host = self.attach()
        self.assertEqual(self.client.pop().kind, shm.EV_RESET)  # the attach
        self.assertIsNone(self.client.pop())
        host.key(3, 2, True, touch=4, fx=100, fy=200, z=300, flags=shm.EV_F_POS | shm.EV_F_Z, time_ns=1234)
        host.turn(1, -37, fine=True)
        host.ring_key(1, True)
        ev = self.client.pop()
        self.assertEqual(ev, shm.Event(1234, shm.EV_KEY, 4, 3, 2, 1, 100, 200, 300, shm.EV_F_POS | shm.EV_F_Z))
        ev = self.client.pop()
        self.assertEqual((ev.kind, ev.x, ev.value, ev.flags), (shm.EV_ENC, 1, -37, shm.EV_F_FINE))
        self.assertGreater(ev.time_ns, 0)
        self.assertEqual(self.client.pop().kind, shm.EV_ENC_KEY)
        self.assertEqual(self.client.read_held()[1:], ({(3, 2)}, 2))
        host.key(3, 2, False)
        self.assertEqual(self.client.pop().value, 0)
        self.assertEqual(self.client.read_held()[1], set())

    def test_overflow(self):
        host = self.attach()
        self.client.flush()
        for i in range(shm.EVENTS):
            self.assertTrue(host.turn(0, i + 1))
        self.assertFalse(host.key(5, 5, True))  # full: dropped, counted
        self.assertEqual(self.client.dropped, 1)
        # the held block knows what the ring lost
        self.assertEqual(self.client.read_held()[1], {(5, 5)})
        values = [e.value for e in self.client.pop_all()]
        self.assertEqual(values, list(range(1, shm.EVENTS + 1)))
        self.assertTrue(host.reset())
        self.assertEqual(self.client.pop().kind, shm.EV_RESET)
        self.assertEqual(self.client.read_held()[1], set())

    def test_index_wrap(self):
        host = self.attach()
        self.client.s.ring.head = self.client.s.ring.tail = 0xFFFFFFFE
        for i in range(5):
            host.turn(2, i)
        self.assertEqual([e.value for e in self.client.pop_all()], list(range(5)))
        self.assertEqual(self.client.s.ring.tail, 3)

    def test_threads(self):
        """The host pushes from one thread, the client takes in another; the client writes its grid
        while the host reads it: every event in order, no torn frame."""
        host = self.attach()
        self.client.flush()
        count = 5000
        got, torn, stop = [], [], threading.Event()

        def producer():
            i = 0
            while i < count:
                if host.turn(0, i, time_ns=i):
                    i += 1
                else:
                    time.sleep(0)  # full: let the others run

        def consumer():
            while len(got) < count:
                ev = self.client.pop()
                if ev is not None:
                    got.append(ev.value)
                else:
                    time.sleep(0)

        def drawer():
            last = 0
            while not stop.is_set():
                if host.seq("grid") == last:
                    time.sleep(0)
                    continue
                g = host.read_grid()
                if g is None:
                    continue
                last = g.seq
                if len(set(g.level)) != 1:
                    torn.append(g.seq)

        threads = [threading.Thread(target=f) for f in (producer, consumer, drawer)]
        interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-5)  # the threads interleave often, also inside a block's write
        try:
            for t in threads:
                t.start()
            frame = 0
            level = shm.Surface.grid.offset + shm.SurfaceGrid.level.offset
            row = shm.GRID_COLS
            while threads[1].is_alive():
                frame += 1
                v = bytes([frame & 15]) * row

                def fill():  # row by row: a wide window for a reader to come in between
                    for y in range(shm.GRID_ROWS):
                        ctypes.memmove(self.client.addr + level + y * row, v, row)
                self.client._write(self.client.s.grid.h, fill)
                time.sleep(0)
            stop.set()
        finally:
            sys.setswitchinterval(interval)
        for t in threads:
            t.join()
        self.assertEqual(got, list(range(count)))
        self.assertEqual(torn, [])
        self.assertGreater(frame, 10)


class WakeTest(SurfaceCase):
    """The client asleep in wait, the host's push and wake."""

    def test_wake(self):
        if not shm.FUTEX:
            self.skipTest("no futex syscall number for this machine")
        host = self.attach()
        self.client.flush()
        self.assertFalse(host.wake())  # nobody waits
        t0 = time.monotonic()
        self.assertFalse(self.client.wait(30))  # the timeout
        self.assertGreaterEqual(time.monotonic() - t0, 0.025)
        host.turn(0, 1)
        self.assertTrue(self.client.wait(5000))  # events there: no sleep
        self.client.flush()
        result = {}

        def sleeper():
            result["r"] = self.client.wait(5000)
            result["t"] = time.monotonic()

        t = threading.Thread(target=sleeper)
        t.start()
        while not self.client.s.ring.waiting:
            time.sleep(0.001)
        time.sleep(0.02)  # in the kernel now
        pushed = time.monotonic()
        host.key(1, 1, True)
        self.assertTrue(host.wake())
        t.join(5)
        self.assertTrue(result["r"])
        self.assertLess(result["t"] - pushed, 1.0)  # woken, not the 5 s timeout
        self.assertEqual(self.client.s.ring.waiting, 0)
        self.assertEqual(self.client.pop().kind, shm.EV_KEY)

    def test_wake_c_client(self):
        """The C client sleeps in easempe_surface_wait (250 ms); the Python host wakes it."""
        if not shm.FUTEX:
            self.skipTest("no futex syscall number for this machine")
        with tempfile.TemporaryDirectory() as tmp:
            exe = build_c_test(tmp)
            if exe is None:
                self.skipTest("no C compiler")
            path = os.path.join(tmp, "surface-peer-0.shm")
            p = subprocess.Popen([exe, "--client", path, "2"], stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(p.stdout.readline().strip(), "ready")
                host = shm.Host.attach(path)
                try:
                    host.wake()
                    self.assertEqual(p.stdout.readline().strip(), "5 0 0 0")  # the attach's RESET
                    deadline = time.monotonic() + 2
                    while not host.s.ring.waiting and time.monotonic() < deadline:
                        time.sleep(0.001)
                    time.sleep(0.02)
                    pushed = time.monotonic()
                    host.key(2, 3, True)
                    self.assertTrue(host.wake())
                    self.assertEqual(p.stdout.readline().strip(), "1 2 3 1")
                    self.assertLess(time.monotonic() - pushed, 0.2)  # woken, not its 250 ms timeout
                finally:
                    host.detach()
                p.communicate(timeout=10)
            finally:
                if p.poll() is None:
                    p.kill()
            self.assertEqual(p.returncode, 0)


class CrossLanguageTest(unittest.TestCase):
    """A C client (the header's helpers), the Python host."""

    def test_c_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = build_c_test(tmp)
            if exe is None:
                self.skipTest("no C compiler")
            path = os.path.join(tmp, "surface-peer-0.shm")
            p = subprocess.Popen([exe, "--client", path, "4"], stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(p.stdout.readline().strip(), "ready")
                host = shm.Host.attach(path)
                try:
                    self.assertEqual(host.client["name"], "peer")
                    self.assertEqual(host.client["grid"], (16, 8))
                    g = host.read_grid()
                    self.assertEqual((g.cols, g.rows, g.intensity), (16, 8, 12))
                    self.assertEqual(g.level[7 * shm.GRID_COLS + 15], (15 + 7) & 15)
                    lb = host.read_labels()
                    self.assertEqual((lb.title, lb.keys, lb.groups[0].name), ("peer title", {(2, 1): "rec"}, "speed"))
                    host.key(1, 2, True)
                    host.turn(3, -512)
                    host.key(1, 2, False)
                finally:
                    host.detach()
                out, _ = p.communicate(timeout=10)
            finally:
                if p.poll() is None:
                    p.kill()
            self.assertEqual(p.returncode, 0)
            self.assertEqual(out.split("\n")[:4], ["5 0 0 0", "1 1 2 1", "3 3 0 -512", "1 1 2 0"])
            self.assertFalse(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
