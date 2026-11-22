"""Plan names and colors for a project's channels, inserts, patterns and playlist tracks.

Pure functions: the rules come from cleanup_rules.json (or your own copy), the project from
the live FL state plus fl_read_project. Nothing here is specific to one project.
"""

import re
from collections import Counter, defaultdict

DEFAULT_PATTERN = re.compile(r"Pattern \d+")
AUTO_SUFFIX = re.compile(r" #\d+$")  # FL adds " #2" to repeated sample names
KEY = re.compile(r"\s*\([A-G][#b]?m?\)$")  # a sample's key, like "(D)"


def is_unset(color: str) -> bool:
    """True for FL's default dark gray, like "#252a2e", so a color someone picked is kept."""
    return max(int(color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) < 0x40


def auto_names(pattern: dict) -> set:
    """Names FL gives a pattern by itself: its channels' names and their sample names."""
    return set(pattern["channels"]) | {s["sample"] for s in pattern["channels"].values()}


def clean(name: str, strip: list[str]) -> str:
    """A sample name without pack words, file numbers and stray dashes."""
    name = name.replace("_", " ")
    if " " not in name:
        name = name.replace("-", " ")
    for word in strip:
        name = re.sub(rf"\b{re.escape(word)}\b", "", name, flags=re.I)
    name = re.sub(r"\(\d+\)|\b\d{2,}\b", "", name)
    name = re.sub(r"\s*-\s*(?=\(|$)", " ", name)
    return " ".join(name.split())


def numbered(labels: list[str]) -> list[str]:
    """Add 1, 2, ... to labels that repeat."""
    total, seen, result = Counter(labels), Counter(), []
    for label in labels:
        seen[label] += 1
        result.append(f"{label} {seen[label]}" if total[label] > 1 else label)
    return result


def summarize(items: list[tuple[str, dict]]) -> tuple[str, dict]:
    """One name and type for a group of (channel name, type): the channel, else the type."""
    names = list(dict.fromkeys(KEY.sub("", name) for name, _ in items))
    types = {t["name"]: t for _, t in items}
    if len(names) == 1:
        return names[0], items[0][1]
    top = next(iter(types.values()))
    return (top["plural"] if len(types) == 1 else "Mixed"), top


def plan(
    rules: dict, channels: list, live_patterns: list, live_tracks: list, project: dict
) -> dict:
    """Return names and colors for fl_apply_names, plus `moves` (playlist track order) and
    `unmatched` (channels with no type)."""
    types = rules["types"]
    by_name = {t["name"]: t for t in types}
    notes = project["patterns"]
    melodic = {c for p in notes for c, s in p["channels"].items() if s["lowest"] != s["highest"]}

    info, unmatched = {}, []  # old channel name -> (new name, type)
    for ch in channels:
        old = ch["name"]
        kind = next((t for t in types if re.search(t["match"], old, re.I)), None)
        if kind is None and old in melodic:
            kind = by_name[rules["melodic"]]
        if kind is None:
            unmatched.append(old)
        elif kind.get("automation"):
            info[old] = (old if old.lower().startswith("auto:") else f"Auto: {old}", kind)
        else:
            info[old] = (clean(old, rules["strip"]) or old, kind)
    plain = [o for o, (_, t) in info.items() if not t.get("automation")]
    for old, name in zip(plain, numbered([info[o][0] for o in plain])):
        info[old] = (name, info[old][1])

    def labelled(groups: dict) -> list:
        """Items for {index: [(channel name, type), ...]}, one name per group, repeats numbered."""
        summary = {i: summarize(group) for i, group in groups.items() if group}
        names = numbered([name for name, _ in summary.values()])
        return [
            {"index": i, "name": name, "color": kind["color"]}
            for i, name, (_, kind) in zip(summary, names, summary.values())
        ]

    def sounds(group: list) -> list:
        """Ignore automation unless it is all there is."""
        return [pair for pair in group if not pair[1].get("automation")] or group

    routed = defaultdict(list)  # insert number -> the channels sent to it
    for ch in channels:
        if ch["name"] in info and ch["target_fx_track"] > 0:
            routed[ch["target_fx_track"]].append(info[ch["name"]])

    live_name = {p["index"]: p["name"] for p in live_patterns}
    default = {  # still named "Pattern N", or named after its own sample by FL
        p["index"]
        for p in notes
        if DEFAULT_PATTERN.fullmatch(live_name.get(p["index"], ""))
        or AUTO_SUFFIX.sub("", live_name.get(p["index"], "")) in auto_names(p)
    }

    def kept(live: list, groups: dict) -> list:
        """Keep names someone chose, but color them if they still have the default dark color."""
        by_index = {item["index"]: item for item in live}
        return [
            {"index": i, "name": by_index[i]["name"], "color": summarize(group)[1]["color"]}
            for i, group in groups.items()
            if group and i in by_index and is_unset(by_index[i]["color"])
        ]

    def loudest_first(pattern: dict) -> list:
        counts = {c: s["notes"] for c, s in pattern["channels"].items() if c in info}
        return [info[c] for c in sorted(counts, key=counts.get, reverse=True)]

    played = {p["index"]: loudest_first(p) for p in notes}

    contents = {  # playlist track -> what plays on it
        row["track"]: sounds(
            [pair for i in row["patterns"] for pair in played.get(i, [])]
            + [info[c] for c in row["channels"] if c in info]
        )
        for row in project["playlist"]
    }
    custom = {t["index"] for t in live_tracks}
    on_track = {track: group for track, group in contents.items() if track not in custom}

    # Group tracks by type, in the rules' order, using the track numbers already in use.
    order = rules["order"]

    def rank(track: int) -> tuple:
        kind = contents[track][0][1]["name"] if contents[track] else ""
        return order.index(kind) if kind in order else len(order), track

    used = sorted(contents)
    moves = {old: new for old, new in zip(sorted(used, key=rank), used) if old != new}

    return {
        "channels": [
            {"index": c["index"], "name": info[c["name"]][0], "color": info[c["name"]][1]["color"]}
            for c in channels
            if c["name"] in info
        ],
        "inserts": labelled({i: sounds(group) for i, group in routed.items()}),
        "patterns": labelled({i: group for i, group in played.items() if i in default})
        + kept(live_patterns, {i: g for i, g in played.items() if i not in default}),
        "playlist_tracks": labelled(on_track)
        + kept(live_tracks, {t: g for t, g in contents.items() if t in custom}),
        "moves": moves,
        "unmatched": unmatched,
    }
