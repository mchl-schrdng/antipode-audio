"""Local stdio transport; the audio engine owns all audio behavior."""

import argparse
from functools import wraps
import sys

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from antipode import __version__
from antipode.engine import AudioEngine


def _tool_errors(function):
    @wraps(function)
    def call(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except (ValueError, OSError) as error:
            raise ToolError(str(error)) from error

    return call


def serve(workspace: str) -> None:
    engine = AudioEngine(workspace)
    server = MCPServer(
        "antipode-mcp",
        version=__version__,
        instructions=(
            "Create and iterate on local sounds with deterministic DSP and editable JSON recipes. "
            "Call list_presets first to see the 16 synthesis voices. "
            "All paths are relative to the configured audio workspace; choose unique .wav names because files are never overwritten. "
            "Use generate_sound for a quick single-preset WAV — it also returns an equivalent starter recipe you can edit and expand. "
            "Prefer render_recipe for all iterative and layered sound design: stereo layers, struck or rubbed materials, automation curves, "
            "sound families (member), and declarative master shaping in effects (highpass/lowpass, spectral_tilt_db, drive, delay, reverb, "
            "Paulstretch stretch/stretch_window up to 300 s, and fade_in/fade_out/fade_curve). "
            "Set save_recipe=True on render_recipe to persist the resolved editable <stem>.json recipe alongside the WAV. "
            "Use process_audio to post-process existing workspace WAVs (reverse, Paulstretch, filters/tilt, gain, curved fades, normalize). "
            "Use analyze_audio to verify levels, centroid, stereo balance, and clipping. No neural models, external samples, or playback."
        ),
    )
    for function in (
        engine.list_presets, engine.generate_sound, engine.render_recipe,
        engine.process_audio, engine.analyze_audio,
    ):
        read_only = function.__name__ in ("list_presets", "analyze_audio")
        server.add_tool(
            _tool_errors(function),
            annotations=ToolAnnotations(
                title=function.__name__.replace("_", " ").title(),
                readOnlyHint=read_only,
                destructiveHint=False,
                idempotentHint=read_only,
                openWorldHint=False,
            ),
        )
    server.run(transport="stdio")


def main() -> None:
    parser = argparse.ArgumentParser(prog="antipode-mcp", description="Antipode local MCP server (stdio).")
    parser.add_argument("--workspace", required=True, help="Audio directory accessible to the server.")
    arguments = parser.parse_args()
    try:
        serve(arguments.workspace)
    except (ValueError, OSError) as error:
        print(f"antipode-mcp: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
