# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Aviation layout: camera attitude, GS / ALT / VS / TRK / G, and the route.

Along the bottom edge: attitude indicator on the left, five large readouts in
the middle, route on the right. No line graphs.
"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

from .draw import (GAP, GREY, MARGIN_B, MARGIN_X, PANEL, WHITE, YELLOW, W, Route, compass,
                   font)

ROW_H = 260
ATT_W = 280
MAP_W = 300
SKY = (61, 111, 168, 255)
GROUND = (120, 88, 58, 255)
KT, FT, FPM = 1.943844, 3.28084, 196.8504

ATTITUDE_WARNING = """\
WARNING: the attitude indicator is drawn from the GoPro's own sensor fusion, not
an aircraft instrument. It should hold through brief turns, but in a sustained
coordinated turn it may drift toward the cabin floor (reading less bank than
flown). It assumes the camera faces forward, and the direction of roll has not
been verified on real flight footage. Compare it with the horizon in the video
before trusting it. Use --level-at SEC (a moment of level flight or sitting
level on the ground) to zero the mount offset, and --invert-roll if banks show
the wrong way. Altitude is GPS altitude, not pressure altitude, and may be height
above the WGS84 ellipsoid rather than MSL: correct it with --alt-offset FT."""


class AviationRenderer:
    def __init__(self, table: dict, video_w: int, video_h: int, invert_roll: bool = False,
                 alt_offset_ft: float = 0.0, num_font: str | None = None,
                 label_font: str | None = None, satellite: bool = False, **_):
        self.rows = table["rows"]
        self.satellite = satellite
        self.rate = table["rate"]
        self.H = round(W * video_h / video_w)
        self.has_gps = table["has_gps"]
        self.has_att = any("pitch" in r for r in self.rows)
        self.roll_sign = -1 if invert_roll else 1
        self.alt_off = alt_offset_ft
        self.f_big = font("num", 84, num_font)
        self.f_mid = font("num", 30, num_font)
        self.f_lab = font("label", 19, label_font)
        self.f_sm = font("label", 16, label_font)
        self.y0 = self.H - MARGIN_B - ROW_H
        self._build_base(table)

    def _build_base(self, table):
        self.base = Image.new("RGBA", (W, self.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(self.base)
        y0 = self.y0
        # attitude panel
        ax0 = MARGIN_X
        d.rounded_rectangle((ax0, y0, ax0 + ATT_W, y0 + ROW_H), 14, fill=PANEL)
        d.text((ax0 + 20, y0 + 12), "Camera attitude", font=self.f_lab, fill=GREY)
        self.ac = (ax0 + ATT_W // 2, y0 + 136)
        self.R = 86
        cx, cy = self.ac
        # fixed bank scale: ticks at 0, 10, 20, 30, 45, 60 each side
        for a in (0, 10, 20, 30, 45, 60):
            for s in ((1, -1) if a else (1,)):
                ang = math.radians(-90 + s * a)
                r1, r2 = self.R + 4, self.R + (14 if a in (0, 30, 60) else 9)
                d.line((cx + r1 * math.cos(ang), cy + r1 * math.sin(ang),
                        cx + r2 * math.cos(ang), cy + r2 * math.sin(ang)), fill=WHITE, width=3)
        # readouts panel
        mx1 = W - MARGIN_X - MAP_W - GAP
        self.rbox = (ax0 + ATT_W + GAP, y0, mx1, y0 + ROW_H)
        d.rounded_rectangle(self.rbox, 14, fill=PANEL)
        self.cells = ["GS", "ALT", "VS", "TRK", "G"]
        self.cw = (self.rbox[2] - self.rbox[0] - 44) / len(self.cells)
        units = {"GS": "kt", "ALT": "ft GPS", "VS": "fpm", "TRK": "deg", "G": "load"}
        for i, c in enumerate(self.cells):
            x = self.rbox[0] + 22 + i * self.cw
            d.text((x, y0 + 26), c, font=self.f_mid, fill=WHITE)
            d.text((x + d.textlength(c, font=self.f_mid) + 8, y0 + 36), units[c],
                   font=self.f_sm, fill=GREY)
        # map panel
        mbox = (W - MARGIN_X - MAP_W, y0, W - MARGIN_X, y0 + ROW_H)
        d.rounded_rectangle(mbox, 14, fill=PANEL)
        self.route = Route(table["track"], (mbox[0] + 16, y0 + 16, mbox[2] - 16, y0 + ROW_H - 16),
                           sat=self.satellite)
        if self.has_gps:
            self.route.draw_picture(self.base)
            self.route.draw_base(d)
        else:
            d.text((mbox[0] + 24, y0 + 24), "No GPS", font=self.f_mid, fill=GREY)

    def frame(self, f: int) -> Image.Image:
        r = self.rows[min(f, len(self.rows) - 1)]
        im = self.base.copy()
        d = ImageDraw.Draw(im)
        self._attitude(im, d, r)
        gps = self.has_gps and "speed" in r
        vals = {
            "GS": (f"{r['speed'] * KT:.0f}", f"max {r['max_speed'] * KT:.0f}") if gps else None,
            "ALT": (f"{r['alt'] * FT + self.alt_off:,.0f}", "") if gps and r.get("alt") is not None else None,
            "VS": ((f"{_round_vs(r['vs'] * FPM):+,d}".replace("+0", "0"), "")
                   if gps and r.get("vs") is not None else None),
            "TRK": ((f"{r['heading']:03.0f}", compass(r["heading"]))
                    if gps and r.get("heading") is not None else None),
            "G": ((f"{r['g']:.1f}", f"peak {r['g_peak']:.1f}") if "g" in r else None),
        }
        for i, c in enumerate(self.cells):
            x = self.rbox[0] + 22 + i * self.cw
            v = vals[c]
            d.text((x, self.y0 + 78), v[0] if v else "–", font=self.f_big,
                   fill=WHITE if v else GREY)
            if v and v[1]:
                d.text((x, self.y0 + 196), v[1], font=self.f_lab, fill=GREY)
        if gps:
            self.route.draw_progress(d, r["gps_i"])
        elif self.has_gps:
            d.text((self.route.box[0] + 8, self.route.box[1] + 8), "No fix", font=self.f_lab, fill=GREY)
        return im

    def _attitude(self, im: Image.Image, d: ImageDraw.ImageDraw, r: dict) -> None:
        cx, cy = self.ac
        R = self.R
        if "pitch" not in r:
            d.ellipse((cx - R, cy - R, cx + R, cy + R), outline=GREY, width=3)
            d.text((cx - 48, cy - 10), "no data", font=self.f_lab, fill=GREY)
            return
        pitch = r["pitch"]  # + = nose (camera) down
        roll = self.roll_sign * r["roll"]
        ppd = 3.0  # pixels per degree of pitch
        S = 4 * R
        g = Image.new("RGBA", (S, S))
        gd = ImageDraw.Draw(g)
        hy = min(S, max(0.0, S / 2 - pitch * ppd))  # nose down -> horizon moves up; pinned when off the dial
        gd.rectangle((0, 0, S, hy), fill=SKY)
        gd.rectangle((0, hy, S, S), fill=GROUND)
        gd.line((0, hy, S, hy), fill=WHITE, width=3)
        for deg in (-20, -10, 10, 20):
            y = hy - deg * ppd
            half = 26 if abs(deg) == 20 else 18
            gd.line((S / 2 - half, y, S / 2 + half, y), fill=WHITE, width=2)
        g = g.rotate(roll, resample=Image.BICUBIC).crop((R, R, 3 * R, 3 * R))
        mask = Image.new("L", (2 * R, 2 * R), 0)
        ImageDraw.Draw(mask).ellipse((1, 1, 2 * R - 1, 2 * R - 1), fill=255)
        im.paste(g, (cx - R, cy - R), mask)
        d.ellipse((cx - R, cy - R, cx + R, cy + R), outline=(255, 255, 255, 170), width=3)
        # aircraft symbol
        d.line((cx - 56, cy, cx - 16, cy), fill=YELLOW, width=6)
        d.line((cx + 16, cy, cx + 56, cy), fill=YELLOW, width=6)
        d.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=YELLOW)
        # bank pointer, turning with the horizon
        ang = math.radians(-90 - roll)
        tip = (cx + (R - 4) * math.cos(ang), cy + (R - 4) * math.sin(ang))
        side = math.radians(-90 - roll + 90)
        base_c = (cx + (R - 20) * math.cos(ang), cy + (R - 20) * math.sin(ang))
        b1 = (base_c[0] + 8 * math.cos(side), base_c[1] + 8 * math.sin(side))
        b2 = (base_c[0] - 8 * math.cos(side), base_c[1] - 8 * math.sin(side))
        d.polygon([tip, b1, b2], fill=WHITE)
        # numbers
        bank = abs(roll)
        side_txt = "" if bank < 0.5 else (" R" if roll > 0 else " L")  # horizon turned CCW = right bank
        txt = f"pitch {-pitch:+.0f}°   bank {bank:.0f}°{side_txt}"
        d.text((cx - d.textlength(txt, font=self.f_sm) / 2, self.y0 + ROW_H - 26), txt,
               font=self.f_sm, fill=GREY)


def _round_vs(fpm: float) -> int:
    return int(round(fpm / 10.0)) * 10
