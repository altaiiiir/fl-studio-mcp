"""Write a copy of an FL Studio project with its playlist tracks reordered.

Usage: flp_arrange.py <project .flp> '{"old track": new track, ...}'
Runs in the same Python 3.11 environment as flp_reader.py (see tools/project.py).
Clips, names, colors and settings all move with their track. The original is never changed.
"""

import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from flp_reader import PLAYLIST, TRACK_BASE, clip_size, current_arrangement  # noqa: E402

TRACK_DATA = 238  # a track's settings, followed by two more events: a flag and its optional name
TRACK_EVENTS = {TRACK_DATA, 43, 239}
TRACK_OFFSET = 12  # where a clip stores its track number


def header_size(event: int, size: int) -> int:
    """Bytes before an event's payload: its id, plus a length if the size is variable."""
    return 1 if event < 192 else 1 + max(1, (size.bit_length() + 6) // 7)


def move_tracks(raw: bytes, moves: dict[int, int]) -> bytes:
    """Move each track `old` to position `new`, all at once. `moves` must be a permutation."""
    data = bytearray(raw)
    records = []  # [start, end, payload offset] of each track's settings, flag and name
    for event, pos, size in current_arrangement(raw, TRACK_EVENTS):
        start = pos - header_size(event, size)
        if event == TRACK_DATA:
            records.append([start, pos + size, pos - start])
        elif records and start == records[-1][1]:
            records[-1][1] = pos + size
    first, last = records[0][0], records[-1][1]
    if sum(end - start for start, end, _ in records) != last - first:
        raise SystemExit("Unexpected data between the tracks; cannot rearrange this file")

    new = {track: moves.get(track, track) for track in range(1, len(records) + 1)}
    if sorted(new.values()) != list(range(1, len(records) + 1)):
        raise SystemExit("Moves must not put two tracks onto the same track")

    tracks = [None] * len(records)
    for old, (start, end, offset) in enumerate(records, 1):
        record = bytearray(raw[start:end])
        struct.pack_into("<I", record, offset, new[old])  # the track number inside the settings
        tracks[new[old] - 1] = record
    data[first:last] = b"".join(tracks)

    for event, pos, size in current_arrangement(raw, {PLAYLIST}):
        for start in range(pos, pos + size, clip_size(raw[pos:pos + size])):
            (track,) = struct.unpack_from("<H", data, start + TRACK_OFFSET)
            struct.pack_into("<H", data, start + TRACK_OFFSET, TRACK_BASE - new[TRACK_BASE - track])
    return bytes(data)


def main(path: Path, moves: dict[int, int]) -> None:
    copy = path.with_name(f"{path.stem} (arranged).flp")
    copy.write_bytes(move_tracks(path.read_bytes(), moves))
    print(json.dumps({"file": str(copy)}))


if __name__ == "__main__":
    main(Path(sys.argv[1]), {int(k): v for k, v in json.loads(sys.argv[2]).items()})
