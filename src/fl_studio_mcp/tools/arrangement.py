"""Pattern and playlist track tools for FL Studio."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastmcp import FastMCP


def apply_names(channels=None, inserts=None, patterns=None, playlist_tracks=None) -> dict:
    """Rename and recolor items in FL with one batch command."""
    from fl_studio_mcp.utils.connection import get_connection

    commands = []
    for kind, items in [
        ("channels", channels),
        ("inserts", inserts),
        ("patterns", patterns),
        ("playlist_tracks", playlist_tracks),
    ]:
        for item in items or []:
            r, g, b = item["color"]
            index, name, color = item["index"], item["name"], {"r": r, "g": g, "b": b}
            if kind == "channels":
                commands += [
                    ("channels.setName", {"index": index, "name": name}),
                    ("channels.setColor", {"index": index, **color}),
                ]
            elif kind == "inserts":
                commands += [
                    ("mixer.setTrackName", {"track": index, "name": name}),
                    ("mixer.setTrackColor", {"track": index, **color}),
                ]
            else:
                action = "patterns.set" if kind == "patterns" else "playlist.setTrack"
                commands.append((action, {"index": index, "name": name, **color}))
    result = get_connection().send_command(
        "batch", {"commands": [{"action": a, "params": p} for a, p in commands]}
    )
    if not result.get("success"):
        return {"error": result.get("error", "Unknown error")}
    errors = [r["error"] for r in result["results"] if "error" in r]
    return {"applied": len(commands) - len(errors), "errors": errors}


def register_arrangement_tools(mcp: FastMCP) -> None:
    """Register pattern and playlist track tools with the MCP server."""
    from fl_studio_mcp.utils.connection import get_connection

    def call(action: str, **params) -> dict:
        result = get_connection().send_command(action, params)
        return result if result.get("success") else {"error": result.get("error", "Unknown error")}

    @mcp.tool()
    def fl_get_patterns() -> dict:
        """List all patterns with their name and color (hex)."""
        return call("patterns.getAll")

    @mcp.tool()
    def fl_set_pattern(pattern: int, name: str, red: int, green: int, blue: int) -> dict:
        """Set the name and color of a pattern.

        Args:
            pattern: Pattern number (1-based)
            name: New name for the pattern
            red: Red component (0-255)
            green: Green component (0-255)
            blue: Blue component (0-255)
        """
        return call("patterns.set", index=pattern, name=name, r=red, g=green, b=blue)

    @mcp.tool()
    def fl_select_pattern(pattern: int) -> dict:
        """Select a pattern (1-based), so the step sequencer and piano roll tools act on it."""
        return call("patterns.select", index=pattern)

    @mcp.tool()
    def fl_get_playlist_tracks() -> dict:
        """List playlist tracks that have a custom name, with name and color (hex)."""
        return call("playlist.getTracks")

    @mcp.tool()
    def fl_set_playlist_track(track: int, name: str, red: int, green: int, blue: int) -> dict:
        """Set the name and color of a playlist track.

        Args:
            track: Playlist track number (1-based)
            name: New name for the track
            red: Red component (0-255)
            green: Green component (0-255)
            blue: Blue component (0-255)
        """
        return call("playlist.setTrack", index=track, name=name, r=red, g=green, b=blue)

    @mcp.tool()
    def fl_apply_names(
        channels: list[dict] | None = None,
        inserts: list[dict] | None = None,
        patterns: list[dict] | None = None,
        playlist_tracks: list[dict] | None = None,
    ) -> dict:
        """Rename and recolor many items in one call (much faster than one call per item).

        Each item is {"index": int, "name": str, "color": [red, green, blue]}.
        Channel and insert indexes are 0-based; pattern and playlist track indexes are 1-based.

        Args:
            channels: Channel rack channels
            inserts: Mixer inserts
            patterns: Patterns
            playlist_tracks: Playlist tracks
        """
        return apply_names(channels, inserts, patterns, playlist_tracks)
