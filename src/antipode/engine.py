"""Deterministic audio operations shared by the CLI and MCP server."""

import hashlib
import json
import math
import os
from pathlib import Path
import stat
import tempfile
from typing import Literal
import wave

import numpy as np

from antipode.materials import synthesize_material, validate_material
from antipode.motion import curve_values, swept_lowpass, validate_automation
from antipode.recipes import RECIPE_FIELDS, check_fields, checked_seed, layer_seed, resolve_member
from antipode.stretch import (
    MAX_STRETCH, MAX_TILT_DB, MAX_WINDOW_SECONDS, MIN_STRETCH, MIN_TILT_DB, MIN_WINDOW_SECONDS, paulstretch,
)
from antipode.synthesis import FADE_CURVES, PRESETS, SAMPLE_RATE, effects, fade as _fade, spectral_filter, synthesize

MAX_DURATION = 30
MAX_PROCESS_DURATION = 300
MAX_WAV_BYTES = 64 * 1024 * 1024
MAX_RECIPE_BYTES = 64 * 1024
FadeCurve = Literal["linear", "cosine", "exponential"]
Preset = Literal[
    "tone", "chime", "kick", "noise", "sweep", "drone", "pad", "metal",
    "riser", "pulse", "glass", "wind", "pluck", "bell", "wood", "choir",
]
_NOTES = {"C": -9, "D": -7, "E": -5, "F": -4, "G": -2, "A": 0, "B": 2}


def _bounded(name: str, value: float, minimum: float, maximum: float) -> None:
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be finite and between {minimum} and {maximum}.")


def _note_hz(note: str) -> float:
    if not isinstance(note, str) or not 2 <= len(note) <= 3 or note[0].upper() not in _NOTES or note[-1] not in "012345678":
        raise ValueError("note must be E0–B8 (20–8000 Hz) with optional # or b (for example, A4, F#3, Eb2).")
    semitones = _NOTES[note[0].upper()] + (int(note[-1]) - 4) * 12
    if len(note) == 3:
        if note[1] not in ("#", "b"):
            raise ValueError("note accidental must be # or b.")
        semitones += 1 if note[1] == "#" else -1
    frequency = 440.0 * 2 ** (semitones / 12)
    if not 20 <= frequency <= 8_000:
        raise ValueError("note must be between E0 and B8 (20–8000 Hz).")
    return frequency


def _pitch(source: dict, hz_key: str, note_key: str, default: float | None = None) -> float | None:
    if hz_key in source and note_key in source:
        raise ValueError(f"Specify either {hz_key} or {note_key}, not both.")
    if note_key in source:
        return _note_hz(source[note_key])
    if hz_key in source or default is not None:
        value = source.get(hz_key, default)
        _bounded(hz_key, value, 20, 8_000)
        return value
    return None


def _db(value: float) -> float | None:
    return round(20 * math.log10(value), 3) if value > 0 else None


_LAYER_FIELDS = {
    "preset", "start", "duration", "frequency", "note", "frequency_end", "note_end",
    "level_db", "pan", "pan_end", "fade_in", "fade_out", "fade_curve", "highpass_hz", "lowpass_hz", "seed",
    "material", "gesture", "damping", "automation",
}


