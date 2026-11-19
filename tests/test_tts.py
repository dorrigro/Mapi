from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.tts import VOICE_PROFILES, deepen, lowpass, shape, strip_speech, voice_settings, warmth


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


class VoiceProfileTests(unittest.TestCase):
    def test_profile_fills_settings_and_config_wins(self):
        deep = voice_settings({"tts_voice": "profunda"})
        self.assertEqual(deep["tts_pitch"], VOICE_PROFILES["profunda"]["tts_pitch"])
        self.assertLess(deep["tts_pitch"], VOICE_PROFILES["padrao"]["tts_pitch"])
        tuned = voice_settings({"tts_voice": "profunda", "tts_pitch": -2})
        self.assertEqual(tuned["tts_pitch"], -2)

    def test_unknown_profile_falls_back_to_default(self):
        self.assertEqual(voice_settings({"tts_voice": "nada"})["tts_pitch"], VOICE_PROFILES["padrao"]["tts_pitch"])
        self.assertEqual(voice_settings(None)["tts_warmth_db"], 0.0)

    def test_warmth_raises_body_relative_to_highs(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy ausente")
        rate = 8000
        t = np.arange(rate) / rate
        mix = (np.sin(2 * np.pi * 150 * t) + np.sin(2 * np.pi * 2000 * t)).astype(np.float32)
        out = warmth(mix, rate, 6.0)
        spec = np.abs(np.fft.rfft(out))
        freqs = np.fft.rfftfreq(len(out), 1 / rate)
        low = spec[np.argmin(np.abs(freqs - 150))]
        high = spec[np.argmin(np.abs(freqs - 2000))]
        self.assertGreater(float(low / high), 1.8)
