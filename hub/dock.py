"""Physical-screen geometry used by the floating ball and its drawer."""

from dataclasses import dataclass

DRAG_PIXELS = 5
SNAP_PIXELS = 40


@dataclass(frozen=True)
class Area:
    left: int
    top: int
    right: int
    bottom: int
    dpi: int = 96

    def px(self, logical):
        return max(1, round(logical * self.dpi / 96))

    @property
    def size(self):
        return self.px(56)


@dataclass(frozen=True)
class Anchor:
    x: int
    y: int
    side: str = ""


def dragged(start, current):
    return sum((a - b) ** 2 for a, b in zip(start, current)) > DRAG_PIXELS ** 2


def clamp(number, start, end):
    return max(start, min(number, max(start, end)))


def initial(area):
    return Anchor(area.right - area.size,
                  round((area.top + area.bottom - area.size) / 2), "right")


def settle(area, point, side=None):
    """Clamp to a work area, with automatic magnetism or one restored edge."""
    x, y = point
    x = clamp(x, area.left, area.right - area.size)
    y = clamp(y, area.top, area.bottom - area.size)
    if side is None:
        left, right = x - area.left, area.right - x - area.size
        side = ("left" if left <= right else "right") if min(left, right) <= SNAP_PIXELS else ""
    if side == "left":
        x = area.left
    elif side == "right":
        x = area.right - area.size
    return Anchor(x, y, side)


def drawer_rect(area, anchor):
    width = min(area.px(420), area.right - area.left)
    height = min(area.px(620), area.bottom - area.top)
    gap = area.px(8)
    inward = anchor.side == "left" or (
        not anchor.side and anchor.x - area.left < width + gap
    )
    left = anchor.x + area.size + gap if inward else anchor.x - width - gap
    top = anchor.y + (area.size - height) // 2
    return (clamp(left, area.left, area.right - width),
            clamp(top, area.top, area.bottom - height), width, height)


def ball_slice(area, anchor, tuck):
    size = area.size
    amount = round((size - area.px(18)) * tuck) if anchor.side else 0
    if anchor.side == "left":
        return (anchor.x, anchor.y), (amount, 0, size, size)
    if anchor.side == "right":
        return (anchor.x + amount, anchor.y), (0, 0, size - amount, size)
    return (anchor.x, anchor.y), (0, 0, size, size)
