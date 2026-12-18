import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class CliTests(unittest.TestCase):
    def test_generate_process_render_and_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "audio with spaces"
            command = [sys.executable, "-m", "antipode.cli", "--workspace", str(workspace)]

            def run(*args):
                return subprocess.run(command + list(args), text=True, capture_output=True, timeout=20)

            generated = run("generate", "chime.wav", "--duration", "0.1")
            self.assertEqual(generated.returncode, 0, generated.stderr)
            generated_data = json.loads(generated.stdout)
            self.assertEqual(generated_data["frames"], 4800)
            self.assertIn("recipe", generated_data)
            self.assertEqual(generated_data["recipe"]["layers"][0]["preset"], "chime")
            processed = run("process", "chime.wav", "quiet.wav", "--gain-db", "-6")
            self.assertEqual(processed.returncode, 0, processed.stderr)
            self.assertAlmostEqual(json.loads(processed.stdout)["peak_dbfs"], -18, delta=0.02)
            by_note = run("generate", "note.wav", "--preset", "tone", "--duration", "0.2", "--note", "A4")
            self.assertEqual(by_note.returncode, 0, by_note.stderr)
            self.assertAlmostEqual(json.loads(by_note.stdout)["spectral_centroid_hz"], 440.0, delta=2.0)
            both_pitch = run("generate", "both.wav", "--frequency", "440", "--note", "A4")
            self.assertEqual(both_pitch.returncode, 1)
            self.assertIn("not both", both_pitch.stderr)
            noise = run("generate", "noise.wav", "--preset", "noise", "--duration", "0.2")
            filtered_noise = run("process", "noise.wav", "dark-noise.wav", "--lowpass-hz", "800")
            self.assertEqual(filtered_noise.returncode, 0, filtered_noise.stderr)
            self.assertLess(
                json.loads(filtered_noise.stdout)["spectral_centroid_hz"],
                json.loads(noise.stdout)["spectral_centroid_hz"] * 0.25,
            )
            stretched = run(
                "process", "note.wav", "halo.wav",
                "--stretch", "4", "--stretch-window", "0.2", "--seed", "7",
                "--spectral-tilt-db", "-3", "--fade-in", "0.2", "--fade-curve", "exponential",
                "--normalize-db", "-3",
            )
            self.assertEqual(stretched.returncode, 0, stretched.stderr)
            self.assertEqual(json.loads(stretched.stdout)["frames"], 4 * 9600)
            duplicate = run("generate", "chime.wav")
            self.assertEqual(duplicate.returncode, 1)
            self.assertEqual(duplicate.stdout, "")
            self.assertIn("already exists", duplicate.stderr)
            self.assertNotIn("Traceback", duplicate.stderr)

            recipe = Path(directory) / "recipe.json"
            recipe.write_text(json.dumps({"duration": 0.2, "layers": [{"preset": "tone", "duration": 0.1}]}))
            rendered = run("render", str(recipe), "layered.wav", "--save-recipe")
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            rendered_data = json.loads(rendered.stdout)
            self.assertEqual(rendered_data["channels"], 2)
            self.assertEqual(rendered_data["recipe_path"], str((workspace / "layered.json").resolve()))
            self.assertEqual(json.loads((workspace / "layered.json").read_text(encoding="utf-8")),
                             {"duration": 0.2, "layers": [{"preset": "tone", "duration": 0.1}]})
            family = Path(__file__).resolve().parents[1] / "examples/recipes/signal-box.family.json"
            selected = run("render", str(family), "confirmed.wav", "--member", "confirm", "--save-recipe")
            self.assertEqual(selected.returncode, 0, selected.stderr)
            selected_data = json.loads(selected.stdout)
            self.assertEqual(selected_data["member"], "confirm")
            self.assertTrue((workspace / "confirmed.json").is_file())
            self.assertNotIn("members", json.loads((workspace / "confirmed.json").read_text(encoding="utf-8")))
            missing = run("render", str(family), "unspecified.wav")
            self.assertIn("Choose a member", missing.stderr)
            self.assertFalse((workspace / "unspecified.wav").exists())
            recipe.write_text("{broken")
            invalid = run("render", str(recipe), "invalid.wav")
            self.assertEqual(invalid.returncode, 1)
            self.assertFalse((workspace / "invalid.wav").exists())


if __name__ == "__main__":
    unittest.main()
