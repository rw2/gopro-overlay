# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Drawing pieces shared by the ground and aviation layouts."""
from __future__ import annotations

import math
import os
from bisect import bisect_right
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageStat

from . import satellite

W = 1920  # design width; height follows the video's aspect ratio
MARGIN_X, MARGIN_B, GAP = 48, 44, 24
PANEL = (12, 14, 18, 184)
GREY = (201, 204, 210, 255)
WHITE = (255, 255, 255, 255)
DIM = (255, 255, 255, 90)
TRACK = (255, 138, 122, 255)
YELLOW = (255, 207, 58, 255)

_NUM_FONTS = ["/System/Library/Fonts/Supplemental/DIN Condensed Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf"]
_LABEL_FONTS = ["/System/Library/Fonts/HelveticaNeue.ttc",
                "/System/Library/Fonts/Helvetica.ttc",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]


def font(kind: str, size: int, override: str | None = None):
    paths = _NUM_FONTS if kind == "num" else _LABEL_FONTS
    for p in ([override] if override else []) + paths:
        if p and os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


@dataclass
class Units:
    imperial: bool

    def speed(self, ms):  return ms * (2.236936 if self.imperial else 3.6)
    @property
    def speed_u(self):    return "mph" if self.imperial else "km/h"
    def alt(self, m):     return m * (3.28084 if self.imperial else 1)
    @property
    def alt_u(self):      return "ft" if self.imperial else "m"
    def dist(self, m):    return m / (1609.344 if self.imperial else 1000)
    @property
    def dist_u(self):     return "mi" if self.imperial else "km"
    def temp(self, c):    return c * 9 / 5 + 32 if self.imperial else c
    @property
    def temp_u(self):     return "°F" if self.imperial else "°C"


def compass(deg: float) -> str:
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((deg + 22.5) // 45) % 8]


class Route:
    """A GPS track fitted into a box; draws the dim whole route and the part flown so far.

    With sat, the box is filled with a satellite picture that lines up with the track."""
    MIN_WIDTH = 150.0  # m across the box with a picture; closer in it's only a blur

    def __init__(self, track: list[tuple[float, float]], box: tuple, pad: int = 14, sat: bool = False,
                 scale: int = 1):
        self.box = tuple(round(v) for v in box) if sat else box
        box = self.box
        self.picture = None
        self.scale = scale  # canvas pixels per design pixel
        if not track:
            self.px, self.idx = [], []
            return
        step = max(1, len(track) // 1500)
        self.idx = list(range(0, len(track), step))
        lat0 = math.radians(sum(p[0] for p in track) / len(track))
        xs = [track[i][1] * math.cos(lat0) for i in self.idx]
        ys = [track[i][0] for i in self.idx]
        x0, y0, x1, y1 = box
        wx, wy = max(xs) - min(xs), max(ys) - min(ys)
        span = max(wx, wy, 1e-9)
        sc = min((x1 - x0 - 2 * pad) / max(wx, span * 1e-3), (y1 - y0 - 2 * pad) / max(wy, span * 1e-3))
        if sat:
            sc = min(sc, (x1 - x0) / (self.MIN_WIDTH / 111195))
        ox = x0 + (x1 - x0 - wx * sc) / 2
        oy = y0 + (y1 - y0 - wy * sc) / 2
        self.px = [(ox + (x - min(xs)) * sc, oy + (max(ys) - y) * sc) for x, y in zip(xs, ys)]
        if sat:
            west, north = min(xs) - (ox - x0) / sc, max(ys) + (oy - y0) / sc
            bounds = (west / math.cos(lat0), north - (y1 - y0) / sc,
                      (west + (x1 - x0) / sc) / math.cos(lat0), north)
            self.picture = self._finish(satellite.fetch(bounds, (x1 - x0, y1 - y0)))

    def _finish(self, im: Image.Image) -> Image.Image:
        """Dim a bright picture so the track stands out, add the credit and round the corners."""
        im = Image.alpha_composite(Image.new("RGBA", im.size, (0, 0, 0, 255)), im)  # edge of the coverage
        mean = ImageStat.Stat(im.convert("L")).mean[0]
        im = ImageEnhance.Brightness(im.convert("RGB")).enhance(min(1.0, 85 / max(mean, 1))).convert("RGBA")
        s = self.scale
        f = font("label", 13 * s)
        ImageDraw.Draw(im).text((im.width - 8 * s, im.height - 6 * s), satellite.CREDIT, font=f, fill=WHITE,
                                anchor="rs", stroke_width=s, stroke_fill=(0, 0, 0, 255))
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.width - 1, im.height - 1), 10 * s, fill=255)
        im.putalpha(mask)
        return im

    def draw_picture(self, im: Image.Image) -> None:
        if self.picture:
            im.alpha_composite(self.picture, self.box[:2])

    def draw_base(self, d: ImageDraw.ImageDraw) -> None:
        if len(self.px) > 1:
            d.line(self.px, fill=WHITE if self.picture else DIM, width=2, joint="curve")
        if self.px:
            sx, sy = self.px[0]
            d.ellipse((sx - 6, sy - 6, sx + 6, sy + 6), outline=WHITE, width=3)

    def draw_progress(self, d: ImageDraw.ImageDraw, gps_i: int) -> None:
        if not self.px:
            return
        k = max(0, min(len(self.idx) - 1, bisect_right(self.idx, gps_i) - 1))
        if k > 0:
            d.line(self.px[:k + 1], fill=TRACK, width=4, joint="curve")
        cx, cy = self.px[k]
        d.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), fill=TRACK, outline=WHITE, width=3)
