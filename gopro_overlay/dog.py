# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Dog layout, for a camera hanging from the collar.

His muzzle fills the top centre of the picture when he sniffs, so the panels
stay in the corners. Dogs see blues and yellows best, so those are the accents.
The speed and trail panels appear only if there was a GPS fix while the camera
was on the dog.
"""
from __future__ import annotations

import math
import os

from PIL import Image, ImageDraw

from .draw import GREY, MARGIN_B, MARGIN_X, WHITE, YELLOW, W, Route, Units, font

PANEL = (12, 14, 18, 216)  # darker than the other layouts: snow shows through
BLUE = (92, 160, 255, 255)
DIM_BLUE = (48, 82, 134, 255)
TOP = 44
SS = 2  # draw at twice the size, then shrink, for smooth curves
LEFT_W, RIGHT_W, BOX_W, BOX_H = 430, 606, 460, 320
MPH = 2.236936
ZONES = [("sniff", 0, 2), ("walk", 2, 5), ("trot", 5, 12), ("zoom", 12, 25)]  # mph
SHAKE_BANNER = 3.0   # s a shake stays on screen
BARK_BANNER = 1.5    # s
SERIOUS_SNIFF = 5.0  # s before a sniff gets a banner
_ROUND = "/System/Library/Fonts/Supplemental/Arial Rounded Bold.ttf"


def _clock(t: float) -> str:
    t = int(t)
    h, m, s = t // 3600, t % 3600 // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _zone(mph: float) -> int:
    return next((i for i, (_, _, hi) in enumerate(ZONES) if mph < hi), len(ZONES) - 1)


class DogRenderer:
    def __init__(self, table: dict, video_w: int, video_h: int, imperial: bool = True,
                 num_font: str | None = None, label_font: str | None = None, satellite: bool = False):
        self.rows = table["rows"]
        self.rate = table["rate"]
        self.u = Units(imperial)
        self.H = round(W * video_h / video_w)
        self.y0 = self.H - MARGIN_B - BOX_H
        num = num_font or (_ROUND if os.path.exists(_ROUND) else None)
        self.f = {n: font("num", n * SS, num) for n in (24, 26, 34, 36, 46, 66)}
        self.f_lab = font("label", 20 * SS, label_font)

        # a sensor the camera doesn't have must not read as "he never did it"
        self.knows = {"barks": table.get("has_sound", True), "shakes": table.get("has_gyro", True),
                      "sniffs": table.get("has_tilt", True)}
        ev = table.get("events", [])
        self.sniffs = [e for e in ev if e["kind"] == "sniff"]
        self.shakes = [e for e in ev if e["kind"] == "shake"]
        self.barks = [e for e in ev if e["kind"] == "bark"]
        self.still = [e for e in ev if e["kind"] in ("still", "overboard")]
        # once the camera is off the dog, its GPS says nothing about him
        off = [(e["start"], e["end"]) for e in ev if e["kind"] == "overboard"]
        self.on_dog = [not any(a <= r["t"] <= b for a, b in off) for r in self.rows]
        fixes = [r for r, on in zip(self.rows, self.on_dog) if on and "speed" in r]
        self.has_gps = bool(fixes)
        self.route = None
        if fixes:
            track = table["track"][:fixes[-1]["gps_i"] + 1]
            x0 = W - MARGIN_X - BOX_W
            self.route = Route(track, tuple(v * SS for v in (x0 + 20, self.y0 + 60, W - MARGIN_X - 20,
                                                            self.y0 + BOX_H - 46)), pad=14 * SS,
                               sat=satellite, scale=SS)
            self._trail_marks()
        self._cache: tuple = (None, None)

    # ---- helpers ------------------------------------------------------
    def _text(self, d, x, y, t, f, fill=WHITE, anchor="la"):
        d.text((x * SS, y * SS), t, font=f, fill=fill, anchor=anchor)

    def _panel(self, d, x, y, w, h):
        d.rounded_rectangle((x * SS, y * SS, (x + w) * SS, (y + h) * SS), 22 * SS, fill=PANEL)

    def _paw(self, d, x, y, r, ang, fill):
        """A paw print centred on (x, y) in canvas pixels, toes pointing up when ang is 0."""
        ca, sa = math.cos(ang), math.sin(ang)
        for a, b, q in ((0, .35, .55), (-.72, -.22, .25), (-.27, -.68, .27), (.27, -.68, .27), (.72, -.22, .25)):
            px, py = x + r * (a * ca - b * sa), y + r * (a * sa + b * ca)
            d.ellipse((px - q * r, py - q * r, px + q * r, py + q * r), fill=fill)

    def _row(self, t: float) -> dict:
        return self.rows[min(len(self.rows) - 1, max(0, round(t * self.rate)))]

    def _trail_marks(self):
        """Evenly spaced paw prints along the route, and where each sniff happened."""
        rt = self.route
        self.paws, gone, side = [], 0.0, 1
        for k in range(1, len(rt.px)):
            (ax, ay), (bx, by) = rt.px[k - 1], rt.px[k]
            gone += math.hypot(bx - ax, by - ay)
            if gone >= 20 * SS:
                gone, side = 0.0, -side
                h = math.atan2(by - ay, bx - ax)
                self.paws.append((rt.idx[k], bx - side * 5 * SS * math.sin(h),
                                  by + side * 5 * SS * math.cos(h), h + math.pi / 2))
        self.dots = []
        for e in self.sniffs:
            r = self._row(e["start"])
            if "gps_i" in r:
                self.dots.append((r["gps_i"], *self._at(r["gps_i"])))

    def _at(self, gps_i: int) -> tuple[float, float]:
        step = self.route.idx[1] if len(self.route.idx) > 1 else 1
        return self.route.px[min(len(self.route.px) - 1, gps_i // step)]

    # ---- what is he up to ---------------------------------------------
    def status(self, t: float) -> dict:
        """Mode, banner and counts at time t."""
        off = next((e for e in self.still if e["kind"] == "overboard" and e["start"] <= t <= e["end"]), None)
        still = next((e for e in self.still if e["kind"] == "still" and e["start"] <= t <= e["end"]), None)
        shake = next((e for e in self.shakes if e["start"] <= t <= e["end"] + SHAKE_BANNER), None)
        sniff = next((e for e in self.sniffs if e["start"] <= t <= e["end"]), None)
        worn = t - sum(max(0.0, min(t, e["end"]) - e["start"]) for e in self.still if e["kind"] == "overboard"
                       and e["start"] < t)
        nose = sum(min(t, e["end"]) - e["start"] for e in self.sniffs if e["start"] < t)
        barks = [e for e in self.barks if e["start"] <= t]
        r = self._row(t)
        banner = None
        if off:
            mode = "OVERBOARD"
        elif shake and t <= shake["end"]:
            mode = "SHAKING"
        elif still:
            mode = "HOLDING STILL"
        elif sniff:
            mode = "SNIFFING"
        elif r.get("standing"):
            mode = "HOLDING STILL"
        elif "speed" in r:
            mode = ("MOSEYING", "WALKING", "TROTTING", "ZOOMIES")[_zone(r["speed"] * MPH)]
        else:
            mode = "ON PATROL"
        if off:
            banner = ("CAMERA OVERBOARD", f"fell off at {_clock(off['start'])}")
        elif shake:
            banner = ("SHAKE IT OFF", f"{shake['hz']:.0f} shakes a second, peak {shake['peak']:,.0f}°/s")
        elif barks and t <= barks[-1]["end"] + BARK_BANNER:
            banner = ("WOOF!", f"bark number {len(barks)}")
        elif sniff and t - sniff["start"] >= SERIOUS_SNIFF:
            banner = ("SERIOUS SNIFF", f"nose down for {t - sniff['start']:.0f} s")
        return {"mode": mode, "banner": banner, "worn": worn, "barks": len(barks),
                "shakes": sum(e["start"] <= t for e in self.shakes),
                "sniffs": sum(e["start"] <= t for e in self.sniffs),
                "nose_pct": 100 * nose / worn if worn > 0 else 0.0}

    # ---- per frame ----------------------------------------------------
    def frame(self, f: int) -> Image.Image:
        f = min(f, len(self.rows) - 1)
        r = self.rows[f]
        s = self.status(r["t"])
        gps = r if self.on_dog[f] and "speed" in r else None
        # most frames look the same as the one before; don't draw those again
        key = (s["mode"], s["banner"], int(s["worn"]), s["barks"], s["shakes"], s["sniffs"], round(s["nose_pct"]),
               gps and (round(gps["speed"], 2), gps["gps_i"]))
        if key != self._cache[0]:
            self._cache = (key, self._draw(s, gps))
        return self._cache[1]

    def _draw(self, s: dict, gps: dict | None) -> Image.Image:
        im = Image.new("RGBA", (W * SS, self.H * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        x = MARGIN_X
        self._panel(d, x, TOP, LEFT_W, 120)
        self._paw(d, (x + 58) * SS, (TOP + 62) * SS, 34 * SS, -.25, YELLOW)
        f_mode = self.f[46] if len(s["mode"]) < 11 else self.f[36]
        self._text(d, x + 112, TOP + 44, s["mode"], f_mode, YELLOW, "lm")
        self._text(d, x + 112, TOP + 78, f"{_clock(s['worn'])} walk = {_clock(int(s['worn']) * 7)} dog time",
                   self.f_lab, GREY)
        if s["banner"]:
            self._panel(d, x, TOP + 136, LEFT_W, 100)
            self._text(d, x + 24, TOP + 150, s["banner"][0], self.f[34])
            self._text(d, x + 24, TOP + 196, s["banner"][1], self.f_lab, GREY)
        x = W - MARGIN_X - RIGHT_W
        self._panel(d, x, TOP, RIGHT_W, 120)
        for i, (v, lab, c) in enumerate(((s["barks"] if self.knows["barks"] else "–", "barks", WHITE),
                                         (s["shakes"] if self.knows["shakes"] else "–", "shakes", WHITE),
                                         (s["sniffs"] if self.knows["sniffs"] else "–", "sniffs", WHITE),
                                         (f"{s['nose_pct']:.0f}%" if self.knows["sniffs"] else "–", "nose down", WHITE),
                                         ("100%", "good boy", YELLOW))):
            cx = x + 64 + i * 119
            self._text(d, cx, TOP + 20, str(v), self.f[36], c, "ma")
            self._text(d, cx, TOP + 78, lab, self.f_lab, GREY, "ma")
        if self.has_gps:
            self._speed(d, gps)
            self._trail(im, d, gps)
        return im.resize((W, self.H), Image.LANCZOS)

    def _speed(self, d, gps):
        x, y = MARGIN_X, self.y0
        self._panel(d, x, y, BOX_W, BOX_H)
        cx, cy, R = x + BOX_W / 2, y + 232, 150
        mph = gps["speed"] * MPH if gps else None
        on = _zone(mph) if gps else None
        for i, (name, _, _) in enumerate(ZONES):
            d.arc(((cx - R) * SS, (cy - R) * SS, (cx + R) * SS, (cy + R) * SS), 182 + 45 * i, 223 + 45 * i,
                  fill=YELLOW if i == on else DIM_BLUE, width=26 * SS)
            a = math.radians(202.5 + 45 * i)
            self._text(d, cx + (R + 42) * math.cos(a), cy + (R + 24) * math.sin(a), name, self.f_lab,
                       YELLOW if i == on else GREY, "mm")
        if not gps:
            self._text(d, cx, cy - 10, "No GPS fix", self.f[26], GREY, "mm")
            return
        _, lo, hi = ZONES[on]
        a = math.radians(180 + 45 * (on + min(1.0, (mph - lo) / (hi - lo))))
        self._paw(d, (cx + (R - 13) * math.cos(a)) * SS, (cy + (R - 13) * math.sin(a)) * SS, 19 * SS,
                  a + math.pi / 2, WHITE)
        self._text(d, cx, cy - 74, f"{self.u.speed(gps['speed']):.1f}", self.f[66], WHITE, "ma")
        self._text(d, cx, cy + 4, self.u.speed_u, self.f[24], WHITE, "ma")
        self._text(d, cx, cy + 46, f"top zoom {self.u.speed(gps['max_speed']):.1f}", self.f_lab, GREY, "ma")

    def _trail(self, im, d, gps):
        x, y = W - MARGIN_X - BOX_W, self.y0
        self._panel(d, x, y, BOX_W, BOX_H)
        self._text(d, x + 24, y + 18, "Sniff trail", self.f[26])
        self.route.draw_picture(im)
        if len(self.route.px) > 1:
            d.line(self.route.px, fill=WHITE if self.route.picture else DIM_BLUE, width=3 * SS, joint="curve")
        d.ellipse([v * SS for v in (x + 25, y + 287, x + 37, y + 299)], fill=YELLOW)
        self._text(d, x + 46, y + 282, "sniffed here", self.f_lab, GREY)
        if not gps:
            return
        self._text(d, x + BOX_W - 24, y + 18, f"{self.u.dist(gps['dist']):.2f} {self.u.dist_u}",
                   self.f[26], WHITE, "ra")
        for i, px, py, ang in self.paws:
            if i <= gps["gps_i"]:
                self._paw(d, px, py, 7 * SS, ang, BLUE)
        for i, px, py in self.dots:
            if i <= gps["gps_i"]:
                d.ellipse((px - 7 * SS, py - 7 * SS, px + 7 * SS, py + 7 * SS), fill=YELLOW,
                          outline=PANEL, width=2 * SS)
        px, py = self._at(gps["gps_i"])
        d.ellipse((px - 12 * SS, py - 12 * SS, px + 12 * SS, py + 12 * SS), fill=WHITE, outline=BLUE, width=4 * SS)
