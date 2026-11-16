from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.tts import deepen, lowpass, shape, strip_speech


class SpeechTextTests(unittest.TestCase):
    def test_strips_code_and_urls(self):
        text = strip_speech("veja `calc` em https://exemplo.com **agora**")
        self.assertIn("calc", text)
        self.assertNotIn("http", text)
        self.assertNotIn("*", text)


class ShapeTests(unittest.TestCase):
    def test_deepen_makes_the_clip_longer(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy ausente")
        rate = 8000
        tone = np.sin(2 * np.pi * 220 * np.arange(rate) / rate).astype(np.float32)
        out, _ = deepen(tone, rate, semitones=-3, slower=1.06)
        self.assertGreater(len(out), len(tone))

    def test_lowpass_cuts_brightness(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy ausente")
        rate = 8000
        t = np.arange(rate) / rate
        bright = (np.sin(2 * np.pi * 200 * t) + np.sin(2 * np.pi * 3000 * t)).astype(np.float32)
        dull = lowpass(bright, rate, 600)
        spec_in = np.abs(np.fft.rfft(bright))
        spec_out = np.abs(np.fft.rfft(dull))
        freqs = np.fft.rfftfreq(len(bright), 1 / rate)
        hi = freqs > 1500
        self.assertLess(float(spec_out[hi].mean()), float(spec_in[hi].mean()))

    def test_shape_keeps_finite_samples(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy ausente")
        tone = np.sin(np.linspace(0, 40 * math.pi, 2048)).astype(np.float32)
        out, rate = shape(tone, 8000, semitones=-3, cutoff_hz=3000)
        self.assertEqual(rate, 8000)
        self.assertTrue(np.isfinite(out).all())
