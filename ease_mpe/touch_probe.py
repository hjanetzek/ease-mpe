# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Probe a multitouch screen for an MPE touch instrument: what evdev reports per finger.

Reads an evdev device read-only (no grab, the compositor keeps working), tracks the multitouch
slots (protocol B) and writes every frame as CSV, then a summary per touch:

- report rate (frames per second while the finger is down, the gaps between frames)
- pressure, touch major/minor, width major/minor: range, mean, standard deviation
- jitter while the finger rests (position and values in the quietest 300 ms)
- how pressure follows the contact area (correlation pressure ~ touch major); if pressure is
  only derived from the area the correlation is close to 1
- the lift: the last values before the tracking id goes to -1 (a gradual fall or a jump)

Only the standard library is used (struct, fcntl), so it runs on any Linux with python3.

    ease-mpe-touch-probe --list                       # the touch devices and their axes
    ease-mpe-touch-probe [--device /dev/input/event3] [--seconds 20] [--csv out.csv] [--label press]

Without --device it takes the first device with ABS_MT_SLOT that is not a pen. Reading needs
access to /dev/input/eventN (root, the input group, or a uaccess rule).

Suggested sessions (one run each, with --label):
  still     rest one finger without moving, light, for the whole run
  press     one finger on one spot: light -> hard -> light, slowly, a few times
  flat      one finger: fingertip -> flat finger -> fingertip, without pressing harder
  glide     one finger: slide slowly, then fast, across the screen
  tap       fast taps with one finger (strike and lift)
  chord     3-5 fingers down together, then lift one by one