def _prepare_layer(layer: dict, index: int, duration: float, seed: int) -> dict:
    check_fields(layer, _LAYER_FIELDS, "layer")
    preset = layer.get("preset")
    if ("material" in layer) == ("preset" in layer):
        raise ValueError("Choose exactly one layer source: preset or material.")
    if "material" in layer:
        source = {"material": layer["material"], "gesture": layer.get("gesture", "strike"),
                  "damping": layer.get("damping", 0.2)}
        validate_material(**source)
    else:
        if "gesture" in layer or "damping" in layer:
            raise ValueError("gesture and damping require a material layer.")
        if not isinstance(preset, str) or preset not in PRESETS:
            raise ValueError(f"Unknown layer preset. Choose from: {', '.join(PRESETS)}.")
        source = {"preset": preset}
    length = layer.get("duration")
    _bounded("layer duration", length, 0.02, duration)
    pan = layer.get("pan", 0)
    values = {
        "start": layer.get("start", 0), "duration": length,
        "frequency": _pitch(layer, "frequency", "note", 220),
        "frequency_end": _pitch(layer, "frequency_end", "note_end"),
        "level_db": layer.get("level_db", -12),
        "pan": pan, "pan_end": layer.get("pan_end", pan),
        "fade_in": layer.get("fade_in", min(0.005, length / 4)),
        "fade_out": layer.get("fade_out", min(0.02, length / 4)),
        "fade_curve": layer.get("fade_curve", "linear"),
        "highpass_hz": layer.get("highpass_hz", 0),
        "lowpass_hz": layer.get("lowpass_hz", 20000),
        "seed": layer_seed(layer, seed, index), **source,
    }
    if values["frequency_end"] is not None:
        if "material" in source:
            raise ValueError("Material resonances use a fixed note or frequency.")
        if preset in ("kick", "noise", "wind"):
            raise ValueError(f"preset '{preset}' does not support frequency_end or note_end.")
    for key, limits in {
        "start": (0, duration), "level_db": (-60, 0),
        "pan": (-1, 1), "pan_end": (-1, 1), "fade_in": (0, length), "fade_out": (0, length),
        "highpass_hz": (0, 10000), "lowpass_hz": (20, 20000),
    }.items():
        _bounded(key, values[key], *limits)
    if values["highpass_hz"] >= values["lowpass_hz"]:
        raise ValueError("highpass_hz must be below lowpass_hz.")
    if not isinstance(values["fade_curve"], str) or values["fade_curve"] not in FADE_CURVES:
        raise ValueError(f"fade_curve must be one of: {', '.join(FADE_CURVES)}.")
    values["automation"] = validate_automation(layer, length)
    layer_frames = round(length * SAMPLE_RATE)
    if round(values["start"] * SAMPLE_RATE) + layer_frames > round(duration * SAMPLE_RATE):
        raise ValueError("Every layer must fit inside the recipe duration.")
    if round(values["fade_in"] * SAMPLE_RATE) + round(values["fade_out"] * SAMPLE_RATE) > layer_frames:
        raise ValueError("Combined layer fades must fit inside the layer duration.")
    return values


def _render_layer(layer: dict) -> np.ndarray:
    """Render a validated layer, with automation measured from its own start."""
    if "material" in layer:
        voice = synthesize_material(layer["material"], layer["gesture"], layer["damping"],
                                    layer["duration"], layer["frequency"], layer["seed"])
    else:
        voice = synthesize(layer["preset"], layer["duration"], layer["frequency"],
                           layer["seed"], layer["frequency_end"])
    automation = layer["automation"]
    static_filter = layer["highpass_hz"] != 0 or layer["lowpass_hz"] != 20000
    if static_filter:
        voice = spectral_filter(voice, layer["highpass_hz"], layer["lowpass_hz"])
    if "lowpass_hz" in automation:
        voice = swept_lowpass(voice, automation["lowpass_hz"])
    if static_filter or "lowpass_hz" in automation:
        voice_peak = float(np.max(np.abs(voice)))
        if voice_peak < 0.01:
            raise ValueError("Layer filter removes almost all signal; adjust highpass_hz or lowpass_hz.")
        voice /= voice_peak
    _fade(voice, SAMPLE_RATE, layer["fade_in"], layer["fade_out"], layer["fade_curve"])
    if "pan" in automation:
        pan = curve_values(automation["pan"], len(voice))
    elif layer["pan"] != layer["pan_end"]:
        pan = np.linspace(layer["pan"], layer["pan_end"], len(voice))
    else:
        pan = layer["pan"]
    angle = (pan + 1) * (np.pi / 4)
    pan_weights = np.stack((np.cos(angle), np.sin(angle)), axis=-1)
    level = layer["level_db"]
    if "level_db" in automation:
        level = curve_values(automation["level_db"], len(voice))[:, None]
    return voice * pan_weights * 10 ** (level / 20)


