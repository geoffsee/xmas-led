"""Candy-cane pole effect renderers.

Modes are split by category:
  classic, helix, pair, atmosphere, shows, porch

Each mode returns a list of (r, g, b) of length ``n``. Pair modes use
``port_idx`` (0 or 1) so two side-by-side poles read as one display.
"""

from __future__ import annotations

import random
from collections.abc import Callable

from effects import atmosphere, classic, helix, pair, porch, shows
from effects.duet import GESTURES
from effects.helpers import Rgb, fresh_fx
from pi.pixel_output import without_orange

EffectFn = Callable[..., list[Rgb]]

MODE_META: tuple[tuple[str, str], ...] = (
    # classic
    ("solid", "Solid"),
    ("candycane", "Candy cane"),
    ("candypulse", "Candy pulse"),
    ("rainbow", "Rainbow"),
    ("plasma", "Plasma"),
    ("comets", "Comets"),
    ("embers", "Embers"),
    ("fire", "Fire"),
    ("sparkle", "Sparkle"),
    ("twinkle", "Twinkle"),
    ("snow", "Snow"),
    ("chase", "Chase"),
    ("theater", "Theater"),
    ("meteor", "Meteor"),
    ("wipe", "Wipe"),
    ("icicle", "Icicle"),
    ("breathe", "Breathe"),
    ("alternate", "Alternate"),
    ("mirror", "Mirror"),
    # helix
    ("spiral", "Spiral"),
    ("doubleribbon", "Double ribbon"),
    ("climbring", "Climb ring"),
    ("fallingring", "Falling ring"),
    ("bounce", "Bounce"),
    ("stackedrings", "Stacked rings"),
    ("unfurl", "Unfurl"),
    ("drain", "Drain"),
    ("tiplantern", "Tip lantern"),
    ("peppermint", "Peppermint"),
    ("candymelt", "Candy melt"),
    ("dirreverse", "Dir reverse"),
    # pair
    ("twins", "Twins"),
    ("counterrotate", "Counter-rotate"),
    ("halfoffset", "Half offset"),
    ("echo", "Echo"),
    ("sharedclimb", "Shared climb"),
    ("sharedfall", "Shared fall"),
    ("seesaw", "Seesaw"),
    ("colorswap", "Color swap"),
    ("palettelock", "Palette lock"),
    ("braid", "Braid"),
    ("mirrorwind", "Mirror wind"),
    ("jointwipe", "Joint wipe"),
    ("jointbreathe", "Joint breathe"),
    ("jointtwinkle", "Joint twinkle"),
    ("marching", "Marching"),
    # atmosphere
    ("aurora", "Aurora"),
    ("candle", "Candle"),
    ("frostbloom", "Frost bloom"),
    ("snowlock", "Snow lock"),
    ("iciclelock", "Icicle lock"),
    ("starfield", "Star field"),
    ("cometpair", "Comet pair"),
    ("meteorpair", "Meteor pair"),
    ("garlandsag", "Garland sag"),
    ("colortide", "Color tide"),
    ("ornament", "Ornament"),
    ("rainbowhelix", "Rainbow helix"),
    ("plasmapair", "Plasma pair"),
    ("rainstick", "Rain stick"),
    # shows
    ("duskintro", "Dusk intro"),
    ("spinup", "Spin-up"),
    ("climbbloom", "Climb bloom"),
    ("palettetour", "Palette tour"),
    ("weatherpass", "Weather pass"),
    ("dawnoutro", "Dawn outro"),
    *GESTURES.items(),
    *porch.LABELS.items(),
)

MODES: tuple[str, ...] = tuple(m for m, _ in MODE_META)
MODE_LABELS: dict[str, str] = dict(MODE_META)

# (group id, label, mode ids) — order matches MODE_META sections.
MODE_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("classic", "Classic", MODES[:19]),
    ("helix", "Helix", MODES[19:31]),
    ("pair", "Pair", MODES[31:46]),
    ("atmosphere", "Atmosphere", MODES[46:60]),
    ("shows", "Shows", MODES[60 : -len(porch.LABELS)]),
    ("porch", "Porch", tuple(porch.LABELS)),
)
MODE_CATEGORY: dict[str, str] = {
    mode: group for group, _label, modes in MODE_GROUPS for mode in modes
}

RENDERERS: dict[str, EffectFn] = {}
RENDERERS.update(classic.RENDERERS)
RENDERERS.update(helix.RENDERERS)
RENDERERS.update(pair.RENDERERS)
RENDERERS.update(atmosphere.RENDERERS)
RENDERERS.update(shows.RENDERERS)
RENDERERS.update(porch.RENDERERS)


def render_effect(
    mode: str,
    n: int,
    t: float,
    speed: float,
    port_idx: int,
    solid: Rgb,
    fx: dict | None = None,
    rng: random.Random | None = None,
) -> list[Rgb]:
    """Render one frame for ``mode`` onto an ``n``-pixel strip."""
    if n < 1:
        return []
    s = max(0.15, float(speed))
    tt = t * s
    scratch = fx if fx is not None else fresh_fx()
    rand = rng if rng is not None else random.Random()
    fn = RENDERERS.get(mode, classic.solid)
    return [without_orange(*pixel) for pixel in fn(n, tt, s, port_idx, solid, scratch, rand)]


__all__ = [
    "MODES",
    "MODE_LABELS",
    "MODE_META",
    "RENDERERS",
    "fresh_fx",
    "render_effect",
]
