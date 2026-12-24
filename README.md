<p align="center">
  <img src="assets/brand/github-cover.svg" alt="Antipode — sound, on the other side of words" width="100%">
</p>

<h3 align="center">Local MCP sound creation with editable JSON recipes.</h3>

<p align="center">
  A local MCP instrument inside your agent. Deterministic procedural DSP and editable JSON recipes on your disk.<br>
  <strong>Zero sample libraries · Zero model weights · 100% local</strong>
</p>

<p align="center">
  <a href="https://github.com/mchl-schrdng/antipode-audio/actions/workflows/check.yml"><img src="https://github.com/mchl-schrdng/antipode-audio/actions/workflows/check.yml/badge.svg?branch=main" alt="CI — Linux, macOS & Windows"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-0f172a?style=flat-square" alt="Apache-2.0 License"></a>
  <a href="examples/LICENSE"><img src="https://img.shields.io/badge/recipes-CC0--1.0-0f172a?style=flat-square" alt="CC0-1.0 Recipes"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%20%7C%203.12-2563eb?style=flat-square" alt="Python 3.11 | 3.12"></a>
  <a href="https://antipode.quest"><img src="https://img.shields.io/badge/listening%20room-antipode.quest-10b981?style=flat-square" alt="Listening Room"></a>
</p>

<p align="center">
  <a href="https://antipode.quest">Listening Room</a> ·
  <a href="#quick-install">Quick Install</a> ·
  <a href="#the-instrument">The Instrument</a> ·
  <a href="#cli-usage">CLI</a> ·
  <a href="docs/integrations.md">Agent Setup</a> ·
  <a href="docs/rights.md">Rights & Provenance</a>
</p>

---

Describe a texture, a UI gesture, or a cinematic atmosphere. Your coding agent produces sounds through a local MCP server (`antipode-mcp`), iterates on them through an editable declarative JSON recipe, synthesizes 48 kHz PCM16 WAVs locally, and checks each revision with sample-level audio analysis.

> *"A low, slowly breathing A1 drone. Brittle glass gliding from A4 to E5 while panning left to right. A distant metallic impact dissolving into dark stereo reverb. Ten seconds."*

```text
Your brief ──► Coding Agent (LLM) ──► Local MCP (antipode-mcp) ──► Editable JSON Recipe ──► 48 kHz WAV + Measurements
                       ▲                                                                                │
                       └───────────────────────────── iterative refinement ─────────────────────────────┘
```

---

## Create your first sound

Ask your agent for a sound, for example “a low pulse with a metallic attack that decays over half a second.” It produces a sound via MCP, keeps the parameters in an editable JSON recipe, and refines it on request. To try the command line, install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run the following in a new project directory.

```sh
git clone --depth 1 https://github.com/mchl-schrdng/antipode-audio.git
cd antipode-audio
uv run --locked antipode --workspace ./audio render examples/recipes/glass-orbit.json my-first-sound.wav --save-recipe
```

Open `./audio/my-first-sound.wav` to listen, and inspect `./audio/my-first-sound.json`. Change a layer's pitch, envelope, stereo motion, or master effects in the JSON, then render to a new output filename.

| Recipe | Sound |
| --- | --- |
| [Event Horizon](examples/recipes/event-horizon.json) | A 55 Hz sub-drone with detuned pads and metallic decay |
| [Glass Orbit](examples/recipes/glass-orbit.json) | Inharmonic glass resonances moving across the stereo field |
| [Afterimage](examples/recipes/afterimage.json) | A filtered riser ending in a sub impact |
| [Signal Box](examples/recipes/signal-box.family.json) | Three cues from one shared timbre. Select `open`, `confirm` or `alert` when rendering |

---

## Quick Install

