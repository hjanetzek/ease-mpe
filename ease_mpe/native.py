# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The native realtime path (doc/NATIVE.md): ``libeasempe`` through ctypes.

The library reads the touchscreen through evdev on its own high-priority thread and runs the
playing model in C on a flat cell table computed here from the Python ``Instrument`` (its grid and
settings), so no musical logic is duplicated. MIDI goes to a JACK MIDI port (frame-stamped) and/or
a byte sink. ``Instrument.attach_native(engine)`` makes the instrument use it; without the library
everything stays in Python (``available()`` is False).

The library is looked for, in this order:

1. ``EASE_MPE_LIBRARY`` (a path);
2. next to the package (``ease_mpe/libeasempe.so*``);
3. the development build of the source tree (``native/build/libeasempe.so``);
4. the system's (``ctypes.util.find_library("easempe")``, then ``libeasempe.so.2``).
"""

import ctypes
import ctypes.util
import glob
import os
import threading

from .settings import MODE_CHANNEL, PAD_VELOCITY_DISTANCE, SURFACE_KEYGRID, VELOCITY_PRESSURE, VELOCITY_SIZE, Y_ABSOLUTE

ABI_VERSION = 2
NONE = -1
MAX_TOUCHES = 32
DOWN, MOVE, UP, CANCEL = 0, 1, 2, 3
KINDS = {"down": DOWN, "move": MOVE, "up": UP, "cancel": CANCEL}
# The glide window: virtual columns [-columns - MARGIN, 2 * columns + MARGIN)
MARGIN = 2


class NativeError(RuntimeError):
    pass


# ---- The C structs (easempe.h) -----------------------------------------------------------

class Settings(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("mode", ctypes.c_int32), ("master", ctypes.c_int32),
                ("members", ctypes.c_int32 * 16),
                ("member_count", ctypes.c_int32), ("mcm_size", ctypes.c_int32), ("channel", ctypes.c_int32),
                ("send_config", ctypes.c_int32), ("bend_range", ctypes.c_int32),
                ("master_bend_range", ctypes.c_int32), ("channel_bend_range", ctypes.c_int32),
                ("velocity", ctypes.c_int32), ("snap", ctypes.c_int32), ("in_tune", ctypes.c_double),
                ("y_mode", ctypes.c_int32), ("velocity_source", ctypes.c_int32), ("y_drag_range", ctypes.c_double),
                ("velocity_in_min", ctypes.c_double), ("velocity_in_max", ctypes.c_double),
                ("reserved", ctypes.c_int32 * 8)]


class Cell(ctypes.Structure):
    _fields_ = [("note", ctypes.c_double), ("playable", ctypes.c_int32), ("reserved", ctypes.c_int32)]


class Pad(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in ("cx", "cy", "rx", "ry", "angle", "corner")] + \
        [("shape", ctypes.c_int32), ("note", ctypes.c_int32), ("hit", ctypes.c_int32), ("detune", ctypes.c_int32)]


class PadSettings(ctypes.Structure):
    _fields_ = [("aspect", ctypes.c_double), ("curve", ctypes.c_double), ("bend_range", ctypes.c_double)] + \
        [(name, ctypes.c_int32) for name in ("velocity_mode", "velocity_centre", "velocity_edge", "timbre_centre",
                                             "timbre_edge", "angle_cc", "bend_mode", "reserved0")] + \
        [(name, ctypes.c_double) for name in ("hit_scale", "hit_max", "timbre_margin", "slide_bend_range")]


MAX_VERTICES = 8


class PadExtra(ctypes.Structure):
    _fields_ = [("action", ctypes.c_int32), ("channel", ctypes.c_int32), ("cc", ctypes.c_int32 * 3),
                ("preset", ctypes.c_int32), ("vertex_count", ctypes.c_int32), ("reserved0", ctypes.c_int32),
                ("axis", ctypes.c_double * 2), ("along_min", ctypes.c_double), ("along_max", ctypes.c_double),
                ("across", ctypes.c_double), ("vertices", ctypes.c_double * (2 * MAX_VERTICES)),
                ("reserved", ctypes.c_int32 * 8)]


class Mapping(ctypes.Structure):
    _fields_ = [("source", ctypes.c_int32), ("out_min", ctypes.c_int32), ("out_max", ctypes.c_int32),
                ("reserved0", ctypes.c_int32)] + \
        [(name, ctypes.c_double) for name in ("in_min", "in_max", "curve", "smooth_ms")] + \
        [("reserved", ctypes.c_double * 2)]


class Expression(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("z_target", ctypes.c_int32), ("z_cc", ctypes.c_int32),
                ("z_continuous", ctypes.c_int32), ("velocity", Mapping), ("z", Mapping),
                ("reserved", ctypes.c_int32 * 8)]


GLIDE_MAX_STEPS = 128


class Glide(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("step_count", ctypes.c_int32), ("relative", ctypes.c_int32),
                ("reserved0", ctypes.c_int32)] + \
        [(name, ctypes.c_double) for name in ("reference", "period", "magnet", "slew_ms")] + \
        [("steps", ctypes.c_double * GLIDE_MAX_STEPS), ("reserved", ctypes.c_int32 * 8)]


class Table(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("columns", ctypes.c_int32), ("rows", ctypes.c_int32),
                ("key_min", ctypes.c_int32), ("key_count", ctypes.c_int32), ("period_keys", ctypes.c_int32),
                ("period", ctypes.c_double), ("cells", ctypes.POINTER(Cell)),
                ("row_notes", ctypes.POINTER(ctypes.c_double)), ("settings", Settings),
                ("surface", ctypes.c_int32), ("pad_count", ctypes.c_int32), ("pads", ctypes.POINTER(Pad)),
                ("pad", PadSettings), ("expression", ctypes.POINTER(Expression)),
                ("pad_extras", ctypes.POINTER(PadExtra)), ("glide", ctypes.POINTER(Glide)),
                ("reserved", ctypes.c_int32 * (6 - 2 * ctypes.sizeof(ctypes.c_void_p) // 4))]


class Transform(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("rotation", ctypes.c_int32), ("flip_x", ctypes.c_int32),
                ("flip_y", ctypes.c_int32),
                ("use_matrix", ctypes.c_int32), ("matrix", ctypes.c_double * 6),
                ("screen_width", ctypes.c_double), ("screen_height", ctypes.c_double),
                ("grid_x", ctypes.c_double), ("grid_y", ctypes.c_double),
                ("grid_width", ctypes.c_double), ("grid_height", ctypes.c_double), ("reserved", ctypes.c_int32 * 8)]


class DeviceInfo(ctypes.Structure):
    _fields_ = [("x_min", ctypes.c_int32), ("x_max", ctypes.c_int32), ("y_min", ctypes.c_int32),
                ("y_max", ctypes.c_int32), ("x_resolution", ctypes.c_int32), ("y_resolution", ctypes.c_int32),
                ("slots", ctypes.c_int32), ("pressure_min", ctypes.c_int32), ("pressure_max", ctypes.c_int32),
                ("major_max", ctypes.c_int32), ("minor_max", ctypes.c_int32), ("has_pressure", ctypes.c_int32),
                ("has_major", ctypes.c_int32), ("has_minor", ctypes.c_int32), ("has_width_major", ctypes.c_int32),
                ("has_width_minor", ctypes.c_int32), ("has_orientation", ctypes.c_int32),
                ("orientation_min", ctypes.c_int32), ("orientation_max", ctypes.c_int32),
                ("reserved", ctypes.c_int32 * 3), ("path", ctypes.c_char * 256), ("name", ctypes.c_char * 128)]


class DeviceEntry(ctypes.Structure):
    _fields_ = [("info", DeviceInfo), ("direct", ctypes.c_int32), ("pen", ctypes.c_int32),
                ("protocol_b", ctypes.c_int32), ("usable", ctypes.c_int32), ("reserved", ctypes.c_int32 * 8)]


class InputEvent(ctypes.Structure):
    _fields_ = [("sec", ctypes.c_int64), ("usec", ctypes.c_int64), ("type", ctypes.c_uint16),
                ("code", ctypes.c_uint16), ("value", ctypes.c_int32)]


SinkFn = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_uint8), ctypes.c_uint32)


class Config(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("jack", ctypes.c_int32), ("jack_suffix", ctypes.c_char_p),
                ("device", ctypes.c_char_p), ("sink", SinkFn), ("sink_user", ctypes.c_void_p),
                ("rt_priority", ctypes.c_int32), ("jack_retry_ms", ctypes.c_int32)]


class TouchState(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int32) for name in (
        "id", "col", "row", "pad", "channel", "note", "velocity", "bend", "timbre", "pressure", "stolen",
        "from_device", "raw_pressure", "raw_major", "raw_minor", "z", "extra")] + [("reserved", ctypes.c_int32 * 1)] + \
        [(name, ctypes.c_double) for name in ("pitch", "x", "y", "x0", "y0", "distance", "distance0", "angle")] + \
        [("down_time_us", ctypes.c_uint64)]


class State(ctypes.Structure):
    _fields_ = [("seq", ctypes.c_uint64), ("enabled", ctypes.c_int32), ("playable", ctypes.c_int32),
                ("device_open", ctypes.c_int32), ("device_input", ctypes.c_int32), ("touch_count", ctypes.c_int32),
                ("touches", TouchState * MAX_TOUCHES)]


class Stats(ctypes.Structure):
    _fields_ = [("running", ctypes.c_int32), ("realtime", ctypes.c_int32), ("jack_active", ctypes.c_int32),
                ("device_open", ctypes.c_int32), ("events_read", ctypes.c_uint64), ("syn_dropped", ctypes.c_uint64),
                ("midi_sent", ctypes.c_uint64), ("jack_dropped", ctypes.c_uint64), ("jack_late", ctypes.c_uint64),
                ("jack_clock", ctypes.c_uint64), ("sched_policy", ctypes.c_int32), ("sched_priority", ctypes.c_int32),
                ("rt_error", ctypes.c_int32), ("jack_server_realtime", ctypes.c_int32),
                ("jack_sched_policy", ctypes.c_int32), ("jack_sched_priority", ctypes.c_int32),
                ("jack_error", ctypes.c_int32), ("jack_status", ctypes.c_uint32),
                ("jack_clock_offset_us", ctypes.c_int64), ("jack_clock_window_ns", ctypes.c_uint32),
                ("reserved", ctypes.c_int32 * 1), ("jack_client", ctypes.c_char * 64)]


class TouchInput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("kind", ctypes.c_int32), ("id", ctypes.c_int32),
                ("pressure", ctypes.c_int32), ("major", ctypes.c_int32), ("minor", ctypes.c_int32),
                ("x", ctypes.c_double), ("y", ctypes.c_double), ("time_us", ctypes.c_uint64),
                ("reserved", ctypes.c_int32 * 4)]


SAMPLE_PRESSURE, SAMPLE_MAJOR, SAMPLE_MINOR, SAMPLE_WIDTH_MAJOR, SAMPLE_WIDTH_MINOR, SAMPLE_ORIENTATION = \
    1, 2, 4, 8, 16, 32
SAMPLE_DEVICE, SAMPLE_PLAYING, SAMPLE_POSITION, SAMPLE_GRID = 64, 128, 256, 512
SAMPLE_RING = 2048


class Sample(ctypes.Structure):
    _fields_ = [("time_us", ctypes.c_uint64), ("kind", ctypes.c_int32), ("id", ctypes.c_int32),
                ("slot", ctypes.c_int32), ("flags", ctypes.c_uint32)] + \
        [(name, ctypes.c_int32) for name in ("raw_x", "raw_y", "pressure", "touch_major", "touch_minor",
                                             "width_major", "width_minor", "orientation")] + \
        [("x", ctypes.c_double), ("y", ctypes.c_double)] + \
        [(name, ctypes.c_int32) for name in ("pad", "col", "row", "channel", "note", "velocity", "bend", "timbre",
                                             "channel_pressure", "z", "extra", "reserved0")] + \
        [(name, ctypes.c_double) for name in ("distance", "expression", "z_level")] + \
        [("reserved", ctypes.c_int32 * 4)]


KIND_NAMES = {DOWN: "down", MOVE: "move", UP: "up", CANCEL: "cancel"}


def sample_dict(smp: Sample) -> dict:
    """A sample as Instrument.read_samples gives it (None where unknown)."""
    f = smp.flags
    playing = bool(f & SAMPLE_PLAYING)
    position = bool(f & SAMPLE_POSITION)
    device = bool(f & SAMPLE_DEVICE)

    def opt(flag, value):
        return value if f & flag else None

    def play(value):
        return value if playing else None
    return {"time": smp.time_us, "kind": KIND_NAMES.get(smp.kind, "move"), "id": smp.id, "slot": smp.slot,
            "device": device, "grid": bool(f & SAMPLE_GRID), "pressure": opt(SAMPLE_PRESSURE, smp.pressure),
            "touch_major": opt(SAMPLE_MAJOR, smp.touch_major), "touch_minor": opt(SAMPLE_MINOR, smp.touch_minor),
            "width_major": opt(SAMPLE_WIDTH_MAJOR, smp.width_major),
            "width_minor": opt(SAMPLE_WIDTH_MINOR, smp.width_minor),
            "orientation": opt(SAMPLE_ORIENTATION, smp.orientation),
            "raw_x": smp.raw_x if device else None, "raw_y": smp.raw_y if device else None,
            "x": smp.x if position else None, "y": smp.y if position else None, "playing": playing,
            "pad": smp.pad if playing else -1, "col": smp.col if playing else -1, "row": smp.row if playing else -1,
            "channel": play(None if smp.channel < 0 else smp.channel), "note": play(smp.note),
            "velocity": play(smp.velocity), "bend": play(smp.bend), "timbre": play(smp.timbre),
            "channel_pressure": play(smp.channel_pressure), "z": play(None if smp.z < 0 else smp.z),
            "extra": play(None if smp.extra < 0 else smp.extra),
            "distance": smp.distance if playing and smp.pad >= 0 else None,
            "expression": smp.expression if playing and smp.pad >= 0 else None,
            "z_level": play(None if smp.z_level < 0 else smp.z_level)}


class RemoteGrid(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("cols", ctypes.c_int32), ("rows", ctypes.c_int32),
                ("slide", ctypes.c_int32), ("z", Mapping), ("reserved", ctypes.c_int32 * 8)]


class MidiMessage(ctypes.Structure):
    _fields_ = [("time_us", ctypes.c_uint64), ("len", ctypes.c_uint32), ("data", ctypes.c_uint8 * 4)]


STRUCTS = {"settings": Settings, "cell": Cell, "pad": Pad, "pad_settings": PadSettings, "table": Table, "transform": Transform,
           "device_info": DeviceInfo, "device_entry": DeviceEntry, "input_event": InputEvent, "config": Config,
           "touch_state": TouchState, "state": State, "stats": Stats, "midi_message": MidiMessage,
           "mapping": Mapping, "expression": Expression, "touch_input": TouchInput, "sample": Sample,
           "pad_extra": PadExtra, "glide": Glide,
           "remote_grid": RemoteGrid}


# ---- Loading -------------------------------------------------------------------------------

_lib = None
_lib_error: str | None = None
_lib_lock = threading.Lock()


def candidates() -> list[str]:
    """The paths tried, in order (doc/NATIVE.md "Loading")."""
    result = []
    env = os.environ.get("EASE_MPE_LIBRARY")
    if env:
        result.append(env)
    here = os.path.dirname(os.path.abspath(__file__))
    result += sorted(glob.glob(os.path.join(here, "libeasempe.so*")))
    result.append(os.path.join(os.path.dirname(here), "native", "build", "libeasempe.so"))
    found = ctypes.util.find_library("easempe")
    if found:
        result.append(found)
    result.append("libeasempe.so.2")
    return result


def _bind(lib) -> None:
    c = ctypes
    eng = c.c_void_p
    sigs = {
        "easempe_abi_version": (c.c_uint32, []),
        "easempe_version": (c.c_char_p, []),
        "easempe_sizeof": (c.c_size_t, [c.c_char_p]),
        "easempe_config_init": (None, [c.POINTER(Config)]),
        "easempe_transform_init": (None, [c.POINTER(Transform)]),
        "easempe_create": (eng, [c.POINTER(Config)]),
        "easempe_destroy": (None, [eng]),
        "easempe_start": (c.c_int, [eng]),
        "easempe_stop": (None, [eng]),
        "easempe_set_table": (c.c_int, [eng, c.POINTER(Table)]),
        "easempe_set_transform": (c.c_int, [eng, c.POINTER(Transform)]),
        "easempe_enable": (c.c_int, [eng, c.c_int]),
        "easempe_set_device_input": (c.c_int, [eng, c.c_int]),
        "easempe_send_config": (c.c_int, [eng]),
        "easempe_release_all": (c.c_int, [eng]),
        "easempe_reset": (c.c_int, [eng]),
        "easempe_touch": (c.c_int, [eng, c.c_int, c.c_int32, c.c_double, c.c_double, c.c_int32, c.c_int32]),
        "easempe_touch_ex": (c.c_int, [eng, c.POINTER(TouchInput)]),
        "easempe_set_sampling": (c.c_int, [eng, c.c_int]),
        "easempe_read_samples": (c.c_size_t, [eng, c.POINTER(Sample), c.c_size_t]),
        "easempe_samples_dropped": (c.c_uint64, [eng]),
        "easempe_set_device_info": (c.c_int, [eng, c.POINTER(DeviceInfo)]),
        "easempe_feed_events": (c.c_int, [eng, c.POINTER(InputEvent), c.c_size_t]),
        "easempe_sync": (c.c_int, [eng]),
        "easempe_state_seq": (c.c_uint64, [eng]),
        "easempe_get_state": (c.c_int, [eng, c.POINTER(State)]),
        "easempe_read_monitor": (c.c_size_t, [eng, c.POINTER(MidiMessage), c.c_size_t]),
        "easempe_get_stats": (c.c_int, [eng, c.POINTER(Stats)]),
        "easempe_get_device_info": (c.c_int, [eng, c.POINTER(DeviceInfo)]),
        "easempe_connect": (c.c_int, [eng, c.c_char_p]),
        "easempe_jack_error_text": (c.c_size_t, [c.c_int32, c.c_uint32, c.c_char_p, c.c_size_t]),
        "easempe_map_point": (c.c_int, [c.POINTER(Transform), c.POINTER(DeviceInfo), c.c_double, c.c_double,
                                        c.POINTER(c.c_double), c.POINTER(c.c_double)]),
        "easempe_find_device": (c.c_int, [c.c_char_p, c.c_size_t]),
        "easempe_list_devices": (c.c_int, [c.POINTER(DeviceEntry), c.c_size_t]),
        "easempe_remote_grid_init": (None, [c.POINTER(RemoteGrid)]),
        "easempe_set_remote_grid": (c.c_int, [eng, c.c_void_p, c.c_size_t, c.POINTER(RemoteGrid)]),
        "easempe_remote_grid_release": (c.c_int, [eng]),
        "easempe_remote_grid_post": (c.c_int, [eng, c.c_void_p]),
    }
    for name, (restype, argtypes) in sigs.items():
        fn = getattr(lib, name)
        fn.restype = restype
        fn.argtypes = argtypes


def load():
    """The library (ctypes.CDLL), or None if there is none usable (``load_error()`` says why)."""
    global _lib, _lib_error
    with _lib_lock:
        if _lib is not None or _lib_error is not None:
            return _lib
        errors = []
        for path in candidates():
            if os.sep in path and not os.path.exists(path):
                continue
            try:
                lib = ctypes.CDLL(path)
                _bind(lib)
            except (OSError, AttributeError) as ex:
                errors.append(f"{path}: {ex}")
                continue
            abi = lib.easempe_abi_version()
            if abi != ABI_VERSION:
                errors.append(f"{path}: ABI {abi}, this module needs {ABI_VERSION}")
                continue
            wrong = [name for name, struct in STRUCTS.items()
                     if lib.easempe_sizeof(name.encode()) != ctypes.sizeof(struct)]
            if wrong:
                errors.append(f"{path}: struct layouts differ ({', '.join(wrong)})")
                continue
            _lib = lib
            _lib.path = path
            return _lib
        _lib_error = "; ".join(errors) or "libeasempe not found"
        return None


def available() -> bool:
    return load() is not None


def load_error() -> str | None:
    load()
    return _lib_error


def library_path() -> str | None:
    lib = load()
    return lib.path if lib is not None else None


def jack_error_text(error: int, status: int = 0) -> str:
    """The library's text of a JACK open error (easempe_stats.jack_error) with the jack_status_t
    bits decoded; "" for 0."""
    lib = load()
    if lib is None:
        raise NativeError(f"libeasempe not available: {load_error()}")
    buf = ctypes.create_string_buffer(256)
    lib.easempe_jack_error_text(error, status, buf, len(buf))
    return buf.value.decode()


def _check(result: int, what: str) -> int:
    if result < 0:
        raise NativeError(f"{what}: {os.strerror(-result)}")
    return result


# ---- The table from the Python model -----------------------------------------------------

def build_table(grid, settings, pads=None, glide=None) -> tuple[Table, tuple]:
    """The C table of a ``mapper.Keygrid``, its ``Settings``, the pads (``pads.PadSurface``,
    None on the keygrid) and the glide steps (``glide.Grid``, None: off): (the struct, the arrays
    it points to, to be kept alive while it is used)."""
    from . import scaler as sc
    columns, rows = grid.columns, grid.rows
    cells = (Cell * (columns * rows))()
    for i, cell in enumerate(grid.cells):
        cells[i].note = cell.note
        cells[i].playable = 1 if cell.playable else 0
    key_min = -columns - MARGIN
    key_count = 3 * columns + 2 * MARGIN + 1
    notes = (ctypes.c_double * (rows * key_count))()
    for row in range(rows):
        for i in range(key_count):
            notes[row * key_count + i] = grid.note_at(row, key_min + i)
    scaler = grid.scaler
    t = Table()
    t.size = ctypes.sizeof(Table)
    t.columns, t.rows = columns, rows
    t.key_min, t.key_count = key_min, key_count
    if scaler.key_unit == sc.STEPS:
        t.period_keys, t.period = scaler.scale.degrees, scaler.scale.period
    else:
        t.period_keys, t.period = 1, 1.0
    t.cells = cells
    t.row_notes = notes
    s = t.settings
    s.size = ctypes.sizeof(Settings)
    s.velocity_source = {VELOCITY_PRESSURE: 1, VELOCITY_SIZE: 2}.get(settings.velocity_source, 0)
    s.velocity_in_min = settings.velocity_in_min
    s.velocity_in_max = settings.velocity_in_max
    s.mode = 1 if settings.mode == MODE_CHANNEL else 0
    s.master = NONE if settings.master is None else settings.master
    members = settings.members()
    for i, ch in enumerate(members[:16]):
        s.members[i] = ch
    s.member_count = len(members[:16])
    size = settings.mcm_size() if members else None
    s.mcm_size = NONE if size is None else size
    s.channel = NONE if settings.channel is None else settings.channel
    s.send_config = int(settings.send_config)
    s.bend_range = settings.bend_range
    s.master_bend_range = settings.master_bend_range
    s.channel_bend_range = settings.channel_bend_range
    s.velocity = settings.velocity
    s.snap = int(settings.snap)
    s.in_tune = settings.in_tune
    s.y_mode = 1 if settings.y_mode == Y_ABSOLUTE else 0
    s.y_drag_range = settings.y_drag_range
    expression = Expression()
    expression.size = ctypes.sizeof(Expression)
    _mapping(expression.velocity, settings.velocity_source, settings.velocity_in_min, settings.velocity_in_max,
             settings.velocity_curve, settings.velocity_out_min, settings.velocity_out_max, 0.0)
    _mapping(expression.z, settings.z_source, settings.z_in_min, settings.z_in_max, settings.z_curve,
             settings.z_out_min, settings.z_out_max, settings.z_smooth)
    expression.z_target = Z_TARGETS.index(settings.z_target)
    expression.z_cc = settings.z_cc
    expression.z_continuous = int(settings.z_continuous)
    t.expression = ctypes.pointer(expression)
    glide_struct = None
    if glide is not None:
        glide_struct = Glide()
        glide_struct.size = ctypes.sizeof(Glide)
        glide_struct.step_count = len(glide.steps)
        glide_struct.relative = 1 if glide.reference is None else 0
        glide_struct.reference = 0.0 if glide.reference is None else glide.reference
        glide_struct.period, glide_struct.magnet, glide_struct.slew_ms = glide.period, glide.magnet, glide.slew_ms
        for i, step in enumerate(glide.steps):
            glide_struct.steps[i] = step
        t.glide = ctypes.pointer(glide_struct)
    t.surface = 0
    pad_array = extras = None
    if pads is not None and settings.surface != SURFACE_KEYGRID:
        from .pads import ACTIONS, BEND_MODES, SHAPE_POLYGON
        pad_array = (Pad * len(pads.pads))()
        for i, p in enumerate(pads.pads):
            c = pad_array[i]
            c.cx, c.cy, c.rx, c.ry, c.angle, c.corner = p.cx, p.cy, p.rx, p.ry, p.angle, p.corner
            c.shape = p.shape
            c.note = NONE if p.note is None else p.note
            c.hit = 1 if p.background else 0
            c.detune = p.detune
        if any(p.shape == SHAPE_POLYGON or p.action != "note" or p.axis is not None for p in pads.pads):
            extras = (PadExtra * len(pads.pads))()
            for i, p in enumerate(pads.pads):
                x = extras[i]
                x.action = ACTIONS.index(p.action)
                x.channel = NONE if p.cc_channel is None else p.cc_channel
                for k in range(3):
                    x.cc[k] = p.ccs[k] if k < len(p.ccs) and p.ccs[k] is not None else NONE
                x.preset = p.preset
                x.vertex_count = len(p.vertices)
                for k, (vx, vy) in enumerate(p.vertices):
                    x.vertices[2 * k], x.vertices[2 * k + 1] = vx, vy
                if p.axis is not None:
                    x.axis[0], x.axis[1], x.along_min, x.along_max, x.across = p.axis
            t.pad_extras = extras
        t.surface = 1
        t.pad_count = len(pads.pads)
        t.pads = pad_array
        ps = t.pad
        ps.aspect = pads.aspect
        ps.curve = settings.pad_curve
        ps.bend_range = settings.pad_bend_range
        ps.velocity_mode = 1 if settings.pad_velocity == PAD_VELOCITY_DISTANCE else 0
        ps.velocity_centre, ps.velocity_edge = settings.pad_velocity_centre, settings.pad_velocity_edge
        ps.timbre_centre, ps.timbre_edge = settings.pad_timbre_centre, settings.pad_timbre_edge
        ps.angle_cc = NONE if settings.pad_angle_cc is None else settings.pad_angle_cc
        ps.bend_mode = BEND_MODES[settings.pad_bend]
        ps.hit_scale, ps.hit_max = pads.hit_scale, pads.hit_max
        ps.timbre_margin = pads.timbre_margin
        ps.slide_bend_range = settings.thunder_feather_bend
    return t, (cells, notes, pad_array, expression, extras, glide_struct)


SOURCE_CODES = {"pressure": 1, "size": 2, "minor": 3, "area": 4}
Z_TARGETS = ("pressure", "timbre", "cc")


def _mapping(m: Mapping, source: str, in_min, in_max, curve, out_min, out_max, smooth) -> None:
    m.source = SOURCE_CODES.get(source, 0)
    m.in_min, m.in_max, m.curve, m.smooth_ms = in_min, in_max, curve, smooth
    m.out_min, m.out_max = out_min, out_max


def make_transform(rotation: int = 0, flip_x: bool = False, flip_y: bool = False, matrix=None,
                   screen: tuple[float, float] | None = None,
                   grid_rect: tuple[float, float, float, float] | None = None) -> Transform:
    """A transform (easempe.h): rotation 0/90/180/270 clockwise, flips, a libinput calibration
    matrix (6 numbers), the screen size in pixels and the grid's rect on it (x, y, w, h)."""
    t = Transform()
    lib = load()
    if lib is not None:
        lib.easempe_transform_init(ctypes.byref(t))
    t.size = ctypes.sizeof(Transform)
    t.rotation = int(rotation)
    t.flip_x = int(bool(flip_x))
    t.flip_y = int(bool(flip_y))
    if matrix is not None:
        values = [float(v) for v in matrix]
        if len(values) != 6:
            raise ValueError("a calibration matrix has 6 numbers")
        t.use_matrix = 1
        for i, v in enumerate(values):
            t.matrix[i] = v
    if screen is not None:
        t.screen_width, t.screen_height = screen
    if grid_rect is not None:
        t.grid_x, t.grid_y, t.grid_width, t.grid_height = grid_rect
    return t


