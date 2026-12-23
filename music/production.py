"""Offline musical analysis and deterministic search over paired choreography."""

import math
import random
from bisect import bisect_left
from collections import Counter
from functools import lru_cache
from itertools import pairwise

from effects import MODE_LABELS, fresh_fx, render_effect
from music.stage import LEVELS

WEIGHTS = {
    "sync": 25,
    "story": 20,
    "interaction": 15,
    "variety": 10,
    "space": 10,
    "transitions": 10,
    "dynamics": 10,
}
# Target motion, wash brightness and number of drifting sparks.
PROFILES = {
    "cinematic": (1.0, 0.045, 4),
    "elegant": (0.72, 0.035, 2),
    "playful": (1.15, 0.055, 6),
    "traditional": (0.93, 0.06, 3),
    "winter": (0.83, 0.05, 7),
    "spectacular": (1.25, 0.07, 8),
}
CALM = ("fireflies", "musicbox", "northernlights", "liquidtransfer")
# Repeating bands and abrupt swaps are excluded from new station arrangements.
SUBSTITUTE = {
    "barbershop": "liquidtransfer",
    "inversion": "snowball",
    "counterrotate": "northernlights",
    "colorswap": "cradle",
    "marching": "musicbox",
    "stackedrings": "fireflies",
}
ACTIVE = ("snowball", "cradle", "northernlights", "dna", "liquidtransfer")
PEAK = ("portal", "avalanche", "crackers", "fountain", "grandfinale")


def fingerprints(notes):
    """Four-note melodic intervals plus relative rhythm, invariant to transposition."""
    keys = set()
    for i in range(len(notes) - 3):
        group = notes[i : i + 4]
        intervals = tuple(b["pitch"] - a["pitch"] for a, b in pairwise(group))
        gaps = [b["t"] - a["t"] for a, b in pairwise(group)]
        if any(intervals) and min(gaps) > 0 and max(gaps) <= 2:
            keys.add((intervals, tuple(round(8 * g / sum(gaps)) for g in gaps)))
    return keys


def analyze(show, analysis):
    """Use the full score, including notes omitted by quiet cue routing."""
    notes = sorted(analysis.get("notes", []), key=lambda n: n["t"])
    times = [n["t"] for n in notes]
    beats = analysis["beats"]
    rows = []
    patterns = []
    previous = set()
    for cue, section in zip(show["cues"], show["sections"], strict=True):
        start = beats[cue["beat"]]
        stop = (
            beats[show["cues"][len(rows) + 1]["beat"]]
            if len(rows) + 1 < len(show["cues"])
            else show["duration"]
        )
        group = notes[bisect_left(times, start) : bisect_left(times, stop)]
        melody = [n for n in group if n["kind"] == "melody" and "pitch" in n]
        drums = [n for n in group if n["kind"] in ("kick", "snare")]
        patterns.append(fingerprints(melody))
        kinds = {n["kind"] for n in group}
        span = max(0.01, stop - start)
        early = sum(n["v"] for n in group if n["t"] < start + span / 2)
        power = sum(n["v"] for n in group)
        position = [n["pitch"] for n in melody]
        slope = (position[-1] - position[0]) if len(position) > 1 else 0
        bins = [0.0] * 8
        for note in group:
            bins[min(7, int(8 * (note["t"] - start) / span))] += note["v"]
        rows.append(
            {
                "envelope": [round(v / max(1, max(bins)), 2) for v in bins],
                "role": section["role"],
                "energy": power / span,
                "contour": max(-1, min(1, slope / 5)),
                "drums": min(1, len(drums) / span),
                "fill": sum(n["t"] > stop - 1 for n in drums) >= 3,
                "swell": round((power - 2 * early) / max(1, power), 2),
                "sustained": any(n.get("hold", 0) >= 0.8 for n in melody),
                "entrance": sorted(kinds - previous),
                "rest": bool(notes) and not group,
                "modulation": any(start <= t < stop for t in analysis.get("key_changes", [])),
                "motif": None,
                "repeat": 0,
            }
        )
        previous = kinds
    peak = max((row["energy"] for row in rows), default=0)
    counts = Counter(pattern for group in patterns for pattern in group)
    ids = {}
    occurrences = Counter()
    for row, group in zip(rows, patterns, strict=True):
        row["energy"] = round(math.sqrt(row["energy"] / peak) if peak else LEVELS[row["role"]], 3)
        row["drums"] = round(row["drums"], 3)
        # Prefer a phrase-specific hook over ubiquitous accompaniment.
        shared = [p for p in group if 1 < counts[p] <= max(2, len(rows) * 0.6)]
        if shared:
            key = max(shared, key=lambda p: (p in ids, counts[p], p))
            row["motif"] = ids.setdefault(key, len(ids) + 1)
            row["repeat"] = occurrences[key]
            occurrences[key] += 1
    return rows


