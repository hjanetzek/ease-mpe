# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""Tunings: microtonal retuning through MPE's per-note pitch bend (README "Tunings").

In MPE every note has its own channel, so the initial pitch bend can put each note at any pitch:
any tuning on any MPE synth, without tuning support in the synth. Two kinds of microtonality,
kept apart on purpose:

- **A scale** (scaler.py) decides *which* pitches the keygrid and the hands lay out: its steps
  per period are the keys (17-TET has 17, Bohlen-Pierce 13 in a tritave). A Scala file of any
  step count can be used as a scale (``scale = "file:PATH"`` or a tuning's name).
- **A tuning** (this module) **retunes the 12 chromatic keys**: each MIDI note keeps its place
  (C is still C, the drum pad still the kick) and gets the cents offset of its pitch class, the
  1/1 at the tuning's root. Only tunings of exactly 12 steps per period are retunings (just
  intonation, Pythagorean, meantone, well temperaments, maqam Rast with its half-flat E and B).
  A retuning applies to every surface: the keygrid and the hands with a 12-tone scale (its
  degrees retuned: C major in just intonation), the drums, the handpan, the thunder. With a
  scale that has its own pitches (17-TET, a Scala scale) the tuning is not applied (a status
  note says so).

The map (``Retuning.pitch``): a 12-TET pitch p, its distance from the root r in semitones, k =
floor(p - r): ``r + (k // 12) * period + cents[k % 12] / 100``, fractional pitches interpolated
between the neighbouring keys (so a glide between two keys runs from one tuned pitch to the
other); plus the concert pitch's shift, ``12 * log2(reference_hz / 440)``.

Scala files (``.scl``, https://www.huygens-fokker.org/scala/scl_format.html): ``!`` lines are
comments; the first other line is the description, the next the number of pitches N, then N
pitches, one per line: with a dot in cents, else a ratio ``a/b`` or an integer ``a`` (``a/1``);
the last is the period (usually 2/1). The 1/1 is implicit. Keyboard mappings (``.kbm``) are not
read: the root is ``tuning_root`` (or the tonic) and the concert pitch ``tuning_reference_hz``.

Where tunings come from: the built-in ones (BUILTIN), ``$XDG_DATA_HOME/ease-mpe/tunings/*.scl``
(default ``~/.local/share/ease-mpe/tunings``; the file's name without ``.scl`` is the tuning's),
``file:PATH`` for any file, and a host's own (``Instrument.set_tuning``: ``host_tuning``).
"""

import math
import os
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .scaler import SCALES, TOLERANCE, Scale

EQUAL = "12-TET"
"""The default: no retuning (every note as the synth plays it)."""
FILE_PREFIX = "file:"
CONCERT_A = 440.0
MAX_STEPS = 1024


class TuningError(ValueError):
    pass


@dataclass(frozen=True)
class Tuning:
    name: str
    steps: tuple[float, ...]
    """The pitches above the 1/1 in cents, ascending, the last the period (as in a Scala file:
    the 1/1 itself is left out)."""
    description: str = ""
    source: str = "built-in"
    """"built-in", the file's path, or "host"."""

    def __post_init__(self):
        steps = tuple(float(s) for s in self.steps)
        object.__setattr__(self, "steps", steps)
        if not steps:
            raise TuningError(f"tuning {self.name!r}: no pitches")
        if len(steps) > MAX_STEPS:
            raise TuningError(f"tuning {self.name!r}: at most {MAX_STEPS} pitches")
        if not all(math.isfinite(s) for s in steps):
            raise TuningError(f"tuning {self.name!r}: a pitch is not a number")
        if steps[0] <= 0 or any(b <= a for a, b in zip(steps, steps[1:])):
            raise TuningError(f"tuning {self.name!r}: the pitches must ascend from above the 1/1 (cents > 0)")

    @property
    def size(self) -> int:
        """Pitches per period."""
        return len(self.steps)

    @property
    def period(self) -> float:
        """The period in cents (1200: the octave)."""
        return self.steps[-1]

    @property
    def cents(self) -> tuple[float, ...]:
        """The pitches of one period from the 1/1: 0 first, the period last."""
        return (0.0,) + self.steps

    @property
    def retuning(self) -> bool:
        """Exactly 12 pitches per period: usable as a tuning of the 12 chromatic keys."""
        return self.size == 12

    def scale(self) -> Scale:
        """The tuning as a scale (scaler.Scale, semitones) for the keygrid and the hands."""
        return Scale(self.name, tuple(c / 100 for c in self.cents))

    def deviations(self) -> tuple[float, ...]:
        """A retuning's 12 offsets from 12-TET in cents (pitch class i above the 1/1)."""
        return tuple(c - 100 * i for i, c in enumerate(self.cents[:12]))

    def info(self) -> dict:
        return {"name": self.name, "size": self.size, "period": round(self.period, 6),
                "cents": [round(c, 6) for c in self.cents], "description": self.description, "source": self.source,
                "retuning": self.retuning}


# ---- Scala files --------------------------------------------------------------------------

def parse_pitch(text: str) -> float:
    """A Scala pitch in cents: "386.31" (cents, with a dot), "5/4" or "2" (a ratio)."""
    word = text.strip().split()[0] if text.strip() else ""
    if not word:
        raise TuningError("an empty pitch")
    if "." in word:
        try:
            return float(word)
        except ValueError:
            raise TuningError(f"pitch {word!r}: cents such as 386.31") from None
    try:
        ratio = Fraction(word)
    except (ValueError, ZeroDivisionError):
        raise TuningError(f"pitch {word!r}: a ratio such as 5/4 or 2, or cents with a dot") from None
    if ratio <= 0:
        raise TuningError(f"pitch {word!r}: a ratio above 0")
    return 1200 * math.log2(ratio)


def parse_scl(text: str, name: str, source: str = "") -> Tuning:
    """A tuning of a Scala file's text (TuningError for a bad one)."""
    lines = [line.rstrip("\r") for line in text.split("\n") if not line.startswith("!")]
    if not lines:
        raise TuningError(f"{name}: no description line (a Scala file: description, count, pitches)")
    description = lines[0].strip()
    rest = [line for line in lines[1:] if line.strip()]
    if not rest:
        raise TuningError(f"{name}: no pitch count")
    try:
        count = int(rest[0].split()[0])
    except ValueError:
        raise TuningError(f"{name}: the pitch count {rest[0].strip()!r} is not a number") from None
    if not 1 <= count <= MAX_STEPS:
        raise TuningError(f"{name}: the pitch count must be 1..{MAX_STEPS}")
    pitches = rest[1:]
    if len(pitches) < count:
        raise TuningError(f"{name}: {count} pitches announced, {len(pitches)} given")
    try:
        steps = tuple(parse_pitch(p) for p in pitches[:count])
    except TuningError as ex:
        raise TuningError(f"{name}: {ex}") from None
    return Tuning(name, steps, description, source)


def scl_text(tuning: Tuning) -> str:
    """A Scala file of a tuning (cents)."""
    lines = [f"! {tuning.name}.scl", "!", tuning.description, f" {tuning.size}", "!"]
    lines += [f" {c:.6f}" for c in tuning.steps]
    return "\n".join(lines) + "\n"


# ---- The built-in tunings -----------------------------------------------------------------

def _fifths(fifth: float, low: int = -3) -> str:
    """The 12 pitch classes of a chain of 12 equal fifths (cents) from ``low`` fifths below the
    1/1 (Eb .. G# for -3), as Scala cents."""
    by_class = {}
    for k in range(low, low + 12):
        c = (k * fifth) % 1200
        by_class[round(c / 100) % 12] = c
    return " ".join(f"{by_class[i]:.6f}" for i in range(1, 12)) + " 2/1"


MEANTONE_FIFTH = 1200 * math.log2(5) / 4
"""The quarter-comma meantone fifth: four of them make a pure major third (5/4) plus two octaves."""
PURE_FIFTH = 1200 * math.log2(3 / 2)
PYTHAGOREAN_COMMA = 12 * PURE_FIFTH - 7 * 1200


def _werckmeister3() -> str:
    """Werckmeister III ("correct temperament" no. 1, 1691): the fifths C-G, G-D, D-A and B-F#
    narrowed by a quarter of the Pythagorean comma, the others pure."""
    t = PURE_FIFTH - PYTHAGOREAN_COMMA / 4
    g = t
    d = 2 * t - 1200
    a = 3 * t - 1200
    e = a + PURE_FIFTH - 1200
    b = e + PURE_FIFTH
    fs = b + t - 1200
    # The pure fifths below C: F, Bb, Eb, Ab, Db (as ratios: 4/3, 16/9, 32/27, 128/81, 256/243)
    return (f"256/243 {d:.6f} 32/27 {e:.6f} 4/3 {fs:.6f} {g:.6f} 128/81 {a:.6f} 16/9 {b:.6f} 2/1")


def _kirnberger3() -> str:
    """Kirnberger III (1779): C-G-D-A-E four quarter-comma meantone fifths (a pure third C-E),
    E-B-F# pure, F#-C# narrowed by the schisma, the fifths below C pure."""
    m = MEANTONE_FIFTH
    d = 2 * m - 1200
    a = 3 * m - 1200
    return f"256/243 {d:.6f} 32/27 5/4 4/3 45/32 {m:.6f} 128/81 {a:.6f} 16/9 15/8 2/1"


BUILTIN_SCL = (
    ("just 5-limit",
     "5-limit just intonation on the 1/1 (pure thirds and fifths: 16/15 9/8 6/5 5/4 4/3 45/32 3/2 8/5 5/3 9/5 "
     "15/8; Ellis' 'just' chromatic of Helmholtz, On the Sensations of Tone)",
     "16/15 9/8 6/5 5/4 4/3 45/32 3/2 8/5 5/3 9/5 15/8 2/1"),
    ("pythagorean",
     "Pythagorean (3-limit): a chain of pure fifths 3/2 from Eb to G# (the wolf G#-Eb)",
     "2187/2048 9/8 32/27 81/64 4/3 729/512 3/2 6561/4096 27/16 16/9 243/128 2/1"),
    ("meantone",
     "Quarter-comma meantone (Aron 1523, Zarlino): fifths narrowed by a quarter of the syntonic comma, pure "
     "major thirds 5/4; Eb to G#",
     _fifths(MEANTONE_FIFTH)),
    ("werckmeister III",
     "Werckmeister III (1691): C-G-D-A and B-F# narrowed by 1/4 Pythagorean comma, the other fifths pure",
     _werckmeister3()),
    ("kirnberger III",
     "Kirnberger III (1779): C-G-D-A-E in quarter-comma meantone (C-E pure), the other fifths pure but F#-C# "
     "(the schisma)",
     _kirnberger3()),
    ("maqam rast",
     "Maqam Rast on the 1/1 (Rast on C with the tonic C): the third and seventh half-flat, 24-TET quarter tones "
     "on the E and B keys (E −50 ¢, B −50 ¢; Eb and Bb stay); after maqamworld.com's notation",
     "100.0 200.0 300.0 350.0 500.0 600.0 700.0 800.0 900.0 1000.0 1050.0 2/1"),
    ("shruti 22",
     "The 22 shrutis of Indian theory as 5-limit just ratios (22 pitches per octave: a scale, not a retuning of "
     "the 12 keys); the common table after Danielou, Introduction to the Study of Musical Scales (1943), as in "
     "Wikipedia's 'Shruti (music)'",
     "256/243 16/15 10/9 9/8 32/27 6/5 5/4 81/64 4/3 27/20 45/32 729/512 3/2 128/81 8/5 5/3 27/16 16/9 9/5 15/8 "
     "243/128 2/1"),
    ("maqam bayati",
     "Maqam Bayati on the 1/1 (Bayati on D with the tonic D): the second half-flat, a 24-TET quarter tone on "
     "the key a whole tone above the 1/1 (E −50 ¢ on D); after maqamworld.com's notation",
     "100.0 150.0 300.0 400.0 500.0 600.0 700.0 800.0 900.0 1000.0 1100.0 2/1"),
)
"""(name, description, the pitches in Scala syntax): the built-in tunings, the 12-note retunings
and the 22 shrutis (a scale, and glide steps: glide_quantize "tuning:shruti 22"). The equal
scales of other step counts (24-TET, 31-TET, the harmonics 8-16, 17-TET, 19-TET, Bohlen-Pierce)
are in scaler.SCALES."""


def _builtin() -> dict[str, Tuning]:
    result = {EQUAL: Tuning(EQUAL, tuple(100.0 * i for i in range(1, 13)),
                            "12-tone equal temperament: no retuning (the default)")}
    for name, description, pitches in BUILTIN_SCL:
        result[name] = Tuning(name, tuple(parse_pitch(p) for p in pitches.split()), description)
    return result


BUILTIN: dict[str, Tuning] = _builtin()


# ---- The library: built-in, the user's directory, files -----------------------------------

def user_dir() -> Path:
    """``$XDG_DATA_HOME/ease-mpe/tunings`` (default ``~/.local/share/ease-mpe/tunings``)."""
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "ease-mpe" / "tunings"


_file_cache: dict[str, tuple[tuple, Tuning | TuningError]] = {}
_dir_cache: dict[str, tuple[tuple, dict[str, Path]]] = {}


def load_file(path: str | os.PathLike, name: str | None = None) -> Tuning:
    """A Scala file's tuning (cached while the file doesn't change); TuningError."""
    path = os.path.abspath(os.fspath(path))
    try:
        st = os.stat(path)
    except OSError as ex:
        raise TuningError(f"tuning file {path}: {ex.strerror or ex}") from None
    key = (st.st_mtime_ns, st.st_size, name)
    cached = _file_cache.get(path)
    if cached is not None and cached[0] == key:
        if isinstance(cached[1], TuningError):
            raise cached[1]
        return cached[1]
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(1 << 20)
        result: Tuning | TuningError = parse_scl(text, name or FILE_PREFIX + path, path)
    except OSError as ex:
        result = TuningError(f"tuning file {path}: {ex.strerror or ex}")
    except TuningError as ex:
        result = ex
    _file_cache[path] = (key, result)
    if isinstance(result, TuningError):
        raise result
    return result


def user_files() -> dict[str, Path]:
    """The user's ``.scl`` files by name (the file name without ``.scl``; names of the built-in
    tunings and scales are left out: those stay as they are)."""
    directory = user_dir()
    try:
        st = directory.stat()
        entries = sorted(directory.glob("*.scl"))
    except OSError:
        return {}
    key = (st.st_mtime_ns, tuple(entries))
    cached = _dir_cache.get(str(directory))
    if cached is not None and cached[0] == key:
        return cached[1]
    files = {p.stem: p for p in entries if p.stem not in BUILTIN and p.stem not in SCALES}
    _dir_cache[str(directory)] = (key, files)
    return files


def host_tuning(settings) -> Tuning | None:
    """The host's tuning of the settings (host_tuning, host_tuning_name), None without one."""
    steps = getattr(settings, "host_tuning", ())
    if not steps:
        return None
    return Tuning(settings.host_tuning_name, tuple(steps), "from the host", "host")


def find(name: str, settings=None) -> Tuning:
    """The tuning of a name: the host's (``settings.host_tuning_name``), "file:PATH", a built-in
    one, a file in the user's directory. TuningError if there is none or it can't be read."""
    name = str(name)
    host = host_tuning(settings) if settings is not None else None
    if host is not None and name == host.name:
        return host
    if name.startswith(FILE_PREFIX):
        return load_file(name[len(FILE_PREFIX):])
    if name in BUILTIN:
        return BUILTIN[name]
    path = user_files().get(name)
    if path is not None:
        return load_file(path, name)
    raise TuningError(f"unknown tuning {name!r}; tunings: {', '.join(tuning_names(settings))} (or file:PATH, "
                      f".scl files in {user_dir()})")


def library(settings=None) -> list[Tuning]:
    """Every tuning there is: built-in, the user's files (those that read), the host's."""
    result = list(BUILTIN.values())
    for name, path in user_files().items():
        try:
            result.append(load_file(path, name))
        except TuningError:
            pass
    host = host_tuning(settings) if settings is not None else None
    if host is not None:
        result = [t for t in result if t.name != host.name] + [host]
    return result


def tuning_names(settings=None) -> list[str]:
    """The tunings' names usable as ``tuning`` (12 pitches per period), 12-TET first."""
    return [t.name for t in library(settings) if t.retuning]


def scale_names(settings=None) -> list[str]:
    """The scales offered: scaler.SCALES, then the tunings of another step count (usable as a
    scale; a 12-pitch one too, by its name)."""
    return list(SCALES) + [t.name for t in library(settings) if not t.retuning and t.name not in SCALES]


def find_scale(name: str, settings=None) -> Scale:
    """The scale of a ``scale`` setting: scaler.SCALES, else a tuning's (find) as a scale."""
    if name in SCALES:
        return SCALES[name]
    return find(name, settings).scale()


def twelve_tone(scale: Scale) -> bool:
    """A scale of the 12 chromatic keys (whole semitones in an octave): a tuning retunes it."""
    return abs(scale.period - 12) <= TOLERANCE and all(abs(s - round(s)) <= TOLERANCE for s in scale.steps)


def check_settings(settings) -> None:
    """The tuning settings (TuningError)."""
    if settings.host_tuning:
        name = settings.host_tuning_name
        if not name or name == EQUAL or name in SCALES or name.startswith(FILE_PREFIX):
            raise TuningError("host_tuning_name: a name of its own (not 12-TET, a built-in scale or file:)")
        host_tuning(settings)
    if settings.tuning in SCALES and settings.tuning not in BUILTIN:
        raise TuningError(f"{settings.tuning!r} is a scale (its own steps per period, not a retuning of the 12 "
                          f"keys): scale={settings.tuning!r}")
    tuning = find(settings.tuning, settings)
    if not tuning.retuning:
        raise TuningError(f"tuning {settings.tuning!r} has {tuning.size} pitches per period: a tuning retunes the "
                          f"12 keys; use it as the scale (scale={settings.tuning!r})")
    if settings.scale not in SCALES:
        find(settings.scale, settings)


# ---- Retuning -----------------------------------------------------------------------------

@dataclass(frozen=True)
class Retuning:
    """A 12-pitch tuning placed on the keys: ``pitch(p)`` is the tuned pitch of a 12-TET pitch."""
    tuning: Tuning
    root: float
    """The MIDI note (12-TET) of the 1/1: its pitch class and the octave the period counts from."""
    shift: float = 0.0
    """The concert pitch's shift in semitones (12 log2(reference_hz / 440))."""

    def _key(self, k: int) -> float:
        octave, index = divmod(k, 12)
        return octave * self.tuning.period / 100 + self.tuning.cents[index] / 100

    def pitch(self, p: float) -> float:
        rel = p - self.root
        k = math.floor(rel)
        frac = rel - k
        if frac > 1 - 1e-9:
            k, frac = k + 1, 0.0
        elif frac < 1e-9:
            frac = 0.0
        low = self._key(k)
        if frac:
            low += (self._key(k + 1) - low) * frac
        return self.root + low + self.shift

    def offset(self, p: float) -> float:
        """The tuned pitch's distance from p in semitones."""
        return self.pitch(p) - p


def reference_shift(settings) -> float:
    hz = settings.tuning_reference_hz
    return 0.0 if hz is None else 12 * math.log2(hz / CONCERT_A)


def retuning(settings, tonic: float) -> Retuning | None:
    """The settings' retuning with the surface's tonic (semitones above C) as the root unless
    ``tuning_root`` gives one; None for 12-TET at A = 440 (nothing to retune)."""
    if settings.tuning == EQUAL and settings.tuning_reference_hz is None:
        return None
    root = float(settings.tuning_root) if settings.tuning_root is not None else 60.0 + tonic % 12
    return Retuning(find(settings.tuning, settings), root, reference_shift(settings))


def status_note(settings, applied: bool) -> str:
    """The tuning's note for the status line: "" when it plays as it should; else why not or
    what's off (the scale has its own pitches; channel mode)."""
    if settings.tuning == EQUAL and settings.tuning_reference_hz is None:
        return ""
    if not applied:
        return (f"Tuning {settings.tuning}: not applied, the scale {settings.scale} has its own pitches "
                "(a tuning retunes the 12 keys)")
    if settings.mode == "channel":
        return (f"Tuning {settings.tuning} in channel mode: one bend for all notes, only the latest is in tune "
                "(MPE tunes each)")
    return ""