"""

import argparse
import array
import fcntl
import glob
import math
import os
import select
import struct
import sys
import time

# linux/input-event-codes.h
EV_SYN, EV_KEY, EV_ABS = 0x00, 0x01, 0x03
SYN_REPORT, SYN_DROPPED = 0, 3
ABS_X, ABS_Y, ABS_PRESSURE = 0x00, 0x01, 0x18
ABS_MT_SLOT = 0x2F
ABS_MT_TOUCH_MAJOR, ABS_MT_TOUCH_MINOR = 0x30, 0x31
ABS_MT_WIDTH_MAJOR, ABS_MT_WIDTH_MINOR = 0x32, 0x33
ABS_MT_ORIENTATION = 0x34
ABS_MT_POSITION_X, ABS_MT_POSITION_Y = 0x35, 0x36
ABS_MT_TOOL_TYPE = 0x37
ABS_MT_TRACKING_ID = 0x39
ABS_MT_PRESSURE = 0x3A
ABS_MT_DISTANCE = 0x3B
BTN_TOOL_PEN = 0x140

ABS_NAMES = {
    ABS_X: "ABS_X", ABS_Y: "ABS_Y", ABS_PRESSURE: "ABS_PRESSURE", ABS_MT_SLOT: "MT_SLOT",
    ABS_MT_TOUCH_MAJOR: "MT_TOUCH_MAJOR", ABS_MT_TOUCH_MINOR: "MT_TOUCH_MINOR",
    ABS_MT_WIDTH_MAJOR: "MT_WIDTH_MAJOR", ABS_MT_WIDTH_MINOR: "MT_WIDTH_MINOR",
    ABS_MT_ORIENTATION: "MT_ORIENTATION", ABS_MT_POSITION_X: "MT_POSITION_X",
    ABS_MT_POSITION_Y: "MT_POSITION_Y", ABS_MT_TOOL_TYPE: "MT_TOOL_TYPE",
    ABS_MT_TRACKING_ID: "MT_TRACKING_ID", ABS_MT_PRESSURE: "MT_PRESSURE", ABS_MT_DISTANCE: "MT_DISTANCE",
}
# The per-touch values recorded (CSV columns after time, slot, tracking id)
FIELDS = [("x", ABS_MT_POSITION_X), ("y", ABS_MT_POSITION_Y), ("pressure", ABS_MT_PRESSURE),
          ("touch_major", ABS_MT_TOUCH_MAJOR), ("touch_minor", ABS_MT_TOUCH_MINOR),
          ("width_major", ABS_MT_WIDTH_MAJOR), ("width_minor", ABS_MT_WIDTH_MINOR),
          ("orientation", ABS_MT_ORIENTATION)]
CODE_FIELD = {code: name for name, code in FIELDS}

# struct input_event: timeval (2 longs) + u16 type + u16 code + s32 value
EVENT = struct.Struct("llHHi")


def _ioc(direction, kind, nr, size):
    return (direction << 30) | (size << 16) | (ord(kind) << 8) | nr


def eviocgname(length=256):
    return _ioc(2, "E", 0x06, length)


def eviocgabs(code):
    return _ioc(2, "E", 0x40 + code, 24)


def eviocgbit(ev, length):
    return _ioc(2, "E", 0x20 + ev, length)


def eviocgmtslots(length):
    return _ioc(2, "E", 0x0A, length)


def mt_slots(fd, code, count):
    """The current value of an MT axis in every slot (EVIOCGMTSLOTS)."""
    buf = array.array("i", [code] + [0] * count)
    fcntl.ioctl(fd, eviocgmtslots(buf.itemsize * len(buf)), buf)
    return list(buf[1:])


def device_name(fd):
    buf = array.array("B", bytes(256))
    fcntl.ioctl(fd, eviocgname(), buf)
    return buf.tobytes().split(b"\0", 1)[0].decode(errors="replace")


def bits(fd, ev, count):
    length = (count + 7) // 8
    buf = array.array("B", bytes(length))
    try:
        fcntl.ioctl(fd, eviocgbit(ev, length), buf)
    except OSError:
        return set()
    return {i for i in range(count) if buf[i // 8] & (1 << (i % 8))}


def absinfo(fd, code):
    """(value, minimum, maximum, fuzz, flat, resolution)"""
    buf = array.array("i", [0] * 6)
    fcntl.ioctl(fd, eviocgabs(code), buf)
    return tuple(buf)


def describe(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        name = device_name(fd)
        axes = bits(fd, EV_ABS, 0x40)
        keys = bits(fd, EV_KEY, 0x300)
        info = {code: absinfo(fd, code) for code in sorted(axes)}
    finally:
        os.close(fd)
    return name, axes, keys, info


def find_touch_device():
    for path in sorted(glob.glob("/dev/input/event*"), key=lambda p: int(p.rsplit("event", 1)[1])):
        try:
            name, axes, keys, _ = describe(path)
        except OSError:
            continue
        if ABS_MT_SLOT in axes and BTN_TOOL_PEN not in keys and "pen" not in name.lower() \
                and "stylus" not in name.lower():
            return path
    return None


def list_devices():
    for path in sorted(glob.glob("/dev/input/event*"), key=lambda p: int(p.rsplit("event", 1)[1])):
        try:
            name, axes, keys, info = describe(path)
        except OSError as error:
            print(f"{path}: {error}")
            continue
        if ABS_MT_SLOT not in axes and ABS_PRESSURE not in axes:
            continue
        kind = "pen" if BTN_TOOL_PEN in keys else "touch"
        print(f"{path}: {name!r} ({kind})")
        print_axes(info)


def print_axes(info):
    for code, (value, lo, hi, fuzz, flat, res) in info.items():
        unit = f", {res}/mm" if res else ""
        print(f"    {ABS_NAMES.get(code, hex(code)):16} {lo}..{hi} (fuzz {fuzz}, flat {flat}{unit})")


class Touch:
    """The frames of one contact (one tracking id)."""

    def __init__(self, slot, tracking_id, start):
        self.slot, self.tracking_id, self.start = slot, tracking_id, start
        self.frames = []  # (time, {field: value})

    def add(self, t, values):
        self.frames.append((t, dict(values)))


def stats(values):
    if not values:
        return None
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
    return min(values), max(values), mean, sd


def correlation(a, b):
    if len(a) < 3:
        return None
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    sa = math.sqrt(sum((x - ma) ** 2 for x in a))
    sb = math.sqrt(sum((y - mb) ** 2 for y in b))
    if sa == 0 or sb == 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sa * sb)


def quietest_window(frames, window=0.3):
    """The frames of the window (seconds) with the least position movement."""
    best, best_spread = None, None
    j = 0
    for i in range(len(frames)):
        while j < len(frames) and frames[j][0] - frames[i][0] <= window:
            j += 1
        part = frames[i:j]
        if len(part) < 5 or frames[j - 1][0] - frames[i][0] < window * 0.8:
            continue
        xs = [f[1].get("x", 0) for f in part]
        ys = [f[1].get("y", 0) for f in part]
        spread = (max(xs) - min(xs)) + (max(ys) - min(ys))
        if best_spread is None or spread < best_spread:
            best, best_spread = part, spread
    return best


def summarize(touches, info, label):
    res_x = info.get(ABS_MT_POSITION_X, (0,) * 6)[5] or 1
    res_y = info.get(ABS_MT_POSITION_Y, (0,) * 6)[5] or 1
    print(f"\n== Summary ({label or 'no label'}): {len(touches)} touches")
    for touch in touches:
        frames = touch.frames
        if len(frames) < 2:
            print(f"\n touch {touch.tracking_id} (slot {touch.slot}): {len(frames)} frame(s)")
            continue
        duration = frames[-1][0] - frames[0][0]
        gaps = [b[0] - a[0] for a, b in zip(frames, frames[1:])]
        gap = stats([g * 1000 for g in gaps])
        rate = (len(frames) - 1) / duration if duration > 0 else 0
        print(f"\n touch {touch.tracking_id} (slot {touch.slot}): {len(frames)} frames in {duration:.2f} s,"
              f" {rate:.0f} frames/s, gap ms min {gap[0]:.1f} mean {gap[2]:.1f} max {gap[1]:.1f}")
        for name, _ in FIELDS:
            values = [f[1][name] for f in frames if name in f[1]]
            s = stats(values)
            if s is None:
                continue
            distinct = len(set(values))
            print(f"   {name:12} min {s[0]:7} max {s[1]:7} mean {s[2]:9.1f} sd {s[3]:7.1f} ({distinct} distinct)")
        xs = [f[1].get("x", 0) for f in frames]
        ys = [f[1].get("y", 0) for f in frames]
        print(f"   travel      x {(max(xs) - min(xs)) / res_x:.1f} mm, y {(max(ys) - min(ys)) / res_y:.1f} mm")
        pressure = [f[1]["pressure"] for f in frames if "pressure" in f[1] and "touch_major" in f[1]]
        major = [f[1]["touch_major"] for f in frames if "pressure" in f[1] and "touch_major" in f[1]]
        r = correlation(pressure, major)
        if r is not None:
            print(f"   pressure ~ touch_major correlation {r:.3f}"
                  f" ({'pressure looks derived from the area' if r > 0.95 else 'pressure varies on its own'})")
        quiet = quietest_window(frames)
        if quiet:
            parts = []
            for name in ("x", "y", "pressure", "touch_major", "touch_minor"):
                values = [f[1][name] for f in quiet if name in f[1]]
                if values:
                    parts.append(f"{name} {max(values) - min(values)}")
            print(f"   jitter (quietest 300 ms, peak-to-peak): {', '.join(parts)}")
        tail = frames[-5:]
        lift = ", ".join(f"p{f[1].get('pressure', '-')}/maj{f[1].get('touch_major', '-')}" for f in tail)
        print(f"   lift (last 5 frames): {lift}")


def run(path, seconds, csv_path, label):
    name, axes, _, info = describe(path)
    print(f"{path}: {name!r}")
    print_axes(info)
    if ABS_MT_SLOT not in axes:
        print("not a multitouch (protocol B) device", file=sys.stderr)
        return 2
    csv = open(csv_path, "w") if csv_path else None
    if csv:
        csv.write("time,slot,tracking_id," + ",".join(n for n, _ in FIELDS) + "\n")
    slots = {}  # slot -> current values
    touch_of = {}  # slot -> Touch
    touches = []
    last = {}  # slot -> the values of its last touch
    dirty = set()
    dropped = 0
    fd = os.open(path, os.O_RDONLY)
    # The touches already down at the start (a finger placed before the probe started)
    count = info[ABS_MT_SLOT][2] + 1
    slot = info[ABS_MT_SLOT][0]
    ids = mt_slots(fd, ABS_MT_TRACKING_ID, count)
    current = {name: mt_slots(fd, code, count) for name, code in FIELDS if code in axes}
    start = time.time()
    for s, tracking_id in enumerate(ids):
        if tracking_id >= 0:
            touch = Touch(s, tracking_id, start)
            touch_of[s] = touch
            touches.append(touch)
            slots[s] = {name: values[s] for name, values in current.items()}
            touch.add(start, slots[s])
    # The current slot values also are the start values of the next touch in each slot
    for s in range(count):
        last[s] = {name: values[s] for name, values in current.items()}
    if touch_of:
        print(f"{len(touch_of)} touch(es) already down at the start")
    print(f"\nrecording {seconds} s{f' ({label})' if label else ''} - touch now ...", flush=True)
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            ready, _, _ = select.select([fd], [], [], 0.1)
            if not ready:
                continue
            data = os.read(fd, EVENT.size * 64)
            for i in range(0, len(data), EVENT.size):
                sec, usec, ev, code, value = EVENT.unpack_from(data, i)
                t = sec + usec / 1e6
                if ev == EV_ABS:
                    if code == ABS_MT_SLOT:
                        slot = value
                    elif code == ABS_MT_TRACKING_ID:
                        if value == -1:
                            last[slot] = dict(slots.get(slot, {}))
                            if slot in touch_of:
                                touch_of.pop(slot)
                            slots.pop(slot, None)
                            dirty.discard(slot)
                        else:
                            touch = Touch(slot, value, t)
                            touch_of[slot] = touch
                            touches.append(touch)
                            # The kernel sends only changed values per slot: a new touch starts
                            # with the slot's last values
                            slots[slot] = dict(last.get(slot, {}))
                            dirty.add(slot)
                    elif code in CODE_FIELD:
                        if slot not in touch_of:
                            # A touch whose start was missed (no tracking id seen)
                            touch = Touch(slot, -1, t)
                            touch_of[slot] = touch
                            touches.append(touch)
                        slots.setdefault(slot, {})[CODE_FIELD[code]] = value
                        dirty.add(slot)
                elif ev == EV_SYN and code == SYN_DROPPED:
                    dropped += 1
                elif ev == EV_SYN and code == SYN_REPORT:
                    for s in sorted(dirty):
                        touch = touch_of.get(s)
                        if touch is None:
                            continue
                        touch.add(t, slots[s])
                        if csv:
                            values = slots[s]
                            csv.write(f"{t:.6f},{s},{touch.tracking_id},"
                                      + ",".join(str(values.get(n, "")) for n, _ in FIELDS) + "\n")
                    # Unchanged touches of the frame count too (for the rate): add them once per frame
                    for s, touch in touch_of.items():
                        if s not in dirty:
                            touch.add(t, slots.get(s, {}))
                    dirty.clear()
    except KeyboardInterrupt:
        pass
    finally:
        os.close(fd)
        if csv:
            csv.close()
    if dropped:
        print(f"SYN_DROPPED {dropped} time(s): the reader fell behind")
    summarize(touches, info, label)
    return 0


def main():
    parser = argparse.ArgumentParser(prog="ease-mpe-touch-probe", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true", help="list the touch and pen devices with their axes")
    parser.add_argument("--device", help="/dev/input/eventN (default: the first multitouch device that is not a pen)")
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--csv", help="write every frame of every touch to this CSV file")
    parser.add_argument("--label", default="", help="a name for the session in the summary (still, press, ...)")
    args = parser.parse_args()
    if args.list:
        list_devices()
        return 0
    path = args.device or find_touch_device()
    if not path:
        print("no multitouch device found (or no permission for /dev/input/event*)", file=sys.stderr)
        return 2
    return run(path, args.seconds, args.csv, args.label)


if __name__ == "__main__":
    sys.exit(main())