def device_info(x_max: int, y_max: int, x_min: int = 0, y_min: int = 0, slots: int = 10, resolution: int = 0,
                pressure_max: int = 0, major_max: int = 0, minor_max: int = 0, name: str = "",
                width: bool = False, orientation: tuple[int, int] | None = None) -> DeviceInfo:
    d = DeviceInfo()
    d.x_min, d.x_max, d.y_min, d.y_max = x_min, x_max, y_min, y_max
    d.x_resolution = d.y_resolution = resolution
    d.slots = slots
    d.pressure_max = pressure_max
    d.major_max, d.minor_max = major_max, minor_max
    d.has_pressure = int(pressure_max > 0)
    d.has_major, d.has_minor = int(major_max > 0), int(minor_max > 0)
    d.has_width_major = d.has_width_minor = int(width)
    if orientation is not None:
        d.has_orientation = 1
        d.orientation_min, d.orientation_max = orientation
    d.name = name.encode()[:127]
    return d


def map_point(transform: Transform, info: DeviceInfo, raw_x: float, raw_y: float) -> tuple[float, float]:
    """The grid position of a raw device position (the C transform)."""
    lib = load()
    x, y = ctypes.c_double(), ctypes.c_double()
    _check(lib.easempe_map_point(ctypes.byref(transform), ctypes.byref(info), raw_x, raw_y, ctypes.byref(x),
                                 ctypes.byref(y)), "map_point")
    return x.value, y.value


