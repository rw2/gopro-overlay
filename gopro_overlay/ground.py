# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Ground layout: a GPS panel and whole-clip graphs along the bottom edge.

Layout is designed on a 1920-px-wide canvas whose height follows the video's
aspect ratio; everything is anchored to the bottom so any landscape ratio works.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from PIL import Image, ImageDraw

from .draw import (DIM, GAP, GREY, MARGIN_B, MARGIN_X, PANEL, TRACK, WHITE, W, Route, Units,
                   compass, font)

ROW_H = 210
GPS_W = 640


@dataclass
class Graph:
    key: str
    label: str
    color: tuple
    conv: Callable[[float], float]
    digits: int
    unit: str

    def fmt(self, v: float) -> str:
        sep = "" if self.unit.startswith("°/") else " "
        return f"{v:.{self.digits}f}{sep}{self.unit}"

    def fmt_range(self, lo: float, hi: float) -> str:
        sep = "" if self.unit.startswith("°/") else " "
        mid = " to " if lo < 0 else "–"
        return f"{lo:.{self.digits}f}{mid}{hi:.{self.digits}f}{sep}{self.unit}"


def _graphs(u: Units, has_gps: bool, rows: list[dict]) -> list[Graph]:
    gs = []
    if has_gps:
        gs += [Graph("speed", "Speed", (255, 138, 122, 255), u.speed, 1, u.speed_u),
               Graph("alt", "Elevation", (201, 167, 255, 255), u.alt, 0, u.alt_u)]
    gs += [Graph("audio", "Audio", (127, 209, 139, 255), float, 0, "dB"),
           Graph("temp", "Camera temp", (255, 159, 90, 255), u.temp, 0, u.temp_u),
           Graph("g", "G-force", (255, 207, 58, 255), float, 1, "g"),
           Graph("rot", "Rotation", (143, 211, 255, 255), float, 0, "°/s")]
    return [g for g in gs if any(r.get(g.key) is not None for r in rows)]


