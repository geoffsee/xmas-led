"""Musical metadata for existing effects.

``MODE_META`` only carries a display name. The compiler uses a small explicit
role map. Everything else gets a category default so an agent can see, for
each effect, the energy, motion, and roles it is meant for.
"""

from __future__ import annotations

from typing import Any

from effects import MODE_CATEGORY, MODES

# The compiler walks these pools. A role is a job, not one effect: the first
# chorus is the paired hit, and every later section takes the next pair so a
# song moves through the board instead of repeating three stripes.
ROLE_POOLS: dict[str, tuple[tuple[str, str], ...]] = {
    "intro": (
        ("duskintro", "starfield"),
        ("tiplantern", "candle"),
        ("aurora", "frostbloom"),
        ("ornament", "garlandsag"),
    ),
    "verse": (
        ("chase", "twinkle"),
        ("spiral", "snow"),
        ("meteor", "icicle"),
        ("theater", "embers"),
        ("comets", "sparkle"),
        ("doubleribbon", "mirror"),
        ("bounce", "fire"),
        ("wipe", "snowlock"),
        ("cometpair", "meteorpair"),
        ("candycane", "candypulse"),
    ),
    "chorus": (
        ("counterrotate", "counterrotate"),
        ("colorswap", "colorswap"),
        ("braid", "braid"),
        ("marching", "marching"),
        ("palettelock", "palettelock"),
        ("rainbowhelix", "plasmapair"),
        ("peppermint", "candymelt"),
        ("twins", "echo"),
        ("mirrorwind", "halfoffset"),
        ("rainbow", "plasma"),
    ),
    "build": (
        ("sharedclimb", "spinup"),
        ("climbbloom", "unfurl"),
        ("climbring", "stackedrings"),
        ("dirreverse", "palettetour"),
    ),
    "break": (
        ("candle", "aurora"),
        ("snowlock", "iciclelock"),
        ("garlandsag", "ornament"),
        ("breathe", "starfield"),
        ("weatherpass", "frostbloom"),
        ("seesaw", "jointbreathe"),
    ),
    "outro": (
        ("dawnoutro", "drain"),
        ("fallingring", "tiplantern"),
        ("sharedfall", "candle"),
        ("colortide", "ornament"),
    ),
    "phrase": (
        ("twins", "halfoffset"),
        ("seesaw", "alternate"),
        ("mirrorwind", "jointwipe"),
        ("dirreverse", "echo"),
        ("palettetour", "colortide"),
    ),
}

# First entry of each pool. Callers that want one representative pair use this.
ROLE_MODES: dict[str, tuple[str, str]] = {role: pool[0] for role, pool in ROLE_POOLS.items()}

# Clip tints. Pair modes that draw their own red and white ignore these.
# Tinted modes (chase, meteor, braid, candle) would otherwise inherit a white picker.
ROLE_COLORS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "intro": ((200, 150, 48), (18, 96, 70)),
    "verse": ((196, 36, 32), (20, 110, 58)),
    "chorus": ((196, 36, 32), (200, 198, 186)),
    "build": ((200, 150, 48), (196, 36, 32)),
    "break": ((140, 176, 200), (200, 150, 48)),
    "outro": ((18, 96, 70), (200, 150, 48)),
    "phrase": ((196, 36, 32), (200, 150, 48)),
}

def modes_for(
    role: str,
    occurrence: int,
    seed: int,
    allowed: set[str] | frozenset[str] | tuple[str, ...],
) -> tuple[str, str]:
    """Pick the lane pair for this occurrence of a role.

    The first chorus is always counter-rotate when that mode is allowed, so a
    hit still reads as one gesture. Later sections advance through the pool.
    """
    allowed_set = set(allowed)
    pool = ROLE_POOLS.get(role) or ROLE_POOLS["phrase"]
    usable = [pair for pair in pool if pair[0] in allowed_set and pair[1] in allowed_set]
    if not usable:
        return ("candycane", "halfoffset")
    if (
        role == "chorus"
        and occurrence == 0
        and ("counterrotate", "counterrotate") in usable
    ):
        return ("counterrotate", "counterrotate")
    return usable[(int(occurrence) + int(seed)) % len(usable)]


def colors_for(role: str, occurrence: int) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Port colors for a section. Odd occurrences trade poles."""
    pair = ROLE_COLORS.get(role) or ROLE_COLORS["phrase"]
    if int(occurrence) % 2:
        return pair[1], pair[0]
    return pair


ROLE_SPEED: dict[str, float] = {
    "chorus": 1.15,
    "verse": 0.9,
    "build": 1.05,
    "break": 0.55,
    "intro": 0.7,
    "outro": 0.6,
    "phrase": 0.85,
}

_CATEGORY_DEFAULTS: dict[str, dict[str, Any]] = {
    "classic": {
        "energy": [0.35, 0.8],
        "motion": "linear",
        "direction": "along",
        "symmetry": "independent",
        "color": "tinted",
        "roles": ["verse"],
        "sync": "section",
    },
    "helix": {
        "energy": [0.4, 0.9],
        "motion": "helical",
        "direction": "along",
        "symmetry": "independent",
        "color": "tinted",
        "roles": ["build", "verse"],
        "sync": "section",
    },
    "pair": {
        "energy": [0.45, 1.0],
        "motion": "opposed",
        "direction": "opposed",
        "symmetry": "pair",
        "color": "tinted",
        "roles": ["chorus", "phrase"],
        "sync": "section",
    },
    "atmosphere": {
        "energy": [0.0, 0.45],
        "motion": "gentle",
        "direction": "still",
        "symmetry": "pair",
        "color": "tinted",
        "roles": ["intro", "break", "outro"],
        "sync": "section",
    },
    "shows": {
        "energy": [0.2, 0.7],
        "motion": "programmed",
        "direction": "along",
        "symmetry": "pair",
        "color": "fixed",
        "roles": ["phrase"],
        "sync": "section",
    },
}

_OVERRIDES: dict[str, dict[str, Any]] = {
    "counterrotate": {"energy": [0.6, 1.0], "roles": ["chorus"], "motion": "opposed"},
    "braid": {"energy": [0.55, 0.95], "roles": ["chorus"], "motion": "opposed"},
    "chase": {"energy": [0.4, 0.85], "roles": ["verse"], "motion": "linear", "sync": "accent"},
    "twinkle": {"energy": [0.15, 0.55], "roles": ["verse", "break"], "motion": "gentle"},
    "sharedclimb": {"energy": [0.5, 0.9], "roles": ["build"], "direction": "up"},
    "candle": {"energy": [0.0, 0.3], "roles": ["break"], "motion": "gentle"},
    "aurora": {"energy": [0.1, 0.4], "roles": ["intro"], "motion": "gentle"},
    "breathe": {"energy": [0.05, 0.35], "roles": ["outro"], "motion": "gentle"},
    "twins": {"energy": [0.3, 0.7], "roles": ["phrase"], "symmetry": "pair"},
    "candycane": {"energy": [0.3, 0.6], "roles": ["verse"], "color": "fixed"},
}


def suitability(mode: str) -> dict[str, Any]:
    category = MODE_CATEGORY.get(mode, "classic")
    meta = dict(_CATEGORY_DEFAULTS.get(category, _CATEGORY_DEFAULTS["classic"]))
    meta.update(_OVERRIDES.get(mode, {}))
    meta["mode"] = mode
    meta["category"] = category
    return meta


def suitability_table() -> list[dict[str, Any]]:
    return [suitability(mode) for mode in MODES]