@lru_cache(maxsize=128)
def sample(mode):
    """Sample two small poles once per effect. Reuse the motion traces across candidates."""
    rng = random.Random(7)
    fx = fresh_fx()
    levels = []
    contrast = []
    activity = []
    previous = None
    occupied = set()
    impact = []
    for j in range(16):
        frames = [
            [
                max(rgb) / 255
                for rgb in render_effect(mode, 36, j / 2, 1, p, (150, 190, 180), fx, rng)
            ]
            for p in range(2)
        ]
        flat = frames[0] + frames[1]
        levels.append(sum(flat) / len(flat))
        contrast.append(sum(abs(a - b) for a, b in zip(*frames, strict=True)) / 36)
        occupied.update(i for i, x in enumerate(flat) if x > 0.16)
        delta = sum(abs(a - b) for a, b in zip(flat, previous or flat, strict=True)) / 72
        activity.append(delta)
        impact.append(delta + levels[-1] * 0.3)
        previous = flat
    bins = [impact[i] + impact[i + 1] for i in range(0, 16, 2)]
    envelope = tuple(v / max(0.01, max(bins)) for v in bins)
    jumps = sum(abs(a - b) > 0.55 for a, b in pairwise(levels))
    return (
        min(1, sum(activity) / 5),
        min(1, sum(contrast) / 5),
        len(occupied) / 72,
        envelope,
        jumps,
        levels[0],
        levels[-1],
        sum(levels) / 16,
        max(levels),
    )


def layers(row, profile, excitement, rng):
    _, wash, sparks = PROFILES[profile]
    quiet = row["role"] in ("intro", "break", "outro") or row["rest"]
    return {
        "wash": round(wash * (0.36 if quiet else rng.uniform(0.7, 1.3)), 3),
        "body": round(0.65 + 0.34 * excitement, 3),
        "melody": round(0.45 + 0.35 * excitement + 0.12 * ("melody" in row["entrance"]), 3),
        "drums": round(0.27 + 0.36 * row["drums"], 3),
        "sparks": 0 if quiet else rng.randint(0, sparks),
        "modulation": row["modulation"],
        "trail": row["sustained"],
        "fill": row["fill"],
        "rise": row["contour"],
        "swell": row["swell"],
        "flip": row["repeat"] % 2,
        "fade": round(rng.uniform(0.2, 0.4) if row["fill"] else rng.uniform(0.4, 0.95), 3),
    }


def evaluate(modes, rows, plans, profile):
    scores = dict.fromkeys(WEIGHTS, 0.0)
    previous = None
    seen = {}
    recent = []
    for mode, row, plan in zip(modes, rows, plans, strict=True):
        motion, contrast, coverage, envelope, jumps, first, last, mean, peak = sample(mode)
        role = row["role"]
        target = min(1, PROFILES[profile][0] * (0.55 * row["energy"] + 0.45 * LEVELS[role]))
        gain = plan["body"]
        wash = plan["wash"]
        if (
            mode == "alternate"
            or jumps >= 4
            or (peak * gain + wash < 0.025 and role not in ("break", "outro", "intro"))
        ):
            return None
        light = mean * gain + wash
        sync = 1 - abs(target - min(1, motion * gain + 0.2 * row["drums"] * plan["drums"]))
        if any(row["envelope"]):
            fit = 1 - sum(abs(x - y) for x, y in zip(row["envelope"], envelope, strict=True)) / 8
            sync = 0.55 * sync + 0.45 * fit
        motif = row["motif"]
        recall = 1 if not motif or motif not in seen or mode == seen[motif] else 0
        if motif:
            seen.setdefault(motif, mode)
        scores["sync"] += sync
        scores["story"] += 0.6 * recall + 0.4 * (1 - abs(LEVELS[role] - min(1, light * 2)))
        scores["interaction"] += min(1, contrast * 1.6 + 0.15 * plan["flip"])
        scores["variety"] += float(mode not in recent or bool(row["repeat"] and recall))
        scores["space"] += coverage
        jump = abs(previous - first * gain - wash) if previous is not None else 0
        scores["transitions"] += 1 - min(1, jump / (0.6 + plan["fade"]))
        scores["dynamics"] += 1 - abs(target - min(1, light * 1.7))
        previous = last * gain + wash
        recent = ([*recent, mode])[-4:]
    return {k: round(v * WEIGHTS[k] / len(rows), 3) for k, v in scores.items()}