def _info_dict(d: DeviceInfo) -> dict:
    result = {name: getattr(d, name) for name, _ in DeviceInfo._fields_ if name != "reserved"}
    result["path"] = d.path.decode()
    result["name"] = d.name.decode(errors="replace")
    for key in ("has_pressure", "has_major", "has_minor", "has_width_major", "has_width_minor", "has_orientation"):
        result[key] = bool(result[key])
    return result


def list_devices() -> list[dict]:
    """The multitouch devices for a choice (path, name, ranges, slots, has_pressure, has_major,
    direct, pen, protocol_b, usable), by event number. Opens each /dev/input/event* read-only."""
    lib = load()
    entries = (DeviceEntry * 64)()
    n = _check(lib.easempe_list_devices(entries, 64), "list_devices")
    result = []
    for i in range(min(n, 64)):
        e = entries[i]
        item = _info_dict(e.info)
        item.update(direct=bool(e.direct), pen=bool(e.pen), protocol_b=bool(e.protocol_b), usable=bool(e.usable))
        result.append(item)
    return result


def find_device() -> str | None:
    """The device "auto" would open (opens each /dev/input/event* read-only for its capabilities)."""
    lib = load()
    buf = ctypes.create_string_buffer(256)
    return buf.value.decode() if lib.easempe_find_device(buf, 256) == 0 else None


