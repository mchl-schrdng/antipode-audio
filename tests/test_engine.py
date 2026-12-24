from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import struct
import tempfile
import unittest
import wave

import numpy as np

from antipode.engine import AudioEngine, PRESETS


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.engine = AudioEngine(self.root / "audio")

    def test_every_preset_produces_finite_faded_audio_at_requested_peak(self):
        self.assertEqual(len(PRESETS), 16)
        for preset in PRESETS:
            with self.subTest(preset=preset):
                result = self.engine.generate_sound(f"{preset}.wav", preset=preset, duration=0.1)
                samples, rate = self.engine._read(f"{preset}.wav")
                self.assertEqual(samples.shape, (4800, 1))
                self.assertEqual(rate, 48000)
                self.assertTrue(np.isfinite(samples).all())
                self.assertEqual(samples[0, 0], 0)
                self.assertEqual(samples[-1, 0], 0)
                self.assertAlmostEqual(result["peak_dbfs"], -12, places=2)
                self.assertEqual(result["full_scale_samples"], 0)

    def test_tone_frequency_and_seeded_noise_are_reproducible(self):
        report = self.engine.generate_sound("tone.wav", preset="tone", duration=1, frequency=440)
        by_note = self.engine.generate_sound("note-a4.wav", preset="tone", duration=1, note="A4")
        self.assertEqual((self.engine.workspace / "tone.wav").read_bytes(), (self.engine.workspace / "note-a4.wav").read_bytes())
        self.assertEqual(by_note["spectral_centroid_hz"], report["spectral_centroid_hz"])
        self.assertAlmostEqual(report["spectral_centroid_hz"], 440.0, delta=0.5)
        self.assertEqual(report["stereo_balance"], 0.0)
        self.assertGreater(report["peak_time_seconds"], 0)
        self.engine.generate_sound("note-fsharp3.wav", preset="tone", duration=1, note="F#3")
        samples, rate = self.engine._read("tone.wav")
        frequency = np.fft.rfftfreq(len(samples), 1 / rate)[np.argmax(np.abs(np.fft.rfft(samples[:, 0])))]
        self.assertEqual(frequency, 440)
        fsharp_samples, _ = self.engine._read("note-fsharp3.wav")
        fsharp_hz = np.fft.rfftfreq(len(fsharp_samples), 1 / rate)[np.argmax(np.abs(np.fft.rfft(fsharp_samples[:, 0])))]
        self.assertEqual(fsharp_hz, 185)
        for name, seed in (("a", 42), ("b", 42), ("c", 43)):
            self.engine.generate_sound(name + ".wav", preset="noise", duration=0.02, seed=seed)
        self.assertEqual((self.engine.workspace / "a.wav").read_bytes(), (self.engine.workspace / "b.wav").read_bytes())
        self.assertNotEqual((self.engine.workspace / "a.wav").read_bytes(), (self.engine.workspace / "c.wav").read_bytes())

    def test_invalid_generation_creates_no_files(self):
        for options in ({"duration": float("nan")}, {"frequency": float("inf")}, {"duration": 31},
                        {"seed": True}, {"seed": -1}, {"level_db": 0}, {"preset": "missing"},
                        {"note": "H4"}, {"note": "C0"}, {"note": "D#0"}, {"note": "C9"}, {"note": "A$4"}, {"note": 440},
                        {"frequency": 440, "note": "A4"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.engine.generate_sound("bad.wav", **options)
        self.assertEqual(list(self.engine.workspace.iterdir()), [])

    def test_paths_and_symlinks_do_not_escape_workspace(self):
        for name in ("../outside.wav", str(self.root / "outside.wav"), "sound.mp3", "bad\0.wav"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.engine.generate_sound(name)
        outside = self.root / "outside"
        outside.mkdir()
        try:
            (self.engine.workspace / "link").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Creating symlinks is unavailable on this host.")
        with self.assertRaises(ValueError):
            self.engine.generate_sound("link/escape.wav")
        self.assertEqual(list(outside.iterdir()), [])

    def test_windows_drive_paths_and_alternate_streams_are_rejected_on_every_host(self):
        for name in ("C:outside.wav", "D:outside.wav", "C:/outside.wav", "sample.wav:stream.wav",
                     "folder:stream/sound.wav", r"\outside.wav", r"\\server\share\outside.wav",
                     r"..\outside.wav", r"folder\sound.wav"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.engine.generate_sound(name)
        self.assertEqual(list(self.engine.workspace.iterdir()), [])
        self.engine.generate_sound("nested/sound.wav", duration=0.02)
        self.assertTrue((self.engine.workspace / "nested/sound.wav").is_file())

    def test_concurrent_writers_publish_once_without_replacing_output(self):
        def generate(seed):
            try:
                self.engine.generate_sound("shared.wav", preset="noise", duration=0.1, seed=seed)
                return True
            except ValueError as error:
                self.assertIn("already exists", str(error))
                return False

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(generate, [1, 2]))
        self.assertEqual(sum(results), 1)
        self.assertEqual(self.engine.analyze_audio("shared.wav")["frames"], 4800)
        self.assertEqual([file.name for file in self.engine.workspace.iterdir()], ["shared.wav"])

    def test_processing_preserves_source_and_handles_silence(self):
        original = np.array([[1000, -2000], [3000, -4000], [5000, -6000]], dtype="<i2")
        source = self.engine.workspace / "stereo.wav"
        with wave.open(str(source), "wb") as wav:
            wav.setparams((2, 2, 44100, 3, "NONE", "not compressed"))
            wav.writeframes(original.tobytes())
        before = source.read_bytes()
        self.engine.process_audio("stereo.wav", "reverse.wav", reverse=True)
        samples, rate = self.engine._read("reverse.wav")
        np.testing.assert_array_equal(samples * 32768, original[::-1])
        self.assertEqual(rate, 44100)
        self.assertEqual(source.read_bytes(), before)
        with self.assertRaises(ValueError):
            self.engine.process_audio("stereo.wav", "stereo.wav")
        with self.assertRaises(ValueError):
            self.engine.process_audio("stereo.wav", "clipped.wav", gain_db=24)
        self.assertFalse((self.engine.workspace / "clipped.wav").exists())
        with wave.open(str(self.engine.workspace / "silent.wav"), "wb") as wav:
            wav.setparams((1, 2, 48000, 480, "NONE", "not compressed"))
            wav.writeframes(bytes(960))
        report = self.engine.process_audio("silent.wav", "silent-normalized.wav", normalize_db=-1)
        self.assertIsNone(report["rms_dbfs"])
        self.assertIsNone(report["peak_dbfs"])
        self.assertIsNone(report["peak_time_seconds"])
        self.assertIsNone(report["spectral_centroid_hz"])
        self.assertIsNone(report["stereo_balance"])
        self.engine.generate_sound("bright-noise.wav", preset="noise", duration=0.2, seed=7)
        unfiltered = self.engine.analyze_audio("bright-noise.wav")
        filtered = self.engine.process_audio("bright-noise.wav", "dark-noise.wav", lowpass_hz=800, normalize_db=-6)
        self.assertLess(filtered["spectral_centroid_hz"], unfiltered["spectral_centroid_hz"] * 0.25)
        rate_22k = 22050
        time_22k = np.arange(rate_22k // 5) / rate_22k
        dc_and_high = 0.2 + 0.3 * np.sin(2 * np.pi * 440 * time_22k) + 0.3 * np.sin(2 * np.pi * 6000 * time_22k)
        pcm_22k = np.rint(dc_and_high * 32768).astype("<i2")
        with wave.open(str(self.engine.workspace / "22k.wav"), "wb") as wav:
            wav.setparams((1, 2, rate_22k, len(pcm_22k), "NONE", "not compressed"))
            wav.writeframes(pcm_22k.tobytes())
        lowpassed_22k = self.engine.process_audio("22k.wav", "22k-lp.wav", lowpass_hz=1200)
        self.assertEqual(lowpassed_22k["sample_rate"], rate_22k)
        self.assertAlmostEqual(lowpassed_22k["spectral_centroid_hz"], 440.0, delta=15)
        with self.assertRaises(ValueError):
            self.engine.process_audio("bright-noise.wav", "bad-filter.wav", highpass_hz=2000, lowpass_hz=1000)
        for bad_reverse in (1, "yes", None):
            with self.subTest(reverse=bad_reverse), self.assertRaises(ValueError):
                self.engine.process_audio("bright-noise.wav", "bad-reverse.wav", reverse=bad_reverse)
        self.assertFalse((self.engine.workspace / "bad-reverse.wav").exists())

    def test_analysis_includes_the_last_partial_block_without_counting_dc(self):
        recipe = {"duration": 11, "layers": [
            {"preset": "tone", "frequency": 1000, "start": 10.94, "duration": 0.06}
        ]}
        report = self.engine.render_recipe(recipe, "tail.wav")
        self.assertAlmostEqual(report["spectral_centroid_hz"], 1000, delta=5)
        dc = np.full((528000, 1), 0.25)
        report = self.engine._write("dc.wav", dc, 48000)
        self.assertIsNone(report["spectral_centroid_hz"])

    def test_starter_recipes_reproduce_the_generated_pcm_in_both_channels(self):
        for preset in PRESETS:
            with self.subTest(preset=preset):
                name = f"{preset}.wav"
                starter = self.engine.generate_sound(name, preset=preset, duration=0.1, seed=17)
                self.engine.render_recipe(starter["recipe"], f"copy-{name}")
                mono, _ = self.engine._read(name)
                stereo, _ = self.engine._read(f"copy-{name}")
                np.testing.assert_array_equal(stereo, np.repeat(mono, 2, axis=1))

    def test_generate_sound_returns_editable_starter_recipe(self):
        default_report = self.engine.generate_sound("chime.wav", duration=0.2)
        self.assertEqual(default_report["recipe"], {
            "duration": 0.2,
            "seed": 0,
            "peak_db": -12.0,
            "layers": [{"preset": "chime", "duration": 0.2, "frequency": 660.0, "fade_in": 0, "fade_out": 0}],
            "effects": {"fade_in": 0, "fade_out": 0},
        })
        by_note = self.engine.generate_sound("note.wav", preset="tone", duration=0.25, note="A4", level_db=-9, seed=17)
        self.assertEqual(by_note["recipe"], {
            "duration": 0.25,
            "seed": 17,
            "peak_db": -9,
            "layers": [{"preset": "tone", "duration": 0.25, "note": "A4", "fade_in": 0, "fade_out": 0}],
            "effects": {"fade_in": 0, "fade_out": 0},
        })
        noise = self.engine.generate_sound("noise.wav", preset="noise", duration=0.2, frequency=500, seed=5)
        self.assertEqual(noise["recipe"], {
            "duration": 0.2,
            "seed": 5,
            "peak_db": -12.0,
            "layers": [{"preset": "noise", "duration": 0.2, "fade_in": 0, "fade_out": 0}],
            "effects": {"fade_in": 0, "fade_out": 0},
        })
        # Every starter recipe renders directly via render_recipe and can be iterated on.
        for name, report in (("chime-r.wav", default_report), ("note-r.wav", by_note), ("noise-r.wav", noise)):
            rendered = self.engine.render_recipe(report["recipe"], name)
            self.assertEqual(rendered["frames"], report["frames"])
            self.assertEqual(rendered["channels"], 2)
            self.assertAlmostEqual(rendered["peak_dbfs"], report["recipe"]["peak_db"], delta=0.05)
        expanded = {
            **by_note["recipe"],
            "layers": [
                *by_note["recipe"]["layers"],
                {"preset": "glass", "duration": 0.2, "note": "E5", "level_db": -18, "pan": 0.6},
            ],
            "effects": {"spectral_tilt_db": -3.0, "reverb_mix": 0.2, "reverb_seconds": 0.4},
        }
        evolved = self.engine.render_recipe(expanded, "note-evolved.wav")
        self.assertEqual(evolved["layers"], 2)
        self.assertEqual(evolved["full_scale_samples"], 0)

    def test_truncated_and_unsupported_wav_are_rejected(self):
        self.engine.generate_sound("cut.wav", duration=0.02)
        source = self.engine.workspace / "cut.wav"
        source.write_bytes(source.read_bytes()[:-3])
        with self.assertRaisesRegex(ValueError, "truncated"):
            self.engine.analyze_audio("cut.wav")
        source.write_bytes(b"not a wave")
        with self.assertRaisesRegex(ValueError, "Invalid PCM WAV"):
            self.engine.analyze_audio("cut.wav")

    def test_malformed_riff_chunks_are_reported_as_format_errors(self):
        source = self.engine.workspace / "corrupt.wav"
        corrupt_files = (
            b"RIFF" + struct.pack("<I", 12) + b"WAVEJUNK" + struct.pack("<I", 0xFFFFFFFF),
            b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + struct.pack("<I", 16) + b"\x01\x00",
            b"RIFF" + struct.pack("<I", 12) + b"WAVEdata" + struct.pack("<I", 0),
        )
        for blob in corrupt_files:
            with self.subTest(blob=blob):
                source.write_bytes(blob)
                with self.assertRaisesRegex(ValueError, "Invalid PCM WAV"):
                    self.engine.analyze_audio("corrupt.wav")
        self.engine.generate_sound("valid.wav", duration=0.02)
        original = (self.engine.workspace / "valid.wav").read_bytes()
        extra_chunk = b"JUNK" + struct.pack("<I", 4) + b"test"
        source.write_bytes(b"RIFF" + struct.pack("<I", len(original) - 8 + len(extra_chunk))
                           + b"WAVE" + extra_chunk + original[12:])
        self.assertEqual(self.engine.analyze_audio("corrupt.wav")["frames"], 960)


if __name__ == "__main__":
    unittest.main()