def optimize(show, analysis, candidates=32, profile="cinematic", *, authored=False):
    """Keep original timing, routing, authored cues and a reproducible baseline."""
    if not 1 <= candidates <= 256 or profile not in PROFILES:
        raise ValueError("Expected 1–256 candidates and a known profile")
    rows = analyze(show, analysis)
    original = [cue["left"] for cue in show["cues"]]
    best = None
    if "alternate" in original:
        raise ValueError("Alternating flashes are excluded from automatic shows")
    baseline = None
    rejected = 0
    for index in range(candidates):
        rng = random.Random(f"{show['artist']}|{show['title']}|{profile}|{index}")
        modes = []
        plans = []
        hooks = {}
        for mode, row in zip(original, rows, strict=True):
            energy = min(1, PROFILES[profile][0] * (row["energy"] + LEVELS[row["role"]]) / 2)
            if (
                index
                and not authored
                and row["role"] in ("verse", "phrase", "chorus")
                and not row["rest"]
            ):
                hook = row["motif"] or ("chorus" if row["role"] == "chorus" else None)
                choices = CALM if energy < 0.45 else ACTIVE if energy < 0.75 else PEAK
                if row["contour"] > 0.5:
                    choices = (*choices, "portal", "fireflies")
                elif row["contour"] < -0.5:
                    choices = (*choices, "avalanche", "snowball")
                if hook in hooks:
                    mode = hooks[hook]
                elif rng.random() < 0.76:
                    mode = rng.choice([m for m in choices if not modes or m != modes[-1]])
                if hook:
                    hooks[hook] = mode
            modes.append(SUBSTITUTE.get(mode, mode))
            plans.append(
                layers(row, profile, energy, rng)
                if index
                else {"wash": 0, "body": 1, "drums": 1, "flip": 0, "fade": 0.32}
            )
        scores = evaluate(modes, rows, plans, profile)
        if scores is None:
            rejected += 1
            continue
        total = round(sum(scores.values()), 3)
        if not index:
            baseline = total
        if best is None or total > best[0]:
            best = total, index, scores, modes, plans
    if best is None:
        raise ValueError("No eligible choreography")
    total, index, scores, modes, plans = best
    for i, (section, cue, mode, row, plan) in enumerate(
        zip(show["sections"], show["cues"], modes, rows, plans, strict=True)
    ):
        if mode != cue["left"]:
            cue.update(
                left=mode,
                right=mode,
                speed=1,
                motion="off",
                label=f"{row['role'].title()} · {MODE_LABELS[mode]} {i + 1}",
            )
            section.update(label=cue["label"], motion="off")
            for clip in show["clips"][2 * i : 2 * i + 2]:
                clip.update(mode=mode, speed=1)
        if index:
            section["layers"] = plan
    show["production"] = {
        "version": 1,
        "profile": profile,
        "candidates": candidates,
        "winner": index,
        "rejected": rejected,
        "score": total,
        "baseline": baseline,
        "scores": scores,
        "analysis": rows,
    }
    return show


def dress_live(show, analysis):
    """First play runs in the clock thread. Leave search to the background learner."""
    rng = random.Random(show["artist"] + "|" + show["title"])
    for section, row in zip(show["sections"], analyze(show, analysis), strict=True):
        section["layers"] = layers(row, "cinematic", row["energy"], rng)
    for clip in show["clips"]:
        clip["mode"] = SUBSTITUTE.get(clip["mode"], clip["mode"])
    for i, (cue, section) in enumerate(zip(show["cues"], show["sections"], strict=True)):
        if cue["left"] in SUBSTITUTE:
            label = MODE_LABELS[SUBSTITUTE[cue["left"]]]
            section["label"] = cue["label"] = f'{section["role"].title()} · {label} {i + 1}'
        for side in ("left", "right"):
            cue[side] = SUBSTITUTE.get(cue[side], cue[side])
