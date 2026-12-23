"""Shared RGB output policy for the dashboard, Pi daemon and pixel probes."""


def without_orange(r: int, g: int, b: int) -> tuple[int, int, int]:
    """Collapse the entire open red-to-yellow hue sector onto red.

    Keep peak intensity and saturation, including at the dim end of fades.
    Equal channels (including true yellow, gray and blackout) pass through.
    """
    return (r, b, b) if r > g > b else (r, g, b)


def rgb_bytes(pixels: list[tuple[int, int, int]], order: str) -> bytes:
    """Enforce the palette after compositing and before physical channel ordering."""
    order = order.upper()
    if order not in ("RGB", "RBG", "GRB", "GBR", "BRG", "BGR"):
        order = "RGB"
    a, b, c = ("RGB".index(channel) for channel in order)
    out = bytearray()
    for red, green, blue in pixels:
        color = without_orange(
            max(0, min(255, int(red))),
            max(0, min(255, int(green))),
            max(0, min(255, int(blue))),
        )
        out.extend((color[a], color[b], color[c]))
    return bytes(out)


def _signal_color(pixel):
    """Classify red and blue after the orange filter, ignoring near-white highlights."""
    r, g, b = without_orange(*pixel)
    if r > max(g, b) and 5 * min(g, b) <= 4 * r:
        return "red"
    if b > max(r, g) and 5 * min(r, g) <= 4 * b:
        return "blue"
    return None


class PaletteGuard:
    """Keep one signal color across both strips and through short gaps."""

    def __init__(self):
        self.active = None
        self.last_seen = 0.0

    def apply(self, frames, now):
        colors = {_signal_color(pixel) for frame in frames for pixel in frame}
        colors.discard(None)
        if now - self.last_seen >= 2.0:
            self.active = None
        if not colors:
            return frames
        if self.active is None:
            self.active = "red" if "red" in colors else "blue"
        if self.active in colors:
            self.last_seen = now
        blocked = "blue" if self.active == "red" else "red"
        if blocked not in colors:
            return frames
        # Keep the animation and approximate total channel intensity.
        return [
            [(sum(p) // 3,) * 3 if _signal_color(p) == blocked else p for p in frame]
            for frame in frames
        ]
