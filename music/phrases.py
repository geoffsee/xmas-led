"""A repeatable phrase score shared by station playback and the rotation learner."""

import hashlib
from bisect import bisect_right

from effects import MODE_LABELS
from music.midi import compact_title

RED = "e41830"
GREEN = "06bc70"
BLUE = "224ee8"
ICE = "93deff"
WHITE = "f4f8ff"
STYLES = [
    ("seesaw", "off", GREEN, WHITE),
    ("curtain", "off", BLUE, ICE),
    ("gravity", "off", GREEN, RED),
    ("lighttoss", "off", RED, WHITE),
    ("collision", "off", BLUE, WHITE),
    ("fountain", "march", RED, GREEN),
]


def theme(info):
    title = compact_title(info["title"])
    instruments = info.get("instruments", {})
    duration = info["duration"]
    drums = (instruments.get("kick", 0) + instruments.get("snare", 0)) / duration
    density = sum(instruments.values()) / duration
    tempo = len(info["beats"]) * 60 / duration
    if tempo < 85 and drums < 0.6:
        return "starfield", "off", BLUE, ICE
    energy = int(tempo >= 110) + int(drums > 0.6) + int(density > 4)
    seed = hashlib.sha256((info["artist"].casefold() + title).encode()).digest()[0]
    if info.get("partial"):
        return STYLES[seed % len(STYLES)]
    return STYLES[energy + seed % 3]


def boundaries(beats, duration):
    """Prefer four or eight bars. Handle very slow or heavily stretched scores."""
    starts = [0]
    while len(starts) < 128:
        i = starts[-1]
        candidates = [
            j for j in (i + 8, i + 16, i + 32) if j < len(beats) and 4 <= beats[j] - beats[i] <= 10
        ]
        if candidates:
            j = min(candidates, key=lambda k: abs(beats[k] - beats[i] - 8))
        else:
            j = max(i + 1, bisect_right(beats, beats[i] + 8) - 1)
        if j >= len(beats) or duration - beats[j] < 2:
            break
        starts.append(j)
    return starts


def compose(info):
    beats = info["beats"]
    if not beats:
        return []
    motif, motion, a, b = theme(info)
    starts = boundaries(beats, info["duration"])
    cues = []
    quiet = motif == "starfield"
    chorus = 0
    for i, k in enumerate(starts):
        t = beats[k]
        role = next((s["role"] for s in info["sections"] if s["start"] <= t < s["end"]), "verse")
        if i == 0:
            role = "intro"
        elif i == len(starts) - 1:
            role = "outro"
        elif i == len(starts) - 2:
            role = "finale"
        elif i == len(starts) - 3:
            role = "build"
        elif role in ("intro", "outro", "break") and cues[-1]["role"] in ("intro", "break"):
            role = "verse"
        elif i % 5 == 3 and not any(c["role"] == "chorus" for c in cues[-4:]):
            role = "chorus"
        elif role == "chorus" and len(cues) >= 2 and all(c["role"] == "chorus" for c in cues[-2:]):
            role = "verse"
        elif role in ("intro", "outro"):
            role = "break"
        if role == "chorus":
            chorus += 1
        bright = role in ("chorus", "finale")
        choices = (
            ("seesaw", "curtain", "starfield", "jointbreathe")
            if quiet
            else (motif, "gravity", "seesaw", "collision", "freeze", "fountain")
        )
        effect = choices[i % len(choices)]
        if role == "intro":
            effect = "starfield" if quiet else "curtain"
        if role == "break":
            effect = "starfield" if i % 2 else "jointbreathe"
        if role == "build":
            effect = "curtain" if quiet else "freeze"
        if role == "chorus":
            effect = motif if chorus % 2 else ("seesaw" if quiet else "fountain")
        if role == "finale":
            effect = "curtain" if quiet else "grandfinale"
        if role == "outro":
            effect = "tiplantern" if quiet else motif
        if cues and effect == cues[-1]["left"] and role == "verse":
            effect = "seesaw" if effect != "seesaw" else "curtain"
        colors = [a, b]
        cues.append(
            {
                "beat": k,
                "label": f"{role.title()} · {i + 1}",
                "role": role,
                "left": effect,
                "right": effect,
                "colors": colors,
                "parts": "quiet"
                if quiet or role in ("intro", "break", "build")
                else ("together" if bright else ("split", "swap", "answer")[i % 3]),
                "motion": motion if bright else "off",
                "speed": 0.55 if quiet else (min(1.5, 1 + chorus * 0.12) if bright else 0.85),
            }
        )
    return porch_cues(info["artist"], info["title"], cues)


def porch_cues(artist, title, cues):
    """Arrange selected phrases as complete two-pole gestures, leaving rests intact."""
    name = compact_title(title)
    bells = "carolofthebells" in name
    wintry = bells or any(s in name for s in ("snow", "winter", "lastchristmas", "silentnight"))
    seed = hashlib.sha256((artist.casefold() + name).encode()).digest()[0]
    quiet = any(s in name for s in ("silentnight", "oholynight", "christmastimeishere"))
    if quiet:
        verses = ("fireflies", "northernlights", "liquidtransfer", "musicbox")
        hooks = ("northernlights", "dna")
    elif bells:
        verses = ("musicbox", "cradle", "dna", "inversion")
        hooks = ("dna", "portal")
    elif wintry or seed % 4 == 0:
        verses = ("snowball", "inversion", "musicbox", "northernlights")
        hooks = ("avalanche", "portal")
    elif seed % 4 == 1:
        verses = ("cradle", "dna", "musicbox", "liquidtransfer")
        hooks = ("portal", "inversion")
    else:
        verses = ("fireflies", "liquidtransfer", "cradle", "musicbox")
        hooks = ("barbershop", "crackers")
    verse = 0 if bells else seed % len(verses)
    chorus = 0
    for i, cue in enumerate(cues):
        role = cue["role"]
        mode = None
        if role == "verse" and (bells or verse % 3 != 2):
            mode = verses[verse % len(verses)]
        elif role == "chorus":
            if chorus % 3 != 1:
                mode = hooks[(chorus // 2) % 2]
            chorus += 1
        elif role == "build" and bells:
            mode = "freeze"
        elif role == "finale":
            mode = "northernlights" if quiet else hooks[1]
        if bells:
            # A four-note call, rising energy, held breath and a white release.
            if i in (1, 2, 3):
                mode = ("musicbox", "cradle", "dna")[i - 1]
            elif role == "finale":
                mode = "grandfinale"
            elif role == "outro":
                mode = "tiplantern"
        if role == "verse":
            verse += 1
        if mode and (not i or cues[i - 1]["left"] != mode):
            cue.update(left=mode, right=mode, speed=1, motion="off", sweep="off")
            cue["label"] = f"{role.title()} · {MODE_LABELS[mode]} {i + 1}"
    return cues
