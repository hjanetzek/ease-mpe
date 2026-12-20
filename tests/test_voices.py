# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

import unittest

from ease_mpe.voices import VoiceAllocator


class VoiceAllocatorTest(unittest.TestCase):
    def test_round_robin(self):
        v = VoiceAllocator(15)
        self.assertEqual(v.channels, list(range(2, 17)))
        channels = [v.allocate(i)[0].channel for i in range(15)]
        self.assertEqual(channels, list(range(2, 17)))

    def test_never_used_before_released(self):
        v = VoiceAllocator(4)
        v.allocate("a")
        v.allocate("b")
        v.release("a")
        # Channel 2 was just released: the unused channels 4, 5 first
        self.assertEqual(v.allocate("c")[0].channel, 4)
        self.assertEqual(v.allocate("d")[0].channel, 5)
        self.assertEqual(v.allocate("e")[0].channel, 2)

    def test_least_recently_released(self):
        v = VoiceAllocator(3)
        for key in "abc":
            v.allocate(key)
        v.release("b")  # channel 3 first
        v.release("a")  # then channel 2
        v.release("c")  # then channel 4
        self.assertEqual(v.allocate("d")[0].channel, 3)
        self.assertEqual(v.allocate("e")[0].channel, 2)
        self.assertEqual(v.allocate("f")[0].channel, 4)

    def test_stealing_the_oldest(self):
        v = VoiceAllocator(2)
        v.allocate("a")
        v.allocate("b")
        voice, stolen = v.allocate("c")
        self.assertEqual(stolen.key, "a")
        self.assertEqual(voice.channel, 2)
        self.assertIsNone(v.voice("a"))
        # The stolen key's release does nothing
        self.assertIsNone(v.release("a"))
        voice, stolen = v.allocate("d")
        self.assertEqual((voice.channel, stolen.key), (3, "b"))

    def test_errors(self):
        v = VoiceAllocator(2)
        v.allocate("a")
        with self.assertRaises(ValueError):
            v.allocate("a")
        with self.assertRaises(ValueError):
            VoiceAllocator(0)
        with self.assertRaises(ValueError):
            VoiceAllocator(16)

    def test_upper_zone(self):
        v = VoiceAllocator(3, master=16)
        self.assertEqual(v.channels, [15, 14, 13])


if __name__ == "__main__":
    unittest.main()
