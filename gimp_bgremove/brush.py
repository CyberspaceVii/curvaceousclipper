"""Full-resolution, undoable alpha-mask brush engine (no ML dependencies)."""
from __future__ import annotations

import math
import cairo


class MaskDocument:
    def __init__(self, width: int, height: int, mask: bytes, rgba: bytes):
        if len(mask) != width * height or len(rgba) != width * height * 4:
            raise ValueError("Mask or source dimensions do not match")
        self.width = width
        self.height = height
        self.rgba = rgba
        self.stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, width)
        self.pixels = bytearray(self.stride * height)
        self.surface = cairo.ImageSurface.create_for_data(self.pixels, cairo.FORMAT_A8, width, height, self.stride)
        self.original = mask
        self.undo_stack: list[bytes] = []
        self.redo_stack: list[bytes] = []
        self.history_limit = max(1, min(30, (64 * 1024 * 1024) // max(1, len(self.pixels))))
        self._load(mask)

    def _load(self, alpha: bytes) -> None:
        self.surface.flush()
        for y in range(self.height):
            self.pixels[y * self.stride:y * self.stride + self.width] = alpha[y * self.width:(y + 1) * self.width]
        self.surface.mark_dirty()

    def alpha(self) -> bytes:
        self.surface.flush()
        if self.stride == self.width:
            return bytes(self.pixels)
        return b"".join(self.pixels[y * self.stride:y * self.stride + self.width] for y in range(self.height))

    def begin_stroke(self) -> None:
        self.undo_stack.append(self.alpha())
        if len(self.undo_stack) > self.history_limit:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def undo(self) -> None:
        if self.undo_stack:
            self.redo_stack.append(self.alpha())
            self._load(self.undo_stack.pop())

    def redo(self) -> None:
        if self.redo_stack:
            self.undo_stack.append(self.alpha())
            self._load(self.redo_stack.pop())

    def reset(self) -> None:
        self.begin_stroke()
        self._load(self.original)

    def invert(self) -> None:
        self.begin_stroke()
        self._load(self.undo_stack[-1].translate(bytes(range(255, -1, -1))))

    def dab(self, x: float, y: float, radius: float, hardness: float, opacity: float,
            restore: bool, smart: bool = False, sensitivity: float = 0.5) -> None:
        radius = max(radius, 0.5)
        hardness = min(max(hardness, 0.0), 1.0)
        opacity = min(max(opacity, 0.0), 1.0)
        if smart:
            self._smart_dab(x, y, radius, hardness, opacity, restore, sensitivity)
            return
        context = cairo.Context(self.surface)
        context.set_operator(cairo.OPERATOR_OVER if restore else cairo.OPERATOR_DEST_OUT)
        if hardness >= 0.999:
            context.set_source_rgba(1, 1, 1, opacity)
        else:
            gradient = cairo.RadialGradient(x, y, radius * hardness, x, y, radius)
            gradient.add_color_stop_rgba(0, 1, 1, 1, opacity)
            gradient.add_color_stop_rgba(1, 1, 1, 1, 0)
            context.set_source(gradient)
        context.arc(x, y, radius, 0, math.tau)
        context.fill()

    def line(self, start: tuple[float, float], end: tuple[float, float], radius: float,
             hardness: float, opacity: float, restore: bool, smart: bool = False,
             sensitivity: float = 0.5) -> None:
        dx, dy = end[0] - start[0], end[1] - start[1]
        steps = max(1, math.ceil(math.hypot(dx, dy) / max(1.0, radius * 0.35)))
        for index in range(1, steps + 1):
            t = index / steps
            self.dab(start[0] + t * dx, start[1] + t * dy, radius, hardness, opacity, restore, smart, sensitivity)

    def _smart_dab(self, x: float, y: float, radius: float, hardness: float, opacity: float,
                   restore: bool, sensitivity: float) -> None:
        """Color-guided brush: attenuate edits across local color boundaries."""
        sx, sy = int(x), int(y)
        if not (0 <= sx < self.width and 0 <= sy < self.height):
            return
        self.surface.flush()
        seed = (sy * self.width + sx) * 4
        sr, sg, sb = self.rgba[seed:seed + 3]
        tolerance = 18 + (1 - min(max(sensitivity, 0), 1)) * 150
        tolerance_squared = tolerance * tolerance
        inner = radius * hardness
        outer = max(radius - inner, 0.01)
        radius_squared = radius * radius
        target = 255 if restore else 0
        for py in range(max(0, int(y - radius)), min(self.height, math.ceil(y + radius))):
            vertical_squared = (py + 0.5 - y) ** 2
            for px in range(max(0, int(x - radius)), min(self.width, math.ceil(x + radius))):
                d2 = (px + 0.5 - x) ** 2 + vertical_squared
                if d2 >= radius_squared:
                    continue
                offset = (py * self.width + px) * 4
                r, g, b = self.rgba[offset:offset + 3]
                color_distance = ((r - sr) ** 2 + (g - sg) ** 2 + (b - sb) ** 2) / 3
                color_weight = max(0, 1 - color_distance / tolerance_squared)
                radial_weight = min(1, (radius - math.sqrt(d2)) / outer)
                weight = opacity * color_weight * radial_weight
                pos = py * self.stride + px
                self.pixels[pos] = round(self.pixels[pos] + (target - self.pixels[pos]) * weight)
        self.surface.mark_dirty()