Install **[uv](https://docs.astral.sh/uv/getting-started/installation/)** once and keep it on your `PATH`. Antipode prepares Python and its locked dependencies (`numpy`, `mcp`) automatically on first launch and runs 100% offline afterward.

### Claude Code

```sh
claude plugin install antipode --marketplace mchl-schrdng/antipode-audio
```

Or run `/plugin install antipode --marketplace mchl-schrdng/antipode-audio` inside a Claude Code session.

### Codex

```sh
codex plugin marketplace add mchl-schrdng/antipode-audio
codex plugin add antipode@antipode-local
```

### Gemini CLI

```sh
gemini extensions install https://github.com/mchl-schrdng/antipode-audio
```

### Antigravity & OpenCode

See the **[Agent Integration Guide](docs/integrations.md)** for native Antigravity bundles and OpenCode project configuration.

---

## The Instrument

### 1. MCP Tools

Antipode runs as a local `stdio` process (`antipode-mcp`) with no daemon, API key, or network activity. All outputs (`.wav` renders and optional `<stem>.json` recipe sidecars) are written atomically to the workspace (`~/.antipode/audio` by default) and existing files are never overwritten.

| Tool | Role |
| :--- | :--- |
| `list_presets` | Discover the 16 built-in procedural synthesis voices |
| `generate_sound` | Render a single mono voice by frequency (`20–8000 Hz`) or scientific pitch (`E0–B8`) and return an equivalent starter editable `recipe` JSON |
| `render_recipe` | Mix up to 16 preset or material layers, automate controls, render a sound family `member`, apply declarative master shaping (`highpass_hz`/`lowpass_hz`, `spectral_tilt_db`, `drive`, stereo `delay`, `reverb`, Paulstretch `stretch`/`stretch_window` up to `300 s`, curved master fades), and optionally save the resolved `<stem>.json` recipe (`save_recipe=True`) |
| `process_audio` | Post-process an existing workspace WAV with reversal, Paulstretch (`1–32×`), filtering and spectral tilt (`−18` to `+18 dB/decade`), gain, curved fades (`linear`, `cosine`, `exponential`), and peak normalization (up to `300 s`) |
| `analyze_audio` | Measure peak/RMS dBFS, transient peak time, AC spectral centroid (Hz), stereo balance, and clipping |

### 2. Sixteen Procedural Voices (4 × 4 Matrix)

| Family | Preset | Synthesis Topology | Suggested Range |
| :--- | :--- | :--- | :--- |
| **Foundations & Pads** | `tone` | Pure sine oscillator for sub reinforcement and clean UI cues | `40–2000 Hz` (`E1–B6`) |
| | `drone` | Slowly beating subharmonics, detuned overtones and gentle FM | `55–110 Hz` (`A1–A2`) |
| | `pad` | Eight detuned harmonic pairs with slow spectral bloom | `110–440 Hz` (`A2–A4`) |
| | `choir` | Breathing vocal-formant harmonic ensemble with gentle `5.2 Hz` vibrato | `110–520 Hz` (`A2–C5`) |
| **Melodic & Resonant** | `pluck` | Plucked harmonic string with fast high-partial damping | `110–880 Hz` (`A2–A5`) |
| | `chime` | Three exponentially decaying harmonic partials | `220–2000 Hz` (`A3–B6`) |
| | `bell` | FM struck bell with decaying spectral brightness and warm hum | `220–1200 Hz` (`A3–D6`) |
| | `glass` | Delicate inharmonic glass partials with a long decaying shimmer | `440–1200 Hz` (`A4–D6`) |
| **Impacts & Rhythm** | `kick` | Pitch-dropping sine transient falling to a quarter of its start frequency | `120–220 Hz` (`B2–A3`) |
| | `wood` | Hollow woody modal strike (`1 : 2.57 : 4.64`) for organic percussion & UI clicks | `150–900 Hz` (`D3–A5`) |
| | `metal` | Six inharmonic struck resonators with a crisp noise burst attack | `90–500 Hz` (`F#2–B4`) |
| | `pulse` | Warm breathing harmonic pulses modulated at `2.5 Hz` | `55–220 Hz` (`A1–A3`) |
| **Motion & Air** | `sweep` | Rising or gliding tonal sweep | `110–1760 Hz` (`A2–A6`) |
| | `riser` | Cubic accelerating tonal sweep through filtered air | `220–2000 Hz` (`A3–B6`) |
| | `wind` | Slowly swelling dark filtered noise shaped around the target frequency | `100–800 Hz` (`G2–G5`) |
| | `noise` | Deterministic seeded white noise source | Seeded (`0–2³²−1`) |

### 3. Declarative Sound Recipes

Every sound stays modifiable as plain JSON. `generate_sound` returns a starter recipe you can edit immediately, and `render_recipe(..., save_recipe=True)` saves `<stem>.json` alongside `<stem>.wav` so you or your agent can adjust any layer, automation curve, or master effect cleanly without starting over.

Ask for “the same plate struck, rubbed, then struck while held.” A material layer models the resonances of metal, glass or wood. Keep its pitch, switch its contact gesture, then increase `damping` to hear the ringing die away sooner.

For “open the filter, snap it shut, then bring it back in three waves,” give the layer a curve of cutoff frequencies over time. Each point can be edited independently. For a set of related cues, keep their sound in one base recipe and write a different sequence of events for each member. [Recipe format and examples](skills/antipode/references/recipes.md)

The following recipe combines two preset layers with pitch and pan movement, spectral tilt, delay, reverb, and an exponential master fade curve.

```json
{
  "duration": 8,
  "seed": 73,
  "peak_db": -3,
  "layers": [
    {
      "preset": "drone",
      "duration": 7.2,
      "note": "A1",
      "level_db": -6,
      "lowpass_hz": 900,
      "fade_in": 1.2,
      "fade_out": 2.0
    },
    {
      "preset": "glass",
      "start": 1.5,
      "duration": 4.5,
      "note": "A4",
      "note_end": "E5",
      "level_db": -14,
      "pan": -0.7,
      "pan_end": 0.7,
      "fade_in": 0.05,
      "fade_out": 1.8
    }
  ],
  "effects": {
    "highpass_hz": 30,
    "lowpass_hz": 8000,
    "spectral_tilt_db": -2,
    "drive": 1.2,
    "delay_seconds": 0.375,
    "delay_feedback": 0.35,
    "delay_mix": 0.15,
    "reverb_seconds": 2.4,
    "reverb_mix": 0.35,
    "fade_curve": "exponential"
  }
}
```

---

## CLI Usage

```sh
git clone https://github.com/mchl-schrdng/antipode-audio.git
cd antipode-audio

# Generate a single voice by scientific pitch or frequency (also prints a starter recipe JSON)
uv run --locked antipode --workspace ./my-sounds generate ui-chime.wav --preset glass --note A4 --duration 1.5

# Render a multi-layer stereo recipe and save an editable <stem>.json sidecar
uv run --locked antipode --workspace ./my-sounds render examples/recipes/event-horizon.json event-horizon.wav --save-recipe

# Render the confirmation cue from a shared sound family and save its resolved standalone recipe
uv run --locked antipode --workspace ./my-sounds render examples/recipes/signal-box.family.json confirm.wav --member confirm --save-recipe

# Post-process an existing WAV (Paulstretch, tilt, filter, curved fades, normalize) without overwriting the source
uv run --locked antipode --workspace ./my-sounds process event-horizon.wav dark-horizon.wav --stretch 4 --stretch-window 0.35 --spectral-tilt-db -3 --lowpass-hz 4800 --fade-in 2 --fade-out 3 --fade-curve exponential --normalize-db -3

# Inspect level, transient timing, spectral centroid and stereo balance
uv run --locked antipode --workspace ./my-sounds analyze dark-horizon.wav
```

---

## Development & Continuous Integration

GitHub Actions checks pushes and maintainer pull requests across **Linux (Python 3.11 & 3.12)**, **macOS (Python 3.12)**, and **Windows (Python 3.12)** in the [check workflow](https://github.com/mchl-schrdng/antipode-audio/actions/workflows/check.yml).

| Check | Scope |
| :--- | :--- |
| **DSP, Recipes & Synthesis** (`test_engine.py`, `test_composition.py`, `test_materials.py`, `test_motion.py`, `test_families.py`, `test_stretch.py`) | Reference recipe envelopes and spectral centroids, starter recipes, physical materials & gestures, breakpoint automation, sound families, Paulstretch & spectral tilt, declarative master effects, and concurrent atomic WAV + `.json` sidecar writes |
| **Path & Format Safety** (`test_engine.py`) | Workspace confinement, symlink/traversal rejection, Windows drive/ADS rejection, malformed RIFF/WAV handling, 64 KiB recipe cap |
| **Transports & Manifests** (`test_cli.py`, `test_mcp.py`, `test_integrations.py`) | CLI commands (`--member`, `--save-recipe`), real `stdio` MCP subprocesses (modern & legacy negotiation), version lock, offline plugin manifest launches |
| **Reproducible Packaging** (`test_distribution.py`) | Deterministic SHA-256 ZIP bundles for portable Agent Plugins and Antigravity |

Run the full suite locally:

```sh
uv run --locked python -m unittest discover -s tests -v
uv build
uv run --locked python scripts/build_plugin.py
uv run --locked python scripts/build_plugin.py --client antigravity
uv run --locked python scripts/check_distribution.py
```

---

## Rights & Provenance

- **Software & original vector artwork:** [Apache-2.0](LICENSE).
- **Example recipes:** [CC0-1.0](examples/LICENSE), to the extent contributors hold rights.
- **Your renders:** Antipode claims no ownership, royalty, or attribution requirement over audio you generate.
- **Notices:** Read [Rights & Provenance](docs/rights.md) and [Third-Party Notices](THIRD_PARTY_NOTICES.md) (note: the working name *Antipode* has not undergone formal trademark clearance).