class GroundRenderer:
    def __init__(self, table: dict, video_w: int, video_h: int, imperial: bool = True,
                 graph_label: str = "range", num_font: str | None = None,
                 label_font: str | None = None,
                 satellite: bool = False):
        self.rows = table["rows"]
        self.satellite = satellite
        self.rate = table["rate"]
        self.dur = max(table["duration"], 1e-6)
        self.u = Units(imperial)
        self.H = round(W * video_h / video_w)
        self.graph_label = graph_label
        self.f_big = font("num", 64, num_font)
        self.f_mid = font("num", 34, num_font)
        self.f_unit = font("num", 30, num_font)
        self.f_lab = font("label", 18, label_font)
        self.y0 = self.H - MARGIN_B - ROW_H
        self.has_gps = table["has_gps"]
        self.graphs = _graphs(self.u, self.has_gps, self.rows)
        self._build_base(table)

    # ---- static layer -------------------------------------------------
    def _build_base(self, table):
        self.base = Image.new("RGBA", (W, self.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(self.base)
        y0 = self.y0
        gx = MARGIN_X
        if self.has_gps:
            d.rounded_rectangle((gx, y0, gx + GPS_W, y0 + ROW_H), 14, fill=PANEL)
            self.map_box = (gx + 22, y0 + 18, gx + 22 + 240, y0 + 18 + 174)
            d.rounded_rectangle(self.map_box, 10, fill=(255, 255, 255, 20))
            self.route = Route(table["track"], self.map_box, sat=self.satellite)
            self.route.draw_picture(self.base)
            self.route.draw_base(d)
            tx = self.map_box[2] + 22
            for i, lab in enumerate(["Elevation", "Heading", "Distance"]):
                d.text((tx + i * 112, y0 + 150), lab, font=self.f_lab, fill=GREY)
            gx += GPS_W + GAP
        # graph box
        self.gbox = (gx, y0, W - MARGIN_X, y0 + ROW_H)
        d.rounded_rectangle(self.gbox, 14, fill=PANEL)
        n = len(self.graphs)
        self.cells = []
        if not n:
            return
        nrows = 2 if n > 3 else 1
        ncols = math.ceil(n / nrows)
        cw = (self.gbox[2] - self.gbox[0] - 44 - (ncols - 1) * 24) / ncols
        ch = (ROW_H - 36 - (nrows - 1) * 14) / nrows
        for k, g in enumerate(self.graphs):
            cx = self.gbox[0] + 22 + (k % ncols) * (cw + 24)
            cy = y0 + 18 + (k // ncols) * (ch + 14)
            ly, lh = cy + 28, ch - 34
            vals = [g.conv(r[g.key]) if r.get(g.key) is not None else None for r in self.rows]
            have = [v for v in vals if v is not None]
            lo, hi = min(have), max(have)
            # ~one point per 5 px, each the mean of its slice of the clip
            step = max(1, round(len(vals) / max(2, cw / 5)))
            pts = []
            for j in range(0, len(vals), step):
                chunk = [v for v in vals[j:j + step] if v is not None]
                if chunk:
                    v = sum(chunk) / len(chunk)
                    pts.append((cx + cw * (j / max(1, len(vals) - 1)),
                                ly + lh - (v - lo) / ((hi - lo) or 1) * lh))
            d.text((cx, cy), g.label, font=self.f_lab, fill=GREY)
            if self.graph_label == "range":
                txt = g.fmt_range(lo, hi)
                d.text((cx + cw - d.textlength(txt, font=self.f_lab), cy), txt,
                       font=self.f_lab, fill=WHITE)
            if len(pts) > 1:
                d.line(pts, fill=g.color, width=3, joint="curve")
            self.cells.append((g, cx, cy, cw, ly, lh))

    # ---- per frame ----------------------------------------------------
    def frame(self, f: int) -> Image.Image:
        r = self.rows[min(f, len(self.rows) - 1)]
        im = self.base.copy()
        d = ImageDraw.Draw(im)
        u = self.u
        if self.has_gps:
            self._draw_gps(d, r)
        frac = min(1.0, r["t"] / self.dur)
        for g, cx, cy, cw, ly, lh in self.cells:
            px = cx + cw * frac
            d.line((px, ly - 6, px, ly + lh + 6), fill=WHITE, width=3)
            if self.graph_label == "value" and r.get(g.key) is not None:
                txt = g.fmt(g.conv(r[g.key]))
                d.text((cx + cw - d.textlength(txt, font=self.f_lab), cy), txt,
                       font=self.f_lab, fill=WHITE)
        return im

    def _draw_gps(self, d: ImageDraw.ImageDraw, r: dict):
        u, y0 = self.u, self.y0
        tx = self.map_box[2] + 22
        if "speed" not in r:
            d.text((tx, y0 + 18), "No GPS fix", font=self.f_mid, fill=GREY)
            return
        self.route.draw_progress(d, r["gps_i"])
        # numbers
        sp = f"{u.speed(r['speed']):.1f}"
        d.text((tx, y0 + 14), sp, font=self.f_big, fill=WHITE)
        d.text((tx + d.textlength(sp, font=self.f_big) + 8, y0 + 40), u.speed_u,
               font=self.f_unit, fill=WHITE)
        d.text((tx, y0 + 82), f"Speed · max {u.speed(r['max_speed']):.1f}",
               font=self.f_lab, fill=GREY)
        hd = r.get("heading")
        vals = [f"{u.alt(r['alt']):.0f} {u.alt_u}" if r.get("alt") is not None else "–",
                f"{compass(hd)} {hd:.0f}°" if hd is not None else "–",
                f"{u.dist(r['dist']):.2f} {u.dist_u}"]
        for i, v in enumerate(vals):
            d.text((tx + i * 112, y0 + 114), v, font=self.f_mid, fill=WHITE)
        ns, ew = ("N" if r["lat"] >= 0 else "S"), ("E" if r["lon"] >= 0 else "W")
        d.text((tx, y0 + 178), f"{abs(r['lat']):.5f}° {ns}, {abs(r['lon']):.5f}° {ew}",
               font=self.f_lab, fill=GREY)

