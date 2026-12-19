# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Drawing pieces shared by the ground and aviation layouts."""
from __future__ import annotations

import math
import os
from bisect import bisect_right
from dataclasses import dataclass

from PIL import ImageDraw, ImageFont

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
    """A GPS track fitted into a box; draws the dim whole route and the part flown so far."""

    def __init__(self, track: list[tuple[float, float]], box: tuple, pad: int = 14):
        self.box = box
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
        ox = x0 + (x1 - x0 - wx * sc) / 2
        oy = y0 + (y1 - y0 - wy * sc) / 2
        self.px = [(ox + (x - min(xs)) * sc, oy + (max(ys) - y) * sc) for x, y in zip(xs, ys)]

    def draw_base(self, d: ImageDraw.ImageDraw) -> None:
        if len(self.px) > 1:
            d.line(self.px, fill=DIM, width=2, joint="curve")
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
