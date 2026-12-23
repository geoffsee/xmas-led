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

    def __init__(self, separation=2.0):
        self.separation = separation
        self.active = None
        self.last_seen = 0.0

    def apply(self, frames, now):
        colors = {_signal_color(pixel) for frame in frames for pixel in frame}
        colors.discard(None)
        if now - self.last_seen >= self.separation:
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


class GentleOutput:
    """Average rapid inputs and interpolate both strips on one slow clock.

    These bounds apply to RGB commands only. They cannot measure LED driver
    flicker, optical brightness or the viewer's field of view.
    """

    PERIOD = 0.6
    CEILING = 80

    def __init__(self):
        self.palette = PaletteGuard(2.0 + 2 * self.PERIOD)
        self.clock = 0.0
        self.final_palette = PaletteGuard()
        self.now = None
        self.elapsed = 0.0
        self.start = []
        self.target = []
        self.sums = []
        self.samples = 0

    @classmethod
    def _soften(cls, frame):
        # Average neighboring pixels to reduce contrast of narrow repeating bands.
        result = []
        for i in range(len(frame)):
            region = frame[max(i - 2, 0) : i + 3]
            r, g, b = (
                max(0, min(cls.CEILING, round(sum(c) * cls.CEILING / (255 * len(region)))))
                for c in zip(*region, strict=True)
            )
            # Limit saturated reds, including during the fade from black.
            if r > max(g, b):
                g = b = max((3 * r + 4) // 5, min(g, b))
            elif b >= r > g:
                g = r
            result.append(without_orange(r, g, b))
        return result

    def apply(self, frames, now, *, off=()):
        # Clamp elapsed time after a stall. Never jump ahead to catch up.
        dt = 0 if self.now is None else max(0, min(0.05, now - self.now))
        self.now = now
        self.elapsed += dt
        self.clock += dt
        if len(self.start) != len(frames):
            self.start = [[] for _ in frames]
            self.target = [[] for _ in frames]
            self.sums = [[] for _ in frames]
        for p, frame in enumerate(frames):
            if p in off or len(self.start[p]) != len(frame):
                black = [(0, 0, 0)] * len(frame)
                self.start[p] = self.target[p] = self.sums[p] = black
            if p not in off:
                self.sums[p] = [
                    (r + x, g + y, b + z)
                    for (r, g, b), (x, y, z) in zip(self.sums[p], frame, strict=True)
                ]
        self.samples += 1
        if self.elapsed >= self.PERIOD:
            targets = []
            for totals in self.sums:
                targets.append(
                    self._soften(
                        [
                            (r / self.samples, g / self.samples, b / self.samples)
                            for r, g, b in totals
                        ]
                    )
                )
            self.start = self.target
            self.target = self.palette.apply(targets, self.clock)
            self.sums = [[(0, 0, 0)] * len(f) for f in frames]
            self.elapsed = 0
            self.samples = 0
        u = self.elapsed / self.PERIOD
        output = []
        for left, right in zip(self.start, self.target, strict=True):
            line = []
            for (r, g, b), (x, y, z) in zip(left, right, strict=True):
                # Route red/green changes through neutral to avoid both orange
                # and a sudden channel drop from clipping an orange crossfade.
                w = u * u * (3 - 2 * u)
                if (r > g and y > x) or (x > y and g > r):
                    neutral = (r + g + b + x + y + z) // 6
                    if u < 0.5:
                        x = y = z = neutral
                        w *= 2
                    else:
                        r = g = b = neutral
                        w = 2 * w - 1
                a = round(r + w * (x - r))
                c = round(g + w * (y - g))
                d = round(b + w * (z - b))
                if a > max(c, d):
                    c = d = max((3 * a + 4) // 5, min(c, d))
                line.append(without_orange(a, c, d))
            output.append(line)
        return self.final_palette.apply(output, self.clock)