# ---- The engine --------------------------------------------------------------------------

class NativeEngine:
    """A libeasempe engine (one JACK client if ``jack``).

    ``sink``: a function ``(time_us, data: bytes)`` called with every message, on the engine
    thread (or the caller of ``sync`` before ``start``), e.g. the standalone's ALSA send or a
    host's raw MIDI function. ``device``: None (touches only through ``touch``/``feed_events``),
    "auto" or an evdev path. ``jack_suffix``: the client is "ease-mpe-<suffix>" (default
    "ease-mpe"); the port is "mpe_out". Without a JACK client (no server, every name taken, the
    server shut down) the engine plays on, ``jack_info()`` says why, and the library tries again
    every ``jack_retry_ms`` (0: 5 s, negative: never)."""

    def __init__(self, jack: bool = False, jack_suffix: str | None = None, device: str | None = None,
                 sink=None, rt_priority: int = 60, jack_retry_ms: int = 0):
        lib = load()
        if lib is None:
            raise NativeError(f"libeasempe not available: {load_error()}")
        self._lib = lib
        self._sink_fn = sink
        self._sink = SinkFn(self._on_sink) if sink is not None else SinkFn()
        config = Config()
        lib.easempe_config_init(ctypes.byref(config))
        config.jack = int(jack)
        config.jack_suffix = jack_suffix.encode() if jack_suffix else None
        config.device = device.encode() if device else None
        config.sink = self._sink
        config.rt_priority = rt_priority
        config.jack_retry_ms = jack_retry_ms
        self._handle = lib.easempe_create(ctypes.byref(config))
        if not self._handle:
            raise NativeError("easempe_create failed")
        self.device = device
        self.jack = bool(jack)
        self.device_input = True
        self._state = State()
        self._table_keep = None
        self._samples_buf = None
        self._lock = threading.Lock()

    def _on_sink(self, user, time_us, data, length):
        self._sink_fn(time_us, ctypes.string_at(data, length))

    @property
    def handle(self):
        if not self._handle:
            raise NativeError("the engine is closed")
        return self._handle

    def start(self) -> None:
        _check(self._lib.easempe_start(self.handle), "start")

    def stop(self) -> None:
        self._lib.easempe_stop(self.handle)

    @property
    def closed(self) -> bool:
        return not self._handle

    def close(self) -> None:
        """Release the held notes, stop, free (idempotent)."""
        if self._handle:
            self._lib.easempe_destroy(self._handle)
            self._handle = None

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001 - interpreter shutdown
            pass

    def set_table(self, grid, settings, pads=None, glide=None) -> None:
        table, keep = build_table(grid, settings, pads, glide)
        _check(self._lib.easempe_set_table(self.handle, ctypes.byref(table)), "set_table")

    def set_transform(self, transform: Transform | None = None, **kwargs) -> None:
        t = transform if transform is not None else make_transform(**kwargs)
        _check(self._lib.easempe_set_transform(self.handle, ctypes.byref(t)), "set_transform")

    def enable(self, enabled: bool) -> None:
        self._lib.easempe_enable(self.handle, int(bool(enabled)))

    def set_device_input(self, on: bool) -> None:
        """Whether the device's touches play (default on); off: its held touches end, touches
        given to ``touch`` still play (the Qt touch fallback, screenfit.py)."""
        self.device_input = bool(on)
        self._lib.easempe_set_device_input(self.handle, int(bool(on)))

    def send_config(self) -> None:
        self._lib.easempe_send_config(self.handle)

    def release_all(self) -> None:
        self._lib.easempe_release_all(self.handle)

    def reset(self) -> None:
        self._lib.easempe_reset(self.handle)

    def touch(self, kind, touch_id: int, x: float, y: float, pressure=None, size=None, minor=None,
              time_us=None) -> None:
        """A touch in grid coordinates; pressure / size (touch major) / minor: raw device values
        (the velocity, Z); time_us: CLOCK_MONOTONIC microseconds (None: when posted)."""
        t = TouchInput()
        t.size = ctypes.sizeof(TouchInput)
        t.kind = KINDS.get(kind, kind)
        t.id = int(touch_id)
        t.x, t.y = float(x), float(y)
        t.pressure = -1 if pressure is None else int(pressure)
        t.major = -1 if size is None else int(size)
        t.minor = -1 if minor is None else int(minor)
        t.time_us = 0 if time_us is None else int(time_us)
        _check(self._lib.easempe_touch_ex(self.handle, ctypes.byref(t)), "touch")

    def set_sampling(self, on: bool) -> None:
        """Record touch samples (read_samples) for a debug view; off by default."""
        self._lib.easempe_set_sampling(self.handle, int(bool(on)))

    def read_samples(self, max_count: int = SAMPLE_RING) -> list[dict]:
        """The touch samples since the last call (sample_dict), oldest first; one reader only."""
        buf = self._samples_buf
        if buf is None or len(buf) < max_count:
            buf = self._samples_buf = (Sample * max_count)()
        n = self._lib.easempe_read_samples(self.handle, buf, max_count)
        return [sample_dict(buf[i]) for i in range(n)]

    @property
    def samples_dropped(self) -> int:
        return self._lib.easempe_samples_dropped(self.handle)

    def set_device_info(self, info: DeviceInfo) -> None:
        _check(self._lib.easempe_set_device_info(self.handle, ctypes.byref(info)), "set_device_info")

    def feed_events(self, events) -> None:
        """evdev events for the replay: (sec, usec, type, code, value) tuples or InputEvents."""
        events = list(events)
        array = (InputEvent * len(events))()
        for i, e in enumerate(events):
            array[i] = e if isinstance(e, InputEvent) else InputEvent(*e)
        self._lib.easempe_feed_events(self.handle, array, len(events))

    def sync(self) -> None:
        self._lib.easempe_sync(self.handle)

    @property
    def seq(self) -> int:
        return self._lib.easempe_state_seq(self.handle)

    def state(self) -> dict:
        """The drawing state: enabled, playable, device_open, seq and the touches (dicts)."""
        with self._lock:
            st = self._state
            self._lib.easempe_get_state(self.handle, ctypes.byref(st))
            touches = []
            for i in range(st.touch_count):
                t = st.touches[i]
                touches.append({name: getattr(t, name) for name, _ in TouchState._fields_ if name != "reserved"})
            return {"seq": st.seq, "enabled": bool(st.enabled), "playable": bool(st.playable),
                    "device_open": bool(st.device_open), "device_input": bool(st.device_input),
                    "touches": touches}

    def read_monitor(self, max_count: int = 256) -> list[tuple[int, bytes]]:
        buf = (MidiMessage * max_count)()
        n = self._lib.easempe_read_monitor(self.handle, buf, max_count)
        return [(buf[i].time_us, bytes(buf[i].data[:buf[i].len])) for i in range(n)]

    def stats(self) -> dict:
        s = Stats()
        self._lib.easempe_get_stats(self.handle, ctypes.byref(s))
        result = {name: getattr(s, name) for name, _ in Stats._fields_ if name != "reserved"}
        result["jack_client"] = s.jack_client.decode()
        result["sched"] = {1: "SCHED_FIFO", 2: "SCHED_RR", 0: "SCHED_OTHER"}.get(s.sched_policy, "none")
        result["rt_error_text"] = os.strerror(s.rt_error) if s.rt_error else ""
        result["jack_sched"] = {1: "SCHED_FIFO", 2: "SCHED_RR", 0: "SCHED_OTHER"}.get(s.jack_sched_policy, "unknown")
        result["jack_realtime"] = s.jack_sched_policy in (1, 2)
        result["jack_error_text"] = jack_error_text(s.jack_error, s.jack_status)
        return result

    def jack_info(self) -> dict | None:
        """The JACK output's state (None without ``jack``): ``active``, ``client`` (the port is
        "<client>:mpe_out"), ``error`` (a negative errno, 0 none) and ``error_text`` (the library's,
        the status bits decoded), ``text`` for a status line: "JACK ease-mpe:mpe_out" or the
        warning "JACK: no output: server not running (status: failure, server failed)"; the
        placement: ``late`` (messages at offset 0), ``off_clock`` (at the cycle's end: their
        time was off JACK's clock), ``dropped``, ``clock_offset_us`` (jack_get_time() minus
        CLOCK_MONOTONIC, measured each cycle; jack2: its CLOCK_MONOTONIC_RAW, PipeWire's JACK:
        about 0; None before the first measurement)."""
        if not self.jack:
            return None
        s = self.stats()
        active = bool(s["jack_active"])
        reason = s["jack_error_text"] or "no client"
        return {"active": active, "client": s["jack_client"] if active else "", "error": s["jack_error"],
                "error_text": s["jack_error_text"], "late": s["jack_late"], "off_clock": s["jack_clock"],
                "dropped": s["jack_dropped"],
                "clock_offset_us": s["jack_clock_offset_us"] if s["jack_clock_window_ns"] else None,
                "text": f"JACK {s['jack_client']}:mpe_out" if active else f"JACK: no output: {reason}"}

    def device_info(self) -> dict | None:
        d = DeviceInfo()
        if self._lib.easempe_get_device_info(self.handle, ctypes.byref(d)) != 0:
            return None
        return _info_dict(d)

    def set_remote_grid(self, address: int | None, length: int = 0, cols: int = 16, rows: int = 8,
                        slide: bool = True, settings=None) -> None:
        """Write a remote grid's key events into the surface memory at ``address`` (``length``
        bytes, a mapped easempe_surface; doc/NATIVE.md "The remote grid"): the touches press
        cols x rows keys over the grid rect, sliding or not; ``settings``: z's source, range,
        curve and smoothing (None: no z). The same address again changes the geometry and the
        options; None lets go of the memory (its held keys up). The engine is the ring's only
        writer from the command on; after ``set_remote_grid(None)`` and ``sync()`` it no longer
        touches the memory."""
        g = RemoteGrid()
        self._lib.easempe_remote_grid_init(ctypes.byref(g))
        g.cols, g.rows, g.slide = int(cols), int(rows), int(bool(slide))
        if settings is not None:
            _mapping(g.z, settings.z_source, settings.z_in_min, settings.z_in_max, settings.z_curve,
                     settings.z_out_min, settings.z_out_max, settings.z_smooth)
        _check(self._lib.easempe_set_remote_grid(self.handle, address or None, int(length) if address else 0,
                                                 ctypes.byref(g) if address else None), "set_remote_grid")

    def remote_grid_release(self) -> None:
        """Every key of the remote grid up, also the posted ring keys and buttons (EV_RESET if any
        was held), its touches forgotten."""
        self._lib.easempe_remote_grid_release(self.handle)

    def remote_grid_post(self, kind: int, x: int, value: int, touch: int = 0xFF, flags: int = 0,
                         time_ns: int | None = None, y: int = 0) -> None:
        """An event of the surface's other parts (surface_shm.EV_BUTTON, EV_KNOB, EV_ENC,
        EV_ENC_KEY) or a key held without a finger (EV_KEY at x, y; 2.3) for the engine to write
        while it has the grid (easempe_remote_grid_post: in order with the touches; the held
        buttons, ring keys and keys before a BUTTON, an ENC_KEY and a KEY; a posted key is one
        more holder besides the fingers)."""
        from .surface_shm import SurfaceEvent, now_ns
        ev = SurfaceEvent(now_ns() if time_ns is None else int(time_ns), int(kind), int(touch), int(x), int(y),
                          int(value), 0, 0, 0, int(flags))
        _check(self._lib.easempe_remote_grid_post(self.handle, ctypes.byref(ev)), "remote_grid_post")

    def connect(self, port: str) -> None:
        _check(self._lib.easempe_connect(self.handle, port.encode()), f"connect to {port}")
