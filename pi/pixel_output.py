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
