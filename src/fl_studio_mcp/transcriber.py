"""Transcribe an audio stem to piano-roll notes with YourMT3+.

Runs in its own environment with PyTorch and yourmt3 (see tools/transcribe.py), never in the
server's Python. Usage: python transcriber.py <audio> <raw-notes cache file> '<options json>'
Prints {"bpm", "raw_notes", "notes": [{midi, time, duration, velocity}]} as JSON; time and
duration are in beats at that tempo.
"""

import json
import sys
from pathlib import Path

import soundfile
import torch
import torchaudio
from huggingface_hub import hf_hub_download
from yourmt3 import YMT3
from yourmt3.utils.audio import slice_padded_array
from yourmt3.utils.event2note import merge_zipped_note_events_and_ties_to_notes
from yourmt3.utils.note2event import mix_notes

# Community-hosted YourMT3+ weights (the yourmt3 package's default source).
WEIGHTS_REPO, WEIGHTS_FILE = "shethjenil/Audio2Midi_Models", "YMT3+.pt"

DEFAULTS = {
    "pitch_range": [40, 88],  # keep MIDI notes in this range (E2..E6 covers a guitar)
    "min_duration": 0.08,  # seconds; drop shorter notes
    "harmonic_offsets": [12, 19, 24],  # drop a note when one this many semitones below still rings
    "onset_tolerance": 0.05,  # seconds; counts as "starting together"
    "window_shifts": [0, 0.5],  # rerun with the 2 s windows shifted, to recover notes at the edges
    "octave_fixes": [],  # [[from_second, to_second, semitones]]: only your ears know the octave
    "grid": 0.25,  # beats; onsets snap to this
    "max_legato": 1.0,  # beats; a note stretches to the next onset when it is this close
    "bpm_range": [100, 140],
}


def load_audio(path):
    """Read audio with soundfile (torchaudio would need torchcodec) as (channels, samples)."""
    data, rate = soundfile.read(path, dtype="float32", always_2d=True)
    return torch.from_numpy(data.T.copy()), rate


def raw_notes(audio: str, opts: dict, batch_size: int = 8) -> list[dict]:
    """Run YourMT3+ and return every note it found, before any cleanup."""
    weights = hf_hub_download(WEIGHTS_REPO, WEIGHTS_FILE)
    # Community weights: weights_only=True refuses anything but plain tensors.
    torch.load(weights, weights_only=True, map_location="cpu")
    model = YMT3(weights, "YMT3+", device="cuda" if torch.cuda.is_available() else "cpu")
    cfg = model.model.audio_cfg
    wave, rate = load_audio(audio)
    wave = torchaudio.functional.resample(wave.mean(dim=0).unsqueeze(0), rate, cfg["sample_rate"])
    notes = []
    for fraction in opts["window_shifts"]:
        shift = int(cfg["input_frames"] * fraction)
        found = run_windows(model, wave[:, shift:], shift / cfg["sample_rate"], batch_size)
        # The first pass wins: a shifted-pass note only fills a spot where no solid note starts.
        solid = [m for m in notes if m["offset"] - m["onset"] >= opts["min_duration"]]
        notes += [n for n in found if not any(abs(n["onset"] - m["onset"]) <= 0.06 for m in solid)]
    return notes


def run_windows(model, wave, shift_seconds: float, batch_size: int) -> list[dict]:
    cfg = model.model.audio_cfg
    segments = slice_padded_array(wave, cfg["input_frames"], cfg["input_frames"])
    segments = torch.from_numpy(segments.astype("float32")).to(model.model.device).unsqueeze(1)
    tokens, _ = model.model.inference_file(bsz=batch_size, audio_segments=segments)
    starts = [cfg["input_frames"] * i / cfg["sample_rate"] for i in range(segments.shape[0])]
    per_channel = []
    for ch in range(model.model.task_manager.num_decoding_channels):
        events, _, _ = model.model.task_manager.detokenize_list_batches(
            [arr[:, ch, :] for arr in tokens], starts, return_events=True
        )
        per_channel.append(merge_zipped_note_events_and_ties_to_notes(events)[0])
    return [
        {"onset": n.onset + shift_seconds, "offset": n.offset + shift_seconds, "pitch": n.pitch}
        for n in mix_notes(per_channel)
        if not n.is_drum
    ]


def clean(notes: list[dict], opts: dict) -> list[dict]:
    """Drop out-of-range, too-short, doubled and ringing notes, then apply octave fixes."""
    low, high = opts["pitch_range"]
    tol = opts["onset_tolerance"]
    kept = [
        n for n in notes
        if low <= n["pitch"] <= high and n["offset"] - n["onset"] >= opts["min_duration"]
    ]
    kept.sort(key=lambda n: (n["onset"], n["pitch"]))
    out = []
    for n in kept:
        together = {m["pitch"] for m in kept if abs(m["onset"] - n["onset"]) <= tol}
        if n["pitch"] - 12 in together:  # octave double
            continue
        rings = {n["pitch"] - k for k in opts["harmonic_offsets"]}
        if any(m["pitch"] in rings and m["onset"] < n["onset"] - tol < m["offset"] for m in kept):
            continue
        if any(m["pitch"] == n["pitch"] and abs(m["onset"] - n["onset"]) <= tol for m in out):
            continue
        out.append(dict(n))
    for start, end, semitones in opts["octave_fixes"]:
        for n in out:
            if start <= n["onset"] < end:
                n["pitch"] += semitones
    return out


def piano_roll_notes(notes: list[dict], opts: dict) -> tuple[float, list[dict]]:
    """Notes as {midi, time, duration, velocity} in beats at the tempo found in the audio."""
    grid, onsets = opts["grid"], sorted(n["onset"] for n in notes)

    def error(bpm: float) -> tuple[float, float]:
        g = 60 / bpm * grid
        return min(
            (sum(abs(((t - off) / g + 0.5) % 1 - 0.5) for t in onsets) / len(onsets), off)
            for off in [g * k / 20 for k in range(20)]
        )

    low, high = opts["bpm_range"]
    bpm = min((error(b / 20)[0], b / 20) for b in range(int(low * 20), int(high * 20)))[1]
    phase, beat = error(bpm)[1], 60 / bpm  # phase: seconds the note grid sits after the audio start
    snap = lambda seconds: round((seconds - phase) / beat / grid) * grid  # noqa: E731
    starts = sorted({snap(n["onset"]) for n in notes})
    out = []
    for n in notes:
        t = snap(n["onset"])
        later = [x for x in starts if x > t]
        gap = later[0] - t if later else None
        held = max(grid, round((n["offset"] - n["onset"]) / beat / grid) * grid)
        dur = gap - 0.03 if gap is not None and gap <= opts["max_legato"] else max(held, 0.5)
        out.append({"midi": n["pitch"], "time": round(t, 3), "duration": round(dur, 3),
                    "velocity": 0.8})
    out.sort(key=lambda x: (x["time"], x["midi"]))
    return round(bpm, 2), out


def main(audio: str, cache: str, options: str) -> None:
    opts = {**DEFAULTS, **json.loads(options)}
    cache_file = Path(cache)
    if cache_file.exists():
        notes = json.loads(cache_file.read_text())
    else:
        notes = raw_notes(audio, opts)
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(notes))
    bpm, roll = piano_roll_notes(clean(notes, opts), opts)
    print(json.dumps({"bpm": bpm, "raw_notes": len(notes), "notes": roll}))


if __name__ == "__main__":
    main(*sys.argv[1:4])
