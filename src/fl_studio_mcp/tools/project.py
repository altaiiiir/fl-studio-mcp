"""Project file tools for FL Studio."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastmcp import FastMCP

# pyflp 2.2.1 cannot read FL Studio 2024+ files; this pins the fix from PyFLP PR #208.
PYFLP = "pyflp @ git+https://github.com/thereisnotime/PyFLP@63b4eb484098c4550d32053fe847416c00d401ef"
PACKAGE = Path(__file__).parent.parent


def newest(path: str) -> Path:
    """The file itself, or the newest save in a folder (arranged copies are skipped)."""
    folder = Path(path)
    if not folder.is_dir():
        return folder
    saves = [p for p in folder.rglob("*.flp") if not p.stem.endswith("(arranged)")]
    return max(saves, key=lambda p: p.stat().st_mtime)


def read_project(path: str) -> dict:
    """Read a project file, reusing the last result while the file is unchanged."""
    file = newest(path)
    stat = file.stat()
    key = hashlib.sha1(f"{file}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()
    cache = Path(tempfile.gettempdir()) / "fl-studio-mcp" / f"{key}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    result = run_script("flp_reader.py", str(file))
    if "error" not in result:
        cache.parent.mkdir(exist_ok=True)
        cache.write_text(json.dumps(result))
    return result


def run_script(script: str, *args: str) -> dict:
    """Run one of the project-file scripts in its own Python 3.11 environment."""
    cmd = ["uv", "run", "--no-project", "--python", "3.11", "--with", PYFLP]
    cmd += ["python", "-I", str(PACKAGE / script), *args]
    run = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if run.returncode:
        return {"error": run.stderr.strip().splitlines()[-1]}
    return json.loads(run.stdout)


def register_project_tools(mcp: FastMCP) -> None:
    """Register project file tools with the MCP server."""

    @mcp.tool()
    def fl_read_project(path: str) -> dict:
        """Read a saved FL Studio project (.flp): pattern notes per channel and playlist clips.

        FL's live scripting cannot say which channel a pattern's notes belong to, or what is on
        each playlist track, but the saved file can. It reflects the last save, so save first.

        Args:
            path: A .flp file, or a project folder (its newest .flp, including Backup autosaves)
        """
        return read_project(path)

    @mcp.tool()
    def fl_arrange_project(path: str, moves: dict[int, int]) -> dict:
        """EXPERIMENTAL: write a copy of a saved project with playlist clips moved to other tracks.

        The original is never changed; the copy is saved next to it as "<name> (arranged).flp".
        Open the copy in FL to see the result. Track names and colors do not move with the
        clips, so set them again afterwards.

        Args:
            path: A .flp file, or a project folder (its newest .flp, including Backup autosaves)
            moves: Old playlist track number to new track number (1-based). Tracks not listed
                stay where they are. No two tracks may end up on the same track.
        """
        return run_script("flp_arrange.py", str(newest(path)), json.dumps(moves))
