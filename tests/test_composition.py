from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from antipode.engine import AudioEngine


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.engine = AudioEngine(self.directory.name)
        self.recipe = {"duration": 0.4, "seed": 12, "layers": [
            {"preset": "tone", "start": 0.1, "duration": 0.2, "frequency": 440, "pan": -1}
        ]}

    def test_offsets_pan_peak_and_file_duration(self):
        result = self.engine.render_recipe(self.recipe, "left.wav")
        samples, _ = self.engine._read("left.wav")
        self.assertEqual(samples.shape, (19200, 2))
        self.assertTrue(np.all(samples[:4800] == 0))
        self.assertTrue(np.all(samples[14400:] == 0))
        self.assertTrue(np.all(samples[:, 1] == 0))
        self.assertGreater(np.max(np.abs(samples[:, 0])), 0.7)
        self.assertEqual(result["peak_dbfs"], -3)
        self.assertEqual(result["stereo_balance"], -1.0)
        self.assertEqual(result["full_scale_samples"], 0)

    def test_layer_notes_glides_pan_motion_and_filtering(self):
        moving = {
            "duration": 0.5,
            "layers": [{
                "preset": "tone", "duration": 0.4, "note": "A3", "note_end": "A5",
                "pan": -1, "pan_end": 1, "lowpass_hz": 2000,
            }],
        }
        report = self.engine.render_recipe(moving, "moving.wav")
        samples, rate = self.engine._read("moving.wav")
        active = samples[:19200]
        self.assertAlmostEqual(report["stereo_balance"], 0.0, delta=0.03)
        first_half = active[:len(active) // 2]
        second_half = active[len(active) // 2:]
        self.assertGreater(np.sum(first_half[:, 0] ** 2), np.sum(first_half[:, 1] ** 2) * 3)
        self.assertGreater(np.sum(second_half[:, 1] ** 2), np.sum(second_half[:, 0] ** 2) * 3)
        freqs = np.fft.rfftfreq(len(first_half), 1 / rate)
        early_power = np.sum(np.abs(np.fft.rfft(first_half, axis=0)) ** 2, axis=1)
        late_power = np.sum(np.abs(np.fft.rfft(second_half, axis=0)) ** 2, axis=1)
        early_hz = float(np.sum(freqs * early_power) / np.sum(early_power))
        late_hz = float(np.sum(freqs * late_power) / np.sum(late_power))
        self.assertAlmostEqual(early_hz, 318, delta=15)
        self.assertAlmostEqual(late_hz, 628, delta=15)
        midpoint_window = np.sum(active[9600 - 480:9600 + 480], axis=1)
        mid_freqs = np.fft.rfftfreq(len(midpoint_window), 1 / rate)
        mid_hz = mid_freqs[np.argmax(np.abs(np.fft.rfft(midpoint_window)))]
        self.assertAlmostEqual(mid_hz, 440, delta=30)
        raw_noise = self.engine.render_recipe({"duration": 0.2, "layers": [{"preset": "noise", "duration": 0.2}]}, "raw.wav")
        dark_noise = self.engine.render_recipe(
            {"duration": 0.2, "layers": [{"preset": "noise", "duration": 0.2, "lowpass_hz": 600}]}, "dark.wav"
        )
        self.assertLess(dark_noise["spectral_centroid_hz"], raw_noise["spectral_centroid_hz"] * 0.2)
        balanced = self.engine.render_recipe({
            "duration": 0.4,
            "layers": [
                {"preset": "tone", "duration": 0.4, "frequency": 440, "pan": -1, "level_db": -6},
                {"preset": "drone", "duration": 0.4, "frequency": 55, "highpass_hz": 200, "pan": 1, "level_db": -6},
            ],
        }, "balanced-filter.wav")
        balanced_samples, _ = self.engine._read("balanced-filter.wav")
        self.assertGreater(balanced["spectral_centroid_hz"], 200)
        self.assertAlmostEqual(
            float(np.max(np.abs(balanced_samples[:, 0]))),
            float(np.max(np.abs(balanced_samples[:, 1]))),
            delta=0.05,
        )

    def test_effects_are_deterministic_and_extend_sound_into_tail(self):
        self.recipe["effects"] = {"highpass_hz": 80, "lowpass_hz": 4000, "drive": 2,
                                  "delay_seconds": 0.05, "delay_feedback": 0.5, "delay_mix": 0.3,
                                  "reverb_seconds": 0.3, "reverb_mix": 0.3}
        original = copy.deepcopy(self.recipe)
        first = self.engine.render_recipe(self.recipe, "a.wav")
        second = self.engine.render_recipe(self.recipe, "b.wav")
        self.assertEqual(self.recipe, original)
        self.assertEqual(first["recipe_sha256"], second["recipe_sha256"])
        self.assertEqual((self.engine.workspace / "a.wav").read_bytes(), (self.engine.workspace / "b.wav").read_bytes())
        samples, _ = self.engine._read("a.wav")
        self.assertGreater(np.max(np.abs(samples[14400:-100])), 0.001)
        self.assertGreater(np.max(np.abs(samples[:, 1])), 0.001)
        self.assertTrue(np.all(samples[-1] == 0))

    def test_bad_recipes_are_rejected_before_any_file_is_written(self):
        bad_recipes = [None, {}, {**self.recipe, "url": "https://example.com/sample.wav"},
                       {**self.recipe, "duration": float("nan")}, {**self.recipe, "duration": 31},
                       {**self.recipe, "layers": []}, {**self.recipe, "layers": self.recipe["layers"] * 17},
                       {**self.recipe, "seed": True}, {**self.recipe, "peak_db": 1},
                       {**self.recipe, "effects": {"delay_feedback": 1}},
                       {**self.recipe, "effects": {"reverb_seconds": float("inf")}},
                       {**self.recipe, "effects": {"highpass_hz": 4000, "lowpass_hz": 2000}},
                       {**self.recipe, "effects": {"missing": 1}}]
        for patch in ({"start": 0.3}, {"pan": 2}, {"pan_end": -1.5}, {"frequency": "440"}, {"seed": -1},
                      {"note": "H2"}, {"note": "D#0"}, {"frequency": 440, "note": "A4"},
                      {"frequency_end": 880, "note_end": "A5"},
                      {"preset": "kick", "note_end": "A2"}, {"preset": "noise", "frequency_end": 800},
                      {"preset": "wind", "frequency_end": 800},
                      {"highpass_hz": 3000, "lowpass_hz": 1000}, {"frequency": 55, "highpass_hz": 5000},
                      {"preset": "unknown"}, {"fade_in": 0.2, "fade_out": 0.2}, {"source": "file.wav"}):
            bad_recipes.append({**self.recipe, "layers": [{**self.recipe["layers"][0], **patch}]})
        for recipe in bad_recipes:
            with self.subTest(recipe=recipe), self.assertRaises(ValueError):
                self.engine.render_recipe(recipe, "invalid.wav")
        self.assertEqual(list(self.engine.workspace.iterdir()), [])

    def test_maximum_duration_and_layer_count_remain_bounded(self):
        recipe = {"duration": 30, "layers": [
            {"preset": "tone", "start": index, "duration": 0.02, "frequency": 100 + index * 10}
            for index in range(16)
        ]}
        result = self.engine.render_recipe(recipe, "bounded.wav")
        self.assertEqual(result["frames"], 30 * 48000)
        self.assertEqual(result["layers"], 16)
        self.assertEqual(result["full_scale_samples"], 0)

    def test_example_recipes_match_reference_measurements(self):
        recipes = Path(__file__).resolve().parents[1] / "examples/recipes"
        references = {
            "afterimage": (480000, 474.5, "fffecfb2ecdb37dcffc000fcc0000000"),
            "event-horizon": (480000, 65.5, "fffffbf7cd7d7080020fdc0000000000"),
            "glass-orbit": (384000, 752.2, "f944f54128a102007788000000200000"),
        }
        for name, (frames, centroid, envelope) in references.items():
            with self.subTest(recipe=name):
                recipe = json.loads((recipes / f"{name}.json").read_text())
                result = self.engine.render_recipe(recipe, f"{name}.wav")
                self.assertEqual((result["frames"], result["channels"], result["full_scale_samples"]), (frames, 2, 0))
                self.assertAlmostEqual(result["spectral_centroid_hz"], centroid, delta=0.2)
                samples, _ = self.engine._read(f"{name}.wav")
                # Compare rises and falls in the stereo envelopes. This tolerates
                # one-bit PCM differences between FFT implementations.
                rms = np.sqrt(np.mean(samples.reshape(64, -1, 2) ** 2, axis=1))
                self.assertEqual(np.packbits(np.diff(rms, axis=0) > 0).tobytes().hex(), envelope)

    def test_master_effects_tilt_stretch_and_curved_fades(self):
        base = {
            "duration": 0.4,
            "seed": 19,
            "peak_db": -6,
            "layers": [{"preset": "choir", "duration": 0.4, "note": "D3"}],
        }
        neutral = self.engine.render_recipe(base, "neutral.wav")
        dark = self.engine.render_recipe({**base, "effects": {"spectral_tilt_db": -9.0}}, "dark.wav")
        bright = self.engine.render_recipe({**base, "effects": {"spectral_tilt_db": 9.0}}, "bright.wav")
        self.assertLess(dark["spectral_centroid_hz"], neutral["spectral_centroid_hz"] * 0.85)
        self.assertGreater(bright["spectral_centroid_hz"], neutral["spectral_centroid_hz"] * 1.2)

        stretched_recipe = {
            "duration": 0.5,
            "seed": 42,
            "peak_db": -3,
            "layers": [{"preset": "tone", "duration": 0.5, "note": "A4"}],
            "effects": {
                "stretch": 4.0,
                "stretch_window": 0.2,
                "spectral_tilt_db": -2.0,
                "fade_in": 0.5,
                "fade_out": 0.5,
                "fade_curve": "exponential",
            },
        }
        snapshot = copy.deepcopy(stretched_recipe)
        first = self.engine.render_recipe(stretched_recipe, "stretch-a.wav")
        second = self.engine.render_recipe(stretched_recipe, "stretch-b.wav")
        other_seed = self.engine.render_recipe({**stretched_recipe, "seed": 99}, "stretch-c.wav")
        self.assertEqual(stretched_recipe, snapshot)
        self.assertEqual(first["frames"], 4 * 24000)
        self.assertEqual(first["channels"], 2)
        self.assertAlmostEqual(first["peak_dbfs"], -3.0, delta=0.05)
        self.assertAlmostEqual(first["spectral_centroid_hz"], 440.0, delta=20.0)
        self.assertEqual((self.engine.workspace / "stretch-a.wav").read_bytes(),
                         (self.engine.workspace / "stretch-b.wav").read_bytes())
        self.assertNotEqual((self.engine.workspace / "stretch-a.wav").read_bytes(),
                            (self.engine.workspace / "stretch-c.wav").read_bytes())
        self.assertEqual(second["frames"], other_seed["frames"])

        # Compare linear, cosine, and exponential master fade-ins, plus explicit zero fades.
        tone = {"duration": 1.0, "seed": 3, "peak_db": -6,
                "layers": [{"preset": "tone", "duration": 1.0, "frequency": 220, "fade_in": 0, "fade_out": 0}]}
        for curve in ("linear", "cosine", "exponential"):
            self.engine.render_recipe({**tone, "effects": {"fade_in": 0.5, "fade_out": 0, "fade_curve": curve}}, f"{curve}.wav")
        early = slice(4000, 8000)
        rms = {curve: float(np.sqrt(np.mean(self.engine._read(f"{curve}.wav")[0][early] ** 2)))
               for curve in ("linear", "cosine", "exponential")}
        self.assertLess(rms["exponential"], rms["cosine"])
        self.assertLess(rms["cosine"], rms["linear"])

        default_fade = {**tone}
        no_fade = {**tone, "effects": {"fade_in": 0, "fade_out": 0}}
        self.engine.render_recipe(default_fade, "default-fade.wav")
        self.engine.render_recipe(no_fade, "nofade.wav")
        df_samples, _ = self.engine._read("default-fade.wav")
        nf_samples, _ = self.engine._read("nofade.wav")
        # 50–25 ms before the end sits inside default master fade_out (80 ms) but before voice fade_out (20 ms).
        tail_slice = slice(-2400, -1200)
        self.assertGreater(float(np.sqrt(np.mean(nf_samples[tail_slice] ** 2))), 0.3)
        self.assertLess(float(np.sqrt(np.mean(df_samples[tail_slice] ** 2))), 0.2)

    def test_invalid_master_effects_are_rejected_before_writing(self):
        bad_effects = [
            None, [], {"spectral_tilt_db": -19}, {"spectral_tilt_db": 19},
            {"spectral_tilt_db": float("nan")}, {"spectral_tilt_db": True},
            {"stretch": 0.5}, {"stretch": 33}, {"stretch": True},
            {"stretch_window": 0.01}, {"stretch_window": 2.5},
            {"fade_curve": "cubic"}, {"fade_curve": True}, {"fade_curve": 1},
            {"fade_in": -0.1}, {"fade_out": -0.1}, {"fade_in": True},
            {"fade_in": 0.3, "fade_out": 0.2},  # exceeds 0.4s recipe duration
            {"stretch": 2.0, "fade_in": 0.5, "fade_out": 0.4},  # exceeds 0.8s stretched duration
        ]
        for fx in bad_effects:
            with self.subTest(effects=fx), self.assertRaises(ValueError):
                self.engine.render_recipe({**self.recipe, "effects": fx}, "bad.wav")
        with self.assertRaisesRegex(ValueError, "300 seconds"):
            self.engine.render_recipe(
                {"duration": 20, "layers": [{"preset": "tone", "duration": 0.1}], "effects": {"stretch": 16}},
                "too-long.wav",
            )
        self.assertEqual(list(self.engine.workspace.iterdir()), [])

    def test_save_recipe_sidecar_standalone_family_and_safety(self):
        # Default save_recipe=False writes no sidecar and omits recipe_path.
        plain = self.engine.render_recipe(self.recipe, "plain.wav")
        self.assertNotIn("recipe_path", plain)
        self.assertFalse((self.engine.workspace / "plain.json").exists())

        # Standalone save_recipe=True in a nested folder writes <stem>.json matching Antipode Studio's convention.
        saved = self.engine.render_recipe(self.recipe, "nested/clip.wav", save_recipe=True)
        sidecar = self.engine.workspace / "nested/clip.json"
        self.assertEqual(saved["recipe_path"], str(sidecar))
        self.assertTrue(sidecar.is_file())
        loaded = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(loaded, self.recipe)
        replayed = self.engine.render_recipe(loaded, "nested/replay.wav")
        self.assertEqual(replayed["recipe_sha256"], saved["recipe_sha256"])
        self.assertEqual((self.engine.workspace / "nested/clip.wav").read_bytes(),
                         (self.engine.workspace / "nested/replay.wav").read_bytes())

        # Family member saves the resolved standalone recipe (standalone-compatible, no base/members keys).
        family = {
            "base": {
                "duration": 0.5, "seed": 23, "peak_db": -6,
                "layers": [{"material": "metal", "gesture": "strike", "damping": 0.3, "note": "D5", "duration": 0.2}],
                "effects": {"spectral_tilt_db": -2.0, "stretch": 2.0, "fade_curve": "cosine"},
            },
            "members": {
                "confirm": {"events": [{"layer": 0, "duration": 0.15}, {"layer": 0, "start": 0.12, "note": "A5"}]},
            },
        }
        fam_saved = self.engine.render_recipe(family, "confirm.wav", member="confirm", save_recipe=True)
        fam_sidecar = self.engine.workspace / "confirm.json"
        self.assertEqual(fam_saved["recipe_path"], str(fam_sidecar))
        resolved_disk = json.loads(fam_sidecar.read_text(encoding="utf-8"))
        self.assertNotIn("base", resolved_disk)
        self.assertNotIn("members", resolved_disk)
        self.assertLessEqual(set(resolved_disk), {"duration", "layers", "seed", "peak_db", "effects"})
        fam_replay = self.engine.render_recipe(resolved_disk, "confirm-replay.wav")
        self.assertEqual(fam_replay["recipe_sha256"], fam_saved["recipe_sha256"])
        self.assertEqual(fam_replay["frames"], fam_saved["frames"])
        self.assertEqual((self.engine.workspace / "confirm.wav").read_bytes(),
                         (self.engine.workspace / "confirm-replay.wav").read_bytes())

        # Non-bool save_recipe is rejected before writing.
        for bad_flag in (1, "true", None):
            with self.subTest(save_recipe=bad_flag), self.assertRaises(ValueError):
                self.engine.render_recipe(self.recipe, "bad-flag.wav", save_recipe=bad_flag)
        self.assertFalse((self.engine.workspace / "bad-flag.wav").exists())
        self.assertFalse((self.engine.workspace / "bad-flag.json").exists())

        # Existing sidecar collision rejects without overwriting .json or creating .wav.
        existing_json = self.engine.workspace / "taken.json"
        existing_json.write_text('{"keep": true}\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.engine.render_recipe(self.recipe, "taken.wav", save_recipe=True)
        self.assertEqual(existing_json.read_text(encoding="utf-8"), '{"keep": true}\n')
        self.assertFalse((self.engine.workspace / "taken.wav").exists())

        # Existing WAV collision rejects without creating sidecar or modifying WAV.
        plain_bytes = (self.engine.workspace / "plain.wav").read_bytes()
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.engine.render_recipe(self.recipe, "plain.wav", save_recipe=True)
        self.assertEqual((self.engine.workspace / "plain.wav").read_bytes(), plain_bytes)
        self.assertFalse((self.engine.workspace / "plain.json").exists())

        # Failed WAV write leaves no orphan sidecar.
        with patch.object(self.engine, "_write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.engine.render_recipe(self.recipe, "orphan-check.wav", save_recipe=True)
        self.assertFalse((self.engine.workspace / "orphan-check.json").exists())
        self.assertFalse((self.engine.workspace / "orphan-check.wav").exists())

        # Oversized recipe (> 64 KiB serialized) rejected before writing anything.
        big_points = [[round(i * 0.005, 6), round(-30 + i * 0.4, 3)] for i in range(64)]
        huge_recipe = {
            "duration": 1.0,
            "layers": [
                {
                    "preset": "tone", "duration": 1.0,
                    "automation": {"level_db": big_points, "pan": [[p[0], 0.0] for p in big_points],
                                   "lowpass_hz": [[p[0], 2000.0] for p in big_points]},
                }
                for _ in range(16)
            ],
        }
        with self.assertRaisesRegex(ValueError, "64 KiB"):
            self.engine.render_recipe(huge_recipe, "huge.wav", save_recipe=True)
        self.assertFalse((self.engine.workspace / "huge.json").exists())
        self.assertFalse((self.engine.workspace / "huge.wav").exists())

        # Concurrent save_recipe writers publish once cleanly with no temp leftovers.
        def write_shared(seed):
            try:
                self.engine.render_recipe({**self.recipe, "seed": seed}, "concurrent.wav", save_recipe=True)
                return True
            except ValueError as error:
                self.assertIn("already exists", str(error))
                return False

        with ThreadPoolExecutor(max_workers=2) as executor:
            winners = list(executor.map(write_shared, [10, 20]))
        self.assertEqual(sum(winners), 1)
        self.assertTrue((self.engine.workspace / "concurrent.wav").is_file())
        self.assertTrue((self.engine.workspace / "concurrent.json").is_file())
        self.assertEqual([p for p in self.engine.workspace.glob("*.tmp")], [])

        # Symlink at sidecar path (including dangling symlink) is rejected without creating WAV.
        outside_target = Path(self.directory.name) / "outside-secret.json"
        link_sidecar = self.engine.workspace / "sym.json"
        try:
            link_sidecar.symlink_to(outside_target)
        except (OSError, NotImplementedError):
            self.skipTest("Creating symlinks is unavailable on this host.")
        with self.assertRaisesRegex(ValueError, "Symbolic links"):
            self.engine.render_recipe(self.recipe, "sym.wav", save_recipe=True)
        self.assertFalse((self.engine.workspace / "sym.wav").exists())
        self.assertFalse(outside_target.exists())


if __name__ == "__main__":
    unittest.main()