class AudioEngine:
    def __init__(self, workspace: str | Path):
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)

    def _path(self, name: str) -> Path:
        if not isinstance(name, str) or any(character in name for character in ("\0", "\\", ":")):
            raise ValueError("Use a relative .wav path with forward slashes inside the audio workspace.")
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or relative.suffix.lower() != ".wav":
            raise ValueError("Use a relative .wav path inside the audio workspace.")
        candidate = self.workspace
        for part in relative.parts:
            candidate /= part
            if candidate.is_symlink():
                raise ValueError("Symbolic links are not allowed in audio paths.")
        return candidate

    def _read(self, name: str) -> tuple[np.ndarray, int]:
        source = self._path(name)
        info = source.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_WAV_BYTES:
            raise ValueError("Input must be a regular WAV file no larger than 64 MiB.")
        try:
            with wave.open(str(source), "rb") as wav:
                channels, width, rate, frames, compression, _ = wav.getparams()
                if channels not in (1, 2) or width != 2 or compression != "NONE":
                    raise ValueError("Only uncompressed 16-bit PCM mono/stereo WAV is supported.")
                if not 8_000 <= rate <= SAMPLE_RATE or not 1 <= frames <= rate * MAX_PROCESS_DURATION:
                    raise ValueError("WAV must be nonempty, at most 300 seconds, and 8–48 kHz.")
                raw = wav.readframes(frames)
                if len(raw) != frames * channels * width:
                    raise ValueError("WAV data is truncated.")
        # wave raises RuntimeError when a chunk seeks beyond its RIFF container.
        except (wave.Error, EOFError, RuntimeError) as error:
            raise ValueError(f"Invalid PCM WAV: {str(error) or 'malformed or truncated RIFF chunks'}") from error
        return np.frombuffer(raw, dtype="<i2").reshape(-1, channels).astype(np.float64) / 32768, rate

    def _write(self, name: str, samples: np.ndarray, rate: int) -> dict:
        destination = self._path(name)
        if not np.isfinite(samples).all() or np.max(np.abs(samples)) > 1:
            raise ValueError("Output would clip. Reduce gain or set normalize_db to -1 or lower.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        pcm = np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as file:
                temporary = Path(file.name)
                with wave.open(file, "wb") as wav:
                    wav.setparams((samples.shape[1], 2, rate, len(samples), "NONE", "not compressed"))
                    wav.writeframes(pcm.tobytes())
            # Publish a complete file without replacing another agent's output.
            os.link(temporary, destination)
        except FileExistsError as error:
            raise ValueError(f"{name} already exists. Choose a new output filename.") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return self.analyze_audio(name)

    def _write_sidecar(self, sidecar: Path, payload: bytes) -> None:
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=sidecar.parent, suffix=".tmp", delete=False) as file:
                temporary = Path(file.name)
                file.write(payload)
                file.flush()
            os.link(temporary, sidecar)
        except FileExistsError as error:
            relative = sidecar.relative_to(self.workspace).as_posix()
            raise ValueError(f"{relative} already exists. Choose a new output filename.") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def list_presets(self) -> dict[str, str]:
        """List the 16 local DSP presets. No model, API key, network, or GPU is required."""
        return PRESETS.copy()

    def generate_sound(
        self,
        output: str,
        preset: Preset = "chime",
        duration: float = 1.0,
        frequency: float | None = None,
        level_db: float = -12.0,
        seed: int = 0,
        note: str | None = None,
    ) -> dict[str, object]:
        """Create a 48 kHz mono PCM16 WAV and return its metadata plus a starter editable recipe.

        Output is a new relative workspace .wav path (never overwritten). Duration: 0.02–30 s.
        Pitch: frequency (20–8000 Hz) or note (E0–B8), default 660 Hz; ignored for noise
        (specify frequency or note, not both). level_db: -60 to -1 dBFS peak target.
        seed: 0–4294967295, controls random phases and noise textures. Pass the returned
        recipe dict to render_recipe to add layers, motion, or master effects.
        """
        self._path(output)
        if not isinstance(preset, str) or preset not in PRESETS:
            raise ValueError(f"Unknown preset. Choose from: {', '.join(PRESETS)}.")
        _bounded("duration", duration, 0.02, MAX_DURATION)
        pitch = {key: value for key, value in (("frequency", frequency), ("note", note)) if value is not None}
        resolved_hz = _pitch(pitch, "frequency", "note", 660.0)
        _bounded("level_db", level_db, -60, -1)
        checked_seed(seed)
        samples = synthesize(preset, duration, resolved_hz, seed) * 10 ** (level_db / 20)
        # synthesize already fades the voice. Replaying it must not add two more envelopes.
        layer: dict[str, object] = {"preset": preset, "duration": duration, "fade_in": 0, "fade_out": 0}
        if preset != "noise":
            if note is not None:
                layer["note"] = note
            else:
                layer["frequency"] = resolved_hz
        starter_recipe: dict[str, object] = {
            "duration": duration,
            "seed": seed,
            "peak_db": level_db,
            "layers": [layer],
            "effects": {"fade_in": 0, "fade_out": 0},
        }
        return {**self._write(output, samples, SAMPLE_RATE), "preset": preset, "seed": seed, "recipe": starter_recipe}

    def render_recipe(
        self,
        recipe: dict,
        output: str,
        member: str | None = None,
        save_recipe: bool = False,
    ) -> dict[str, object]:
        """Render a declarative sound-design recipe to a new stereo 48 kHz PCM16 WAV.

        Recipe requires duration (0.02–30 s) and layers (1–16 objects). Optional: seed
        (0–4294967295), peak_db (-60 to -1, default -3), effects object. For a sound family,
        pass {"base": recipe, "members": {name: arrangement}} with member set; optional events
        select base layers by zero-based index, e.g. {"layer": 0, "start": 0.2}.
        Set save_recipe=True to also write the resolved standalone recipe as <stem>.json
        beside the WAV (never overwrites existing files; returns recipe_path).
        Each layer requires duration and either preset or material (metal, wood, glass;
        optional gesture "strike"|"rub", damping 0–1). Layers support optional start,
        frequency (20–8000) or note (E0–B8), frequency_end/note_end (not for kick, noise,
        wind, or materials), level_db (-60 to 0, applied after layer filter re-normalization),
        pan/pan_end (-1 to 1), fade_in/fade_out seconds, fade_curve ("linear"|"cosine"|"exponential"),
        highpass_hz/lowpass_hz, seed, and automation of pan, level_db, or lowpass_hz as
        [seconds, value] pairs relative to the layer starting at 0.
        Effects (applied in order: spectral shaping -> drive -> stereo delay -> reverb ->
        Paulstretch -> master fades -> peak_db normalization): highpass_hz (0–10000, default 0),
        lowpass_hz (20–20000, default 20000), spectral_tilt_db (-18 to 18 dB/decade around 1 kHz,
        default 0), drive (1–12, default 1), delay_seconds (0.01–2, default 0.375),
        delay_feedback (0–0.85, default 0.35), delay_mix (0–1, default 0), reverb_seconds
        (0.1–5, default 1.8), reverb_mix (0–1, default 0), stretch (1–32x Paulstretch, default 1;
        stretched output <= 300 s), stretch_window (0.05–2.0 s, default 0.25), fade_in/fade_out
        (seconds on final rendered duration; defaults fitted to duration, 0 disables),
        fade_curve ("linear"|"cosine"|"exponential", default "linear").
        Duration includes delay/reverb tails before stretch. Unknown fields are rejected.
        Synthesizes original DSP only; never loads recordings, models, or URLs. Existing files are preserved.
        """
        destination = self._path(output)
        if type(save_recipe) is not bool:
            raise ValueError("save_recipe must be a boolean.")
        sidecar = destination.with_suffix(".json")
        if save_recipe and sidecar.is_symlink():
            raise ValueError("Symbolic links are not allowed in recipe sidecar paths.")
        if member is not None:
            recipe = resolve_member(recipe, member)
        elif isinstance(recipe, dict) and "members" in recipe:
            raise ValueError("Choose a member to render from this sound family.")

        check_fields(recipe, RECIPE_FIELDS, "recipe")
        duration = recipe.get("duration")
        _bounded("duration", duration, 0.02, MAX_DURATION)
        seed = checked_seed(recipe.get("seed", 0))
        target = recipe.get("peak_db", -3)
        _bounded("peak_db", target, -60, -1)
        layers = recipe.get("layers")
        if not isinstance(layers, list) or not 1 <= len(layers) <= 16:
            raise ValueError("layers must contain 1–16 layer objects.")
        options = recipe.get("effects", {})
        bounds = {
            "highpass_hz": (0, 10000), "lowpass_hz": (20, 20000),
            "spectral_tilt_db": (MIN_TILT_DB, MAX_TILT_DB), "drive": (1, 12),
            "delay_seconds": (0.01, 2), "delay_feedback": (0, 0.85), "delay_mix": (0, 1),
            "reverb_seconds": (0.1, 5), "reverb_mix": (0, 1),
            "stretch": (MIN_STRETCH, MAX_STRETCH),
            "stretch_window": (MIN_WINDOW_SECONDS, MAX_WINDOW_SECONDS),
            "fade_in": (0, MAX_PROCESS_DURATION), "fade_out": (0, MAX_PROCESS_DURATION),
        }
        check_fields(options, set(bounds) | {"fade_curve"}, "effects")
        for key, value in options.items():
            if key in bounds:
                _bounded(key, value, *bounds[key])
        fade_curve = options.get("fade_curve", "linear")
        if not isinstance(fade_curve, str) or fade_curve not in FADE_CURVES:
            raise ValueError(f"fade_curve must be one of: {', '.join(FADE_CURVES)}.")
        if options.get("highpass_hz", 0) >= options.get("lowpass_hz", 20000):
            raise ValueError("highpass_hz must be below lowpass_hz.")
        frames = round(duration * SAMPLE_RATE)
        stretch = options.get("stretch", 1.0)
        stretch_window = options.get("stretch_window", 0.25)
        output_frames = round(frames * stretch)
        if output_frames > SAMPLE_RATE * MAX_PROCESS_DURATION:
            raise ValueError(f"Stretched recipe must not exceed {MAX_PROCESS_DURATION} seconds.")
        final_duration = output_frames / SAMPLE_RATE
        fade_in = options.get("fade_in", min(0.005, final_duration / 4))
        fade_out = options.get("fade_out", min(0.08, final_duration / 4))
        if round(fade_in * SAMPLE_RATE) + round(fade_out * SAMPLE_RATE) > output_frames:
            raise ValueError("Combined master fades must fit inside the rendered duration.")
        prepared = [_prepare_layer(layer, index, duration, seed) for index, layer in enumerate(layers)]
        sidecar_bytes = None
        if save_recipe:
            sidecar_bytes = (json.dumps(recipe, indent=2, allow_nan=False) + "\n").encode("utf-8")
            if len(sidecar_bytes) > MAX_RECIPE_BYTES:
                raise ValueError("Recipe must not exceed 64 KiB.")
            if sidecar.exists():
                relative = sidecar.relative_to(self.workspace).as_posix()
                raise ValueError(f"{relative} already exists. Choose a new output filename.")
            if destination.exists():
                raise ValueError(f"{output} already exists. Choose a new output filename.")
        mix = np.zeros((frames, 2))
        for layer in prepared:
            stereo = _render_layer(layer)
            start = round(layer["start"] * SAMPLE_RATE)
            mix[start:start + len(stereo)] += stereo
        mix = effects(mix, options, seed)
        if stretch > 1.0:
            mix = paulstretch(mix, SAMPLE_RATE, stretch, stretch_window, seed)
        _fade(mix, SAMPLE_RATE, fade_in, fade_out, fade_curve)
        peak = float(np.max(np.abs(mix)))
        if peak:
            mix *= 10 ** (target / 20) / peak
        digest = hashlib.sha256(json.dumps(recipe, sort_keys=True, allow_nan=False).encode()).hexdigest()
        if save_recipe:
            assert sidecar_bytes is not None
            self._write_sidecar(sidecar, sidecar_bytes)
            try:
                written = self._write(output, mix, SAMPLE_RATE)
            except BaseException:
                sidecar.unlink(missing_ok=True)
                raise
        else:
            written = self._write(output, mix, SAMPLE_RATE)
        report = {**written, "layers": len(layers), "seed": seed, "recipe_sha256": digest}
        if member is not None:
            report["member"] = member
        if save_recipe:
            report["recipe_path"] = str(sidecar)
        return report

    def process_audio(
        self,
        source: str,
        output: str,
        gain_db: float = 0.0,
        fade_in: float = 0.0,
        fade_out: float = 0.0,
        reverse: bool = False,
        normalize_db: float | None = None,
        highpass_hz: float = 0.0,
        lowpass_hz: float = 20000.0,
        stretch: float = 1.0,
        stretch_window: float = 0.25,
        seed: int = 0,
        spectral_tilt_db: float = 0.0,
        fade_curve: FadeCurve = "linear",
    ) -> dict[str, object]:
        """Process an existing workspace PCM16 WAV into a new relative path; keep rate and channels.

        Order: reverse, Paulstretch spectral time-stretch (stretch 1–32, stretch_window
        0.05–2.0 s, seed 0–4294967295; output up to 300 s), spectral shaping (highpass_hz
        0–10000, lowpass_hz 20–20000, spectral_tilt_db -18 to 18 dB/decade around 1 kHz),
        gain (-60 to 24 dB), fades in seconds with fade_curve ("linear", "cosine", or
        "exponential" for slow attacks/releases), optional peak normalization (-60 to -1 dBFS).
        Fades must fit within the stretched audio. Clipping is rejected.
        Source is preserved; output is never overwritten. Silence stays silent.
        """
        self._path(output)
        if type(reverse) is not bool:
            raise ValueError("reverse must be a boolean.")
        _bounded("gain_db", gain_db, -60, 24)
        _bounded("fade_in", fade_in, 0, MAX_PROCESS_DURATION)
        _bounded("fade_out", fade_out, 0, MAX_PROCESS_DURATION)
        _bounded("highpass_hz", highpass_hz, 0, 10000)
        _bounded("lowpass_hz", lowpass_hz, 20, 20000)
        _bounded("stretch", stretch, MIN_STRETCH, MAX_STRETCH)
        _bounded("stretch_window", stretch_window, MIN_WINDOW_SECONDS, MAX_WINDOW_SECONDS)
        _bounded("spectral_tilt_db", spectral_tilt_db, MIN_TILT_DB, MAX_TILT_DB)
        checked_seed(seed)
        if not isinstance(fade_curve, str) or fade_curve not in FADE_CURVES:
            raise ValueError(f"fade_curve must be one of: {', '.join(FADE_CURVES)}.")
        if highpass_hz >= lowpass_hz:
            raise ValueError("highpass_hz must be below lowpass_hz.")
        if normalize_db is not None:
            _bounded("normalize_db", normalize_db, -60, -1)
        samples, rate = self._read(source)
        output_frames = round(len(samples) * stretch)
        if output_frames > rate * MAX_PROCESS_DURATION:
            raise ValueError(f"Stretched audio must not exceed {MAX_PROCESS_DURATION} seconds.")
        if round(fade_in * rate) + round(fade_out * rate) > output_frames:
            raise ValueError("Combined fades must not exceed the audio duration.")
        if reverse:
            samples = samples[::-1].copy()
        if stretch > 1.0:
            samples = paulstretch(samples, rate, stretch, stretch_window, seed)
        if highpass_hz or lowpass_hz != 20000 or spectral_tilt_db:
            samples = spectral_filter(samples, highpass_hz, lowpass_hz, rate, tilt_db=spectral_tilt_db)
        samples *= 10 ** (gain_db / 20)
        _fade(samples, rate, fade_in, fade_out, fade_curve)
        peak = float(np.max(np.abs(samples)))
        if normalize_db is not None and peak > 0:
            samples *= 10 ** (normalize_db / 20) / peak
        return self._write(output, samples, rate)

    def analyze_audio(self, source: str) -> dict[str, object]:
        """Measure a workspace PCM16 WAV: duration, rate, channels, peak/RMS dBFS,
        peak time, AC spectral centroid, stereo balance and full-scale sample count.
        Null dBFS/metrics mean silence. RMS is not LUFS; stereo_balance is RMS ratio.
        """
        samples, rate = self._read(source)
        peak = float(np.max(np.abs(samples)))
        block = len(samples) if len(samples) <= 524_288 else 16_384
        frequencies = np.fft.rfftfreq(block, 1 / rate)
        power = np.zeros_like(frequencies)
        # Split evenly so the last samples have context. Remove DC before zero-padding.
        for chunk in np.array_split(samples, (len(samples) + block - 1) // block):
            spectrum = np.fft.rfft(chunk - chunk.mean(axis=0), n=block, axis=0)
            power += np.sum(np.abs(spectrum) ** 2, axis=1)
        power[0] = 0
        total_power = float(np.sum(power))
        channel_rms = np.sqrt(np.mean(samples**2, axis=0))
        rms_sum = float(np.sum(channel_rms))
        return {
            "path": str(self._path(source)),
            "duration_seconds": len(samples) / rate,
            "sample_rate": rate,
            "channels": samples.shape[1],
            "frames": len(samples),
            "peak_dbfs": _db(peak),
            "rms_dbfs": _db(float(np.sqrt(np.mean(samples**2)))),
            "peak_time_seconds": round(int(np.argmax(np.max(np.abs(samples), axis=1))) / rate, 4) if peak else None,
            "spectral_centroid_hz": round(float(np.sum(frequencies * power) / total_power), 1) if total_power else None,
            "stereo_balance": (
                round(float((channel_rms[1] - channel_rms[0]) / rms_sum), 3)
                if samples.shape[1] == 2 and rms_sum
                else (0.0 if peak else None)
            ),
            "full_scale_samples": int(np.count_nonzero((samples <= -1) | (samples >= 32767 / 32768))),
        }
