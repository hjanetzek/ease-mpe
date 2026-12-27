# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""A fake norns as a surface client (what norns-ease's headless_devices.cc offers): the grid
(16 x 8), the arc (4 rings), K1-K3 (K1 a modifier) and E1-E3, the display in norns' display list
format (128 x 64, its fonts in ``resources``), client_state STARTING until ``ready()``. And a
small encoder of norns' display list "ND" v1 (norns-ease linux/display-list.md) for frames to
publish: norns_host.display only decodes."""

import os
import struct

from ease_mpe import surface_shm as shm

ND_CLEAR, ND_LEVEL, ND_LINE_WIDTH, ND_ANTIALIAS = 0x04, 0x05, 0x06, 0x0A
ND_MOVE, ND_LINE, ND_ARC, ND_RECT = 0x10, 0x11, 0x13, 0x14
ND_STROKE, ND_FILL, ND_TEXT = 0x20, 0x21, 0x30

FEATURES = (shm.F_GRID | shm.F_ARC | shm.F_LABELS | shm.F_BUTTONS | shm.F_KNOBS | shm.F_DISPLAY)


def fonts_dir() -> str | None:
    """norns' fonts if norns_host finds them (or norns-ease's checkout next to this one)."""
    try:
        from norns_host import display
        d = display.default_fonts_dir()
        if d:
            return d
    except ImportError:
        pass
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for d in (os.path.join(here, "..", "plugins", "noodles", "resources"),
              os.path.expanduser("~/bastel/github/plugins/noodles/resources")):
        if os.path.exists(os.path.join(d, "norns.ttf")):
            return os.path.abspath(d)
    return None


def op(code: int, payload: bytes = b"") -> bytes:
    payload += bytes(-len(payload) % 4)
    return struct.pack("<HHI", code, 0, len(payload)) + payload


def clear() -> bytes:
    return op(ND_CLEAR)


def level(v: int) -> bytes:
    return op(ND_LEVEL, struct.pack("<I", v))


def rect(x, y, w, h) -> bytes:
    return op(ND_RECT, struct.pack("<4f", x, y, w, h))


def move(x, y) -> bytes:
    return op(ND_MOVE, struct.pack("<2f", x, y))


def line(x, y) -> bytes:
    return op(ND_LINE, struct.pack("<2f", x, y))


def arc(x, y, r, a1, a2) -> bytes:
    return op(ND_ARC, struct.pack("<5f", x, y, r, a1, a2))


def line_width(w) -> bytes:
    return op(ND_LINE_WIDTH, struct.pack("<f", w))


def fill() -> bytes:
    return op(ND_FILL)


def stroke() -> bytes:
    return op(ND_STROKE)


def text(x: float, y: float, s: str, size: float = 8.0, fonts: str | None = None, file: str = "norns.ttf") -> bytes:
    """A TEXT op laid out with the font file's glyphs (QRawFont; without the file or Qt: no
    glyphs, the replayer then draws nothing for it)."""
    glyphs = []
    path = os.path.join(fonts, file) if fonts else None
    if path and os.path.exists(path):
        from PySide6.QtGui import QFont, QRawFont
        raw = QRawFont(path, size, QFont.PreferNoHinting)
        if raw.isValid():
            idx = raw.glyphIndexesForString(s)
            adv = raw.advancesForGlyphIndexes(idx)
            px = x
            for g, a in zip(idx, adv):
                glyphs.append((g, px, y))
                px += a.x()
    t, f = s.encode(), file.encode()
    payload = struct.pack("<fIIII", size, 0, len(glyphs), len(t), len(f))
    payload += b"".join(struct.pack("<Iff", g, gx, gy) for g, gx, gy in glyphs) + t + f
    return op(ND_TEXT, payload)


def frame(ops: list[bytes], width: int = 128, height: int = 64) -> bytes:
    """An ND v1 display list of ops."""
    return b"ND" + bytes([1, 16]) + struct.pack("<HHIHH", width, height, len(ops), 0, 0) + b"".join(ops)


def demo_frame(n: int = 0, fonts: str | None = None) -> bytes:
    """A norns-like screen: a title, a parameter bar, a dial (n moves them)."""
    v = (n * 7) % 100
    return frame([clear(), level(15), text(2, 9, "AWAKE", 8, fonts), level(4),
                  text(70, 9, f"step {n % 16 + 1}", 8, fonts),
                  level(15), rect(2, 20, 100, 6), stroke(), level(10), rect(3, 21, v, 4), fill(),
                  level(15), text(2, 40, f"rate {v}%", 8, fonts), line_width(2), level(8),
                  arc(108, 44, 12, 0, 6.2831), stroke(), level(15), move(108, 44),
                  line(108 + 10 * ((v % 25) / 25 - 0.5), 34), stroke(), level(6),
                  text(2, 60, "K2 play  K3 clear", 8, fonts)])


class FakeNorns:
    """norns' surface file as norns-ease makes it."""

    def __init__(self, directory: str, instance: int = 0, resources: str | None = None, features: int = FEATURES,
                 rings: int = 4):
        self.path = os.path.join(directory, f"surface-norns-{instance}.shm")
        self.c = shm.Client.create(self.path, "norns", instance, features=features, title=f"norns {instance}")
        self.c.want(grid=(16, 8), arc=rings if features & shm.F_ARC else 0)
        if features & (shm.F_BUTTONS | shm.F_KNOBS):
            self.c.set_controls([("K1", True, None), "K2", "K3"], ["E1", "E2", "E3"])
        self.resources = resources if resources is not None else (fonts_dir() or "")
        if features & shm.F_DISPLAY:
            self.c.set_display(shm.DISPLAY_NORNS_ND, 128, 64, self.resources)
        self.c.set_state(shm.STARTING)

    def ready(self) -> None:
        self.c.set_state(shm.READY)

    def publish(self, n: int = 0) -> None:
        self.c.publish_display(demo_frame(n, self.resources or None))

    def remove(self) -> None:
        if self.c.s is not None:
            self.c.remove()
