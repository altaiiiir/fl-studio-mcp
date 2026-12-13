"""Audio-to-notes tool for FL Studio, using YourMT3+ in its own GPU environment.

One-time setup (several GB, a few minutes):  uv run python -m fl_studio_mcp.tools.transcribe
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastmcp import FastMCP

PACKAGE = Path(__file__).parent.parent
ENV = Path.home() / ".cache" / "fl-studio-mcp" / "transcribe-env"
PYTHON = Path(
    # Point this at an existing environment that already has torch (CUDA) and yourmt3.
    os.environ.get("FL_STUDIO_MCP_TRANSCRIBE_PYTHON")
    or ENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
)
# The CUDA 12.6 PyTorch build; torchaudio on this index stops at 2.11, so torch is pinned to match.
TORCH_INDEX = "https://download.pytorch.org/whl/cu126"
TORCH = ["torch==2.11.0+cu126", "torchaudio==2.11.0+cu126"]
PACKAGES = ["yourmt3", "huggingface_hub", "soundfile"]


def setup() -> None:
    """Create the transcription environment (safe to rerun)."""
    pip = ["uv", "pip", "install", "--python", str(PYTHON)]
    subprocess.run(["uv", "venv", "--python", "3.11", str(ENV)], check=True)
    subprocess.run(
        [*pip, "--index-url", TORCH_INDEX, "--extra-index-url", "https://pypi.org/simple",
         "--index-strategy", "unsafe-best-match", *TORCH],
        check=True,
    )
    subprocess.run([*pip, *PACKAGES, *TORCH], check=True)  # yourmt3 must not replace the GPU torch
    print(f"Ready: {ENV}")


def transcribe(path: str, options: dict) -> dict:
    """Run the transcriber on an audio file, reusing the model's raw notes while they still fit."""
    audio = Path(path)
    if not PYTHON.exists():
        return {"error": "Transcription is not set up. Run: uv run python -m "
                         "fl_studio_mcp.tools.transcribe  (one time, a few minutes)"}
    if not audio.is_file():
        return {"error": f"No such file: {path}"}
    # The raw notes depend on the audio, the script, and the options that change the model run.
    raw_opts = {k: options.get(k) for k in ("window_shifts", "min_duration")}
    stat = audio.stat()
    key = f"{audio}|{stat.st_size}|{stat.st_mtime_ns}|{raw_opts}".encode()
    key = hashlib.sha1(key + (PACKAGE / "transcriber.py").read_bytes()).hexdigest()
    cache = Path(tempfile.gettempdir()) / "fl-studio-mcp" / f"raw-notes-{key}.json"
    run = subprocess.run(
        [str(PYTHON), "-I", str(PACKAGE / "transcriber.py"), str(audio), str(cache),
         json.dumps(options)],
        capture_output=True, text=True, timeout=1800,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    if run.returncode:
        return {"error": run.stderr.strip().splitlines()[-1] if run.stderr.strip() else "failed"}
    return json.loads(run.stdout.strip().splitlines()[-1])


def register_transcribe_tools(mcp: FastMCP) -> None:
    """Register audio transcription tools with the MCP server."""

    @mcp.tool()
    def fl_transcribe_audio(path: str, options: dict | None = None) -> dict:
        """Turn an audio file of ONE instrument into piano-roll notes (YourMT3+, needs a GPU).

        Best on a single stem with the reverb removed. Returns the song's tempo and notes in
        beats at that tempo, quantized to a grid, ready for fl_send_notes after fl_set_tempo.
        The model's raw notes are cached, so rerunning with new cleanup options takes seconds.

        Args:
            path: A wav/mp3 file of one instrument
            options: Optional overrides: pitch_range [low, high] MIDI notes (default [40, 88]),
                min_duration seconds (0.08), harmonic_offsets semitones that count as ringing
                ([12, 19, 24], [] turns it off), octave_fixes [[from_s, to_s, semitones]]
                (only your ears know when the model hears an octave wrong), grid beats (0.25),
                max_legato beats (1.0), bpm_range [low, high] ([100, 140]),
                window_shifts fractions of its 2 s window to rerun with ([0, 0.5]).
        """
        return transcribe(path, options or {})


if __name__ == "__main__":
    setup()
