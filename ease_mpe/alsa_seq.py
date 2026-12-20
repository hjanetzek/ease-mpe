# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""A minimal ALSA sequencer client through ctypes on libasound.so.2 (no Python MIDI packages).

Adapted from drivenbymoss-rust support/controller_simulator/sim_common/alsa_seq.py: messages are
encoded with ``snd_midi_event_encode`` and sent direct (no queue) to the subscribers of a port.
ease-mpe only sends in phase 1, so the reader thread is left out (the echo of incoming notes,
phase 2, brings it back) and the ports are plain application ports.
"""

import ctypes
import ctypes.util
import errno
import os
import threading

from .output import MidiOut

SND_SEQ_OPEN_OUTPUT = 1
SND_SEQ_OPEN_DUPLEX = 3
SND_SEQ_NONBLOCK = 1
SND_SEQ_PORT_CAP_READ = 1 << 0
SND_SEQ_PORT_CAP_WRITE = 1 << 1
SND_SEQ_PORT_CAP_SUBS_READ = 1 << 5
SND_SEQ_PORT_CAP_SUBS_WRITE = 1 << 6
SND_SEQ_PORT_TYPE_MIDI_GENERIC = 1 << 1
SND_SEQ_PORT_TYPE_SOFTWARE = 1 << 17
SND_SEQ_PORT_TYPE_APPLICATION = 1 << 20
SND_SEQ_QUEUE_DIRECT = 253
SND_SEQ_ADDRESS_SUBSCRIBERS = 254
SND_SEQ_ADDRESS_UNKNOWN = 253
EVENT_SIZE = 64  # sizeof(snd_seq_event_t) is 28 on 64 bit Linux; some room
BUFFER_SIZE = 1 << 12

# A port others read from (connect it to a synth)
OUTPUT_CAPS = SND_SEQ_PORT_CAP_READ | SND_SEQ_PORT_CAP_SUBS_READ
PORT_TYPE = SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_SOFTWARE | SND_SEQ_PORT_TYPE_APPLICATION


class AlsaError(RuntimeError):
    pass


_lib = None


def library():
    global _lib
    if _lib is None:
        name = ctypes.util.find_library("asound") or "libasound.so.2"
        try:
            _lib = ctypes.CDLL(name)
        except OSError as ex:
            raise AlsaError(f"libasound not found: {ex}") from ex
        _lib.snd_midi_event_encode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_void_p]
        _lib.snd_midi_event_encode.restype = ctypes.c_long
        _lib.snd_seq_client_info_get_name.restype = ctypes.c_char_p
        _lib.snd_seq_port_info_get_name.restype = ctypes.c_char_p
    return _lib


def available() -> bool:
    """True if the ALSA sequencer can be opened."""
    if not os.path.exists("/dev/snd/seq"):
        return False
    try:
        library()
    except AlsaError:
        return False
    return True


class AlsaSeq:
    """A sequencer client with output ports (one per name)."""

    def __init__(self, client_name: str, port_names: list[str]):
        self.lib = library()
        self.seq = ctypes.c_void_p()
        if self.lib.snd_seq_open(ctypes.byref(self.seq), b"default", SND_SEQ_OPEN_DUPLEX, SND_SEQ_NONBLOCK) != 0:
            raise AlsaError("can't open the ALSA sequencer")
        self.lib.snd_seq_set_client_name(self.seq, client_name.encode())
        self.client_id = self.lib.snd_seq_client_id(self.seq)
        self.ports: dict[str, int] = {}
        for name in port_names:
            port = self.lib.snd_seq_create_simple_port(self.seq, name.encode(), OUTPUT_CAPS, PORT_TYPE)
            if port < 0:
                raise AlsaError(f"can't create the port {name!r}")
            self.ports[name] = port
        self.encoder = ctypes.c_void_p()
        if self.lib.snd_midi_event_new(BUFFER_SIZE, ctypes.byref(self.encoder)) != 0:
            raise AlsaError("can't create the MIDI event coder")
        self.lock = threading.Lock()
        self._closed = False

    def send(self, data: bytes, port: int) -> None:
        """Send one complete message to the subscribers of a port."""
        if not data:
            return
        event = ctypes.create_string_buffer(EVENT_SIZE)
        with self.lock:
            if self._closed:
                return
            self.lib.snd_midi_event_reset_encode(self.encoder)
            used = self.lib.snd_midi_event_encode(self.encoder, bytes(data), len(data), event)
            if used != len(data) or event.raw[0] == 0:
                return  # not a complete message
            # snd_seq_event_t: type, flags, tag, queue, time (8), source (client, port), dest (client, port)
            event[3:4] = bytes([SND_SEQ_QUEUE_DIRECT])
            event[12:14] = bytes([0, port])
            event[14:16] = bytes([SND_SEQ_ADDRESS_SUBSCRIBERS, SND_SEQ_ADDRESS_UNKNOWN])
            result = self.lib.snd_seq_event_output_direct(self.seq, event)
        if result < 0 and result != -errno.EAGAIN:
            raise AlsaError(f"snd_seq_event_output_direct failed ({result})")

    def connect_to(self, port: int, target: tuple[int, int]) -> None:
        """Connect our port to a destination (an existing connection is fine)."""
        result = self.lib.snd_seq_connect_to(self.seq, port, target[0], target[1])
        if result < 0 and result != -errno.EBUSY:
            raise AlsaError(f"can't connect to {target[0]}:{target[1]}")

    def list_ports(self) -> list[tuple[int, int, str, str]]:
        """All ports of all clients: (client, port, client name, port name)."""
        lib = self.lib
        cinfo = ctypes.c_void_p()
        pinfo = ctypes.c_void_p()
        lib.snd_seq_client_info_malloc(ctypes.byref(cinfo))
        lib.snd_seq_port_info_malloc(ctypes.byref(pinfo))
        result = []
        try:
            lib.snd_seq_client_info_set_client(cinfo, -1)
            while lib.snd_seq_query_next_client(self.seq, cinfo) >= 0:
                client = lib.snd_seq_client_info_get_client(cinfo)
                cname = lib.snd_seq_client_info_get_name(cinfo).decode(errors="replace")
                lib.snd_seq_port_info_set_client(pinfo, client)
                lib.snd_seq_port_info_set_port(pinfo, -1)
                while lib.snd_seq_query_next_port(self.seq, pinfo) >= 0:
                    port = lib.snd_seq_port_info_get_port(pinfo)
                    pname = lib.snd_seq_port_info_get_name(pinfo).decode(errors="replace")
                    result.append((client, port, cname, pname))
        finally:
            lib.snd_seq_client_info_free(cinfo)
            lib.snd_seq_port_info_free(pinfo)
        return result

    def resolve(self, name: str) -> tuple[int, int] | None:
        """A port given as "client:port", else by name: a port or client name equal to it, else
        the first containing it (e.g. "Surge XT")."""
        if ":" in name and all(part.isdigit() for part in name.split(":", 1)):
            client, port = name.split(":", 1)
            return (int(client), int(port))
        ports = [p for p in self.list_ports() if p[0] != self.client_id]
        for test in (lambda p: name in (p[3], p[2]), lambda p: name in p[3] or name in p[2]):
            for client, port, cname, pname in ports:
                if test((client, port, cname, pname)):
                    return (client, port)
        return None

    def close(self) -> None:
        with self.lock:
            if self._closed:
                return
            self._closed = True
            self.lib.snd_midi_event_free(self.encoder)
            self.lib.snd_seq_close(self.seq)


class AlsaSeqOut(MidiOut):
    """The standalone output: the bytes to the subscribers of a port of an AlsaSeq (send errors
    go to ``on_error``, the instrument goes on)."""

    def __init__(self, seq: AlsaSeq, port: int, on_error=None):
        self.seq = seq
        self.port = port
        self.on_error = on_error

    def raw(self, data: bytes) -> None:
        try:
            self.seq.send(data, self.port)
        except AlsaError as ex:
            if self.on_error is not None:
                self.on_error(f"MIDI send failed: {ex}")
