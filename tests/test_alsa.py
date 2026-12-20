# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The ALSA sequencer client (skipped without /dev/snd/seq): the output port is visible, a second
client connected to it receives the bytes."""

import ctypes
import os
import time
import unittest

from ease_mpe import alsa_seq

NAME = f"ease-mpe (unittest {os.getpid()})"


@unittest.skipUnless(alsa_seq.available(), "no ALSA sequencer")
class AlsaTest(unittest.TestCase):
    def test_port_and_send(self):
        try:
            out = alsa_seq.AlsaSeq(NAME, ["MPE out"])
        except alsa_seq.AlsaError as ex:
            # /dev/snd/seq is there but can't be opened (a build chroot, no permission)
            self.skipTest(f"no usable ALSA sequencer: {ex}")
        try:
            port = out.ports["MPE out"]
            ports = out.list_ports()
            self.assertIn((out.client_id, port, NAME, "MPE out"), ports)
            # A receiver: a plain client with a writable port, connected from our output
            lib = alsa_seq.library()
            seq = ctypes.c_void_p()
            self.assertEqual(lib.snd_seq_open(ctypes.byref(seq), b"default", alsa_seq.SND_SEQ_OPEN_DUPLEX,
                                              alsa_seq.SND_SEQ_NONBLOCK), 0)
            try:
                lib.snd_seq_set_client_name(seq, f"{NAME} in".encode())
                in_port = lib.snd_seq_create_simple_port(seq, b"in", alsa_seq.SND_SEQ_PORT_CAP_WRITE
                                                         | alsa_seq.SND_SEQ_PORT_CAP_SUBS_WRITE, alsa_seq.PORT_TYPE)
                receiver = (lib.snd_seq_client_id(seq), in_port)
                self.assertEqual(out.resolve(f"{receiver[0]}:{receiver[1]}"), receiver)
                self.assertEqual(out.resolve(f"{NAME} in"), receiver)
                out.connect_to(port, receiver)
                out.send(bytes.fromhex("91 3C 64"), port)
                lib.snd_seq_event_input.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
                raw = None
                for _ in range(100):
                    ev = ctypes.c_void_p()
                    if lib.snd_seq_event_input(seq, ctypes.byref(ev)) >= 0 and ev.value:
                        data = ctypes.string_at(ev.value, 28)
                        # SND_SEQ_EVENT_NOTEON = 6 (the subscription's announcement comes first)
                        if data[0] == 6:
                            raw = data
                            break
                        continue
                    time.sleep(0.01)
                self.assertIsNotNone(raw, "no Note On received")
                # The note data: channel, note, velocity
                self.assertEqual(tuple(raw[16:19]), (1, 60, 100))
            finally:
                lib.snd_seq_close(seq)
        finally:
            out.close()


if __name__ == "__main__":
    unittest.main()
