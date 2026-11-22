"""Read an FL Studio project file and print its patterns, notes, and playlist clips as JSON.

Runs in its own Python 3.11 environment with pyflp (see tools/project.py).
"""

import json
import struct
import sys
import warnings
from collections import defaultdict
from pathlib import Path

import pyflp

warnings.simplefilter("ignore")

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# Event ids in the project file's event stream.
NEW_ARRANGEMENT, CURRENT_ARRANGEMENT, PLAYLIST = 99, 100, 233
# FL Studio 2024+ writes this dword-range event with a 3-byte payload.
SHORT_DWORD = 172
# Playlist clips are fixed-size records (the size depends on the FL Studio version). Each starts
# with a position, then PATTERN_BASE. A clip's item index above PATTERN_BASE is a pattern
# (index - PATTERN_BASE); otherwise it is a channel clip. Tracks are numbered down from 500.
CLIP_SIZES, PATTERN_BASE, TRACK_BASE = (88, 60, 32), 20480, 500


def pitch(key: str) -> int:
    name = key.rstrip("-0123456789")
    return int(key[len(name):]) * 12 + NOTES.index(name)


def events(raw: bytes):
    """Yield (event id, payload start, payload size) for each event in a project file."""
    pos = raw.index(b"FLdt") + 8
    while pos < len(raw):
        event, pos = raw[pos], pos + 1
        if event < 64:
            size = 1
        elif event < 128:
            size = 2
        elif event < 192:
            size = 3 if event == SHORT_DWORD else 4
        else:
            size = shift = 0
            while True:
                byte, pos = raw[pos], pos + 1
                size |= (byte & 0x7F) << shift
                shift += 7
                if byte < 128:
                    break
        yield event, pos, size
        pos += size


def clip_size(block: bytes) -> int:
    """The record size that splits a playlist block into clips that all start correctly."""
    for size in CLIP_SIZES:
        starts = range(0, len(block), size)
        if len(block) % size == 0 and all(
            struct.unpack_from("<H", block, s + 4)[0] == PATTERN_BASE for s in starts
        ):
            return size
    raise ValueError("Unknown playlist format; this FL Studio version is not supported")


def current_arrangement(raw: bytes, wanted: set) -> list:
    """(event id, payload start, payload size) of the `wanted` events in the current arrangement."""
    arrangement, current, found = -1, 0, defaultdict(list)
    for event, pos, size in events(raw):
        if event == NEW_ARRANGEMENT:
            arrangement += 1
        elif event == CURRENT_ARRANGEMENT:
            current = int.from_bytes(raw[pos:pos + size], "little")
        elif event in wanted:
            found[arrangement].append((event, pos, size))
    return found[current]


def playlist_tracks(raw: bytes, channels: dict) -> list:
    """Patterns and channel clips on each playlist track of the current arrangement.

    PyFLP cannot parse the playlist of FL Studio 2024+ files, so this reads it from the raw file.
    """
    tracks = defaultdict(lambda: {"patterns": set(), "channels": set()})
    block = b"".join(raw[pos:pos + size] for _, pos, size in current_arrangement(raw, {PLAYLIST}))
    for start in range(0, len(block), clip_size(block)):
        item, track = struct.unpack_from("<6xH4xH", block, start)
        clips = tracks[TRACK_BASE - track]
        if item > PATTERN_BASE:
            clips["patterns"].add(item - PATTERN_BASE)
        else:
            clips["channels"].add(channels.get(item, f"Channel {item}"))
    return [
        {"track": number, **{kind: sorted(ids) for kind, ids in clips.items()}}
        for number, clips in sorted(tracks.items())
    ]


def pattern_notes(project: pyflp.Project, channels: dict, samples: dict) -> list:
    """Each pattern that has notes, with note count and range per channel."""
    result = []
    for pattern in project.patterns:
        keys = defaultdict(list)
        for note in pattern.notes:
            keys[channels.get(note.rack_channel, note.rack_channel)].append(note.key)
        if keys:
            result.append({
                "index": pattern.iid,
                "name": pattern.name or f"Pattern {pattern.iid}",
                "channels": {
                    channel: {
                        "notes": len(k),
                        "lowest": min(k, key=pitch),
                        "highest": max(k, key=pitch),
                        "sample": samples.get(channel, ""),
                    }
                    for channel, k in keys.items()
                },
            })
    return result


def main(path: Path) -> None:
    project = pyflp.parse(path)
    channels = {c.iid: c.name or f"Channel {c.iid}" for c in project.channels}
    # FL names a pattern after the sample when you drag one in, so keep each channel's sample name.
    samples = {
        channels[c.iid]: Path(str(c.sample_path)).stem
        for c in project.channels
        if getattr(c, "sample_path", None)
    }
    print(json.dumps({
        "file": str(path),
        "tempo": project.tempo,
        "patterns": pattern_notes(project, channels, samples),
        "playlist": playlist_tracks(path.read_bytes(), channels),
    }))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
