"""Deterministic Paulstretch spectral time-stretching for ambient and acoustic stems."""

import math

import numpy as np

MIN_STRETCH = 1.0
MAX_STRETCH = 32.0
MIN_WINDOW_SECONDS = 0.05
MAX_WINDOW_SECONDS = 2.0
MIN_TILT_DB = -18.0
MAX_TILT_DB = 18.0
_BASS_COHERENCE_HZ = 150.0
_BATCH_FRAMES = 64


def paulstretch(
    samples: np.ndarray,
    rate: int,
    stretch: float,
    window_seconds: float = 0.25,
    seed: int = 0,
) -> np.ndarray:
    """Stretch mono or stereo audio by randomizing FFT phases across overlapping windows.

    Preserves sample rate, channel count, and silence. For stereo inputs, phases below
    150 Hz remain shared across channels so low-end weight stays mono-coherent while
    mid and upper partials bloom into a wide stereo halo.
    """
    frames, channels = samples.shape
    target = max(1, round(frames * stretch))
    if stretch == 1.0:
        return samples.copy()
    in_peak = float(np.max(np.abs(samples)))
    if in_peak == 0.0:
        return np.zeros((target, channels), dtype=np.float64)

    win = max(16, round(window_seconds * rate))
    if win % 2:
        win += 1
    half = win // 2

    # Classic Paulstretch smooth window: (1 - t^2)^1.25 over [-1, 1].
    positions = np.linspace(-1.0, 1.0, win, dtype=np.float64)
    window = np.power(np.maximum(0.0, 1.0 - positions * positions), 1.25)
    window_sq = window * window

    # Shift output buffer by half a window so frame 0 centers on input sample 0
    # and every output sample in [half : half + target] receives full 50% overlap.
    num_frames = math.ceil((target + half) / half) + 1
    out_len = (num_frames - 1) * half + win
    output = np.zeros((out_len, channels), dtype=np.float64)
    norm_sq = np.zeros(out_len, dtype=np.float64)

    padded = np.pad(samples, ((half, half + win), (0, 0)), mode="constant")
    freqs = np.fft.rfftfreq(win, 1.0 / rate)
    bass_bins = freqs < _BASS_COHERENCE_HZ
    n_bins = len(freqs)
    rng = np.random.default_rng(seed)

    max_center = frames - 1
    for start_idx in range(0, num_frames, _BATCH_FRAMES):
        end_idx = min(num_frames, start_idx + _BATCH_FRAMES)
        batch = end_idx - start_idx
        block = np.empty((batch, win, channels), dtype=np.float64)
        for offset, frame_index in enumerate(range(start_idx, end_idx)):
            in_center = min(max_center, round((frame_index * half) / stretch))
            block[offset] = padded[in_center:in_center + win] * window[:, None]

        magnitudes = np.abs(np.fft.rfft(block, axis=1))
        phases = rng.uniform(0.0, 2.0 * np.pi, size=(batch, n_bins, channels))
        if channels == 2:
            phases[:, bass_bins, 1] = phases[:, bass_bins, 0]
        phases[:, 0, :] = 0.0
        phases[:, -1, :] = 0.0

        synthesized = np.fft.irfft(magnitudes * np.exp(1j * phases), n=win, axis=1)
        synthesized *= window[None, :, None]
        for offset, frame_index in enumerate(range(start_idx, end_idx)):
            out_pos = frame_index * half
            output[out_pos:out_pos + win] += synthesized[offset]
            norm_sq[out_pos:out_pos + win] += window_sq

    result = output[half:half + target] / np.sqrt(np.maximum(norm_sq[half:half + target], 1e-12))[:, None]

    # Match source loudness without pushing peaks above the source's peak headroom.
    in_rms = float(np.sqrt(np.mean(samples * samples)))
    out_rms = float(np.sqrt(np.mean(result * result)))
    out_peak = float(np.max(np.abs(result)))
    if out_rms > 0.0 and out_peak > 0.0:
        scale = in_rms / out_rms
        if out_peak * scale > in_peak:
            scale = in_peak / out_peak
        result *= scale
    return result
