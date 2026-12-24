"""Tests for Paulstretch time-stretching, spectral tilt, curved fades and long WAV processing."""

from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np

from antipode.engine import AudioEngine
from antipode.synthesis import SAMPLE_RATE, spectral_filter


class StretchAndSpectralLabTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.engine = AudioEngine(Path(self.directory.name) / "audio")

    def test_paulstretch_stretches_deterministically_and_preserves_pitch_and_channels(self):
        self.engine.generate_sound("tone.wav", preset="tone", duration=0.5, note="A4", level_db=-6)
        first = self.engine.process_audio("tone.wav", "stretch-a.wav", stretch=4.0, stretch_window=0.2, seed=42)
        second = self.engine.process_audio("tone.wav", "stretch-b.wav", stretch=4.0, stretch_window=0.2, seed=42)
        different = self.engine.process_audio("tone.wav", "stretch-c.wav", stretch=4.0, stretch_window=0.2, seed=99)

        self.assertEqual(first["frames"], 4 * 24_000)
        self.assertEqual(first["channels"], 1)
        self.assertEqual(first["full_scale_samples"], 0)
        self.assertAlmostEqual(first["spectral_centroid_hz"], 440.0, delta=15.0)
        self.assertEqual(
            (self.engine.workspace / "stretch-a.wav").read_bytes(),
            (self.engine.workspace / "stretch-b.wav").read_bytes(),
        )
        self.assertNotEqual(
            (self.engine.workspace / "stretch-a.wav").read_bytes(),
            (self.engine.workspace / "stretch-c.wav").read_bytes(),
        )
        self.assertEqual(second["frames"], first["frames"])
        self.assertEqual(different["frames"], first["frames"])

    def test_stereo_paulstretch_keeps_bass_coherent_and_widens_upper_halo(self):
        # Stereo source with identical L/R containing both 80 Hz sub and 1800 Hz harmonic.
        rate = SAMPLE_RATE
        t = np.arange(rate // 2) / rate
        mono = 0.35 * np.sin(2 * np.pi * 80 * t) + 0.35 * np.sin(2 * np.pi * 1800 * t)
        stereo = np.stack((mono, mono), axis=-1)
        pcm = np.rint(stereo * 32768).astype("<i2")
        with wave.open(str(self.engine.workspace / "dual.wav"), "wb") as wav:
            wav.setparams((2, 2, rate, len(pcm), "NONE", "not compressed"))
            wav.writeframes(pcm.tobytes())

        report = self.engine.process_audio("dual.wav", "halo.wav", stretch=4.0, stretch_window=0.25, seed=7)
        self.assertEqual(report["channels"], 2)
        self.assertEqual(report["frames"], 2 * rate)
        samples, _ = self.engine._read("halo.wav")

        # Separate sub (< 140 Hz) and upper band (> 500 Hz) to check L/R correlation.
        low = spectral_filter(samples, 0, 130, rate)
        high = spectral_filter(samples, 600, 12000, rate)
        low_corr = float(np.corrcoef(low[:, 0], low[:, 1])[0, 1])
        high_corr = float(np.corrcoef(high[:, 0], high[:, 1])[0, 1])
        self.assertGreater(low_corr, 0.98, f"Expected mono-coherent bass, got r={low_corr}")
        self.assertLess(abs(high_corr), 0.5, f"Expected wide stereo upper halo, got r={high_corr}")

    def test_paulstretch_silence_stays_silent(self):
        with wave.open(str(self.engine.workspace / "quiet.wav"), "wb") as wav:
            wav.setparams((2, 2, SAMPLE_RATE, 4800, "NONE", "not compressed"))
            wav.writeframes(bytes(4800 * 4))
        report = self.engine.process_audio("quiet.wav", "quiet-4x.wav", stretch=4.0, normalize_db=-3)
        self.assertEqual(report["frames"], 19200)
        self.assertIsNone(report["peak_dbfs"])
        self.assertIsNone(report["rms_dbfs"])

    def test_spectral_tilt_darkens_and_brightens_voice_and_noise(self):
        self.engine.generate_sound("choir.wav", preset="choir", duration=0.4, note="D3", seed=5, level_db=-6)
        base = self.engine.analyze_audio("choir.wav")
        dark = self.engine.process_audio("choir.wav", "dark.wav", spectral_tilt_db=-9.0, normalize_db=-6)
        bright = self.engine.process_audio("choir.wav", "bright.wav", spectral_tilt_db=9.0, normalize_db=-6)
        self.assertLess(dark["spectral_centroid_hz"], base["spectral_centroid_hz"] * 0.75)
        self.assertGreater(bright["spectral_centroid_hz"], base["spectral_centroid_hz"] * 1.25)

        self.engine.generate_sound("noise.wav", preset="noise", duration=0.2, seed=5, level_db=-6)
        n_base = self.engine.analyze_audio("noise.wav")
        n_dark = self.engine.process_audio("noise.wav", "n-dark.wav", spectral_tilt_db=-9.0, normalize_db=-6)
        n_bright = self.engine.process_audio("noise.wav", "n-bright.wav", spectral_tilt_db=9.0, normalize_db=-6)
        self.assertLess(n_dark["spectral_centroid_hz"], n_base["spectral_centroid_hz"] * 0.7)
        self.assertGreater(n_bright["spectral_centroid_hz"], n_base["spectral_centroid_hz"] * 1.1)

    def test_fade_curves_shape_slow_attacks_and_recipes(self):
        self.engine.generate_sound("pad.wav", preset="tone", duration=1.0, frequency=220, level_db=-6)
        self.engine.process_audio("pad.wav", "lin.wav", fade_in=0.5, fade_curve="linear")
        self.engine.process_audio("pad.wav", "cos.wav", fade_in=0.5, fade_curve="cosine")
        self.engine.process_audio("pad.wav", "exp.wav", fade_in=0.5, fade_curve="exponential")

        lin, _ = self.engine._read("lin.wav")
        cos, _ = self.engine._read("cos.wav")
        exp, _ = self.engine._read("exp.wav")
        # At 25% into the fade-in (0.125 s), exponential bloom is much quieter than linear, and cosine starts gently.
        early = slice(4000, 8000)
        lin_rms = float(np.sqrt(np.mean(lin[early] ** 2)))
        cos_rms = float(np.sqrt(np.mean(cos[early] ** 2)))
        exp_rms = float(np.sqrt(np.mean(exp[early] ** 2)))
        self.assertLess(exp_rms, cos_rms)
        self.assertLess(cos_rms, lin_rms)

        # Recipe layers accept fade_curve as well.
        recipe = {
            "duration": 0.5,
            "layers": [{"preset": "pad", "note": "D3", "duration": 0.5, "fade_in": 0.25, "fade_curve": "exponential"}],
        }
        rendered = self.engine.render_recipe(recipe, "recipe-exp.wav")
        self.assertEqual(rendered["channels"], 2)
        self.assertEqual(rendered["full_scale_samples"], 0)

    def test_invalid_stretch_tilt_and_fade_curve_rejected(self):
        self.engine.generate_sound("src.wav", duration=0.2)
        for kwargs in (
            {"stretch": 0.5},
            {"stretch": 33.0},
            {"stretch_window": 0.01},
            {"stretch_window": 3.0},
            {"spectral_tilt_db": -25.0},
            {"spectral_tilt_db": 25.0},
            {"fade_curve": "cubic"},
            {"seed": -1},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.engine.process_audio("src.wav", "bad.wav", **kwargs)
        self.assertFalse((self.engine.workspace / "bad.wav").exists())

        # Stretching beyond 300s is rejected before writing.
        self.engine.generate_sound("long20.wav", preset="tone", duration=20.0)
        with self.assertRaisesRegex(ValueError, "300 seconds"):
            self.engine.process_audio("long20.wav", "too-long.wav", stretch=16.0)
        self.assertFalse((self.engine.workspace / "too-long.wav").exists())

    def test_long_wav_over_30s_processes_and_analyzes(self):
        # Stretched 40s file exercises the > 30s block spectral filter and Welch analysis path.
        self.engine.generate_sound("ten.wav", preset="tone", duration=10.0, note="A3", level_db=-6)
        stretched = self.engine.process_audio(
            "ten.wav", "forty.wav", stretch=4.0, stretch_window=0.25,
            highpass_hz=60, lowpass_hz=4000, spectral_tilt_db=-3.0,
            fade_in=2.0, fade_out=2.0, fade_curve="exponential", normalize_db=-3.0,
        )
        self.assertAlmostEqual(stretched["duration_seconds"], 40.0, delta=0.05)
        self.assertAlmostEqual(stretched["peak_dbfs"], -3.0, delta=0.1)
        self.assertAlmostEqual(stretched["spectral_centroid_hz"], 220.0, delta=25.0)
        self.assertEqual(stretched["full_scale_samples"], 0)


if __name__ == "__main__":
    unittest.main()
