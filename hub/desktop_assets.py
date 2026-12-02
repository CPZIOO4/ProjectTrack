"""Small native surfaces rendered at the display's physical scale."""

import math
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

COLORS = {
    "NEED_ACTION": (255, 126, 138), "IDLE": (255, 206, 125), "RUNNING": (118, 224, 173),
    "PENDING": (185, 190, 248), "OFFLINE": (146, 162, 185),
}


@lru_cache(maxsize=24)
def font(size):
    windows = os.environ.get("WINDIR")
    if windows:
        try:
            return ImageFont.truetype(str(Path(windows) / "Fonts" / "segoeuib.ttf"), size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def mark(draw, scale, color):
    for left, top in ((19, 29), (26, 23), (33, 17)):
        draw.rounded_rectangle(tuple(round(value * scale) for value in (left, top, left + 4, 38)),
                               radius=round(1.8 * scale), fill=color)


def app_icon(size, color=(190, 199, 255)):
    im = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(im)
    scale = size / 56
    draw.rounded_rectangle((1, 1, size - 2, size - 2), radius=round(size * .23),
                           fill=(28, 36, 52), outline=(78, 90, 133), width=max(1, round(scale)))
    mark(draw, scale, color)
    return im


def ball_image(size, need, idle, state, phase):
    scale = 2 * size / 56
    im = Image.new("RGBA", (size * 2, size * 2))
    draw = ImageDraw.Draw(im)

    def units(*values):
        return tuple(round(value * scale) for value in values)

    color = COLORS[state]
    intensity = .69 + .23 * math.sin(phase * math.pi / 18)
    draw.ellipse(units(1, 1, 55, 55), fill=(*color, round(70 * intensity)))
    draw.ellipse(units(3, 3, 53, 53), fill=(25, 33, 47), outline=(*color, round(232 * intensity)),
                 width=max(2, round(1.8 * scale)))
    slots = [(number, COLORS[key]) for key, number in (("NEED_ACTION", need), ("IDLE", idle)) if number]
    if slots:
        for index, (count, tint) in enumerate(slots):
            y = 28 if len(slots) == 1 else (21 if index == 0 else 35)
            draw.ellipse(units(14, y - 2, 18, y + 2), fill=tint)
            draw.text(units(31, y), "99+" if count > 99 else str(count), fill=tint,
                      anchor="mm", font=font(round((13 if len(slots) == 2 else 16) * scale)))
    else:
        mark(draw, scale, color)
    return im.resize((size, size), Image.Resampling.LANCZOS)
