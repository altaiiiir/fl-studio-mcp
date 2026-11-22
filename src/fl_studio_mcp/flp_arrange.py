"""Write a copy of an FL Studio project with its playlist clips moved to other tracks.

Usage: flp_arrange.py <project .flp or folder> '{"old track": new track, ...}'
Runs in the same Python 3.11 environment as flp_reader.py (see tools/project.py).
The original file is never changed.
"""

import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from flp_reader import CLIP_SIZE, TRACK_BASE, current_playlist, newest  # noqa: E402

TRACK_OFFSET = 12  # where a clip stores its track number


def move_clips(raw: bytes, moves: dict[int, int]) -> bytes:
    """Move every clip from track `old` to track `new`, all at once."""
    data, span = bytearray(raw), current_playlist(raw)
    starts = range(span.start, span.stop, CLIP_SIZE)
    old = [TRACK_BASE - struct.unpack_from("<H", data, s + TRACK_OFFSET)[0] for s in starts]
    new = [moves.get(track, track) for track in old]
    if len(set(new)) != len(set(old)):
        raise SystemExit("Moves must not put two tracks onto the same track")
    for start, track in zip(starts, new):
        struct.pack_into("<H", data, start + TRACK_OFFSET, TRACK_BASE - track)
    return bytes(data)


def main(path: Path, moves: dict[int, int]) -> None:
    path = newest(path)
    copy = path.with_name(f"{path.stem} (arranged).flp")
    copy.write_bytes(move_clips(path.read_bytes(), moves))
    print(json.dumps({"file": str(copy)}))


if __name__ == "__main__":
    main(Path(sys.argv[1]), {int(k): v for k, v in json.loads(sys.argv[2]).items()})
