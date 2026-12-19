# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Turn raw GPMF samples into a fixed-rate table the renderer can draw from."""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace

from .gpmf import Telemetry

G = 9.80665
EARTH_R = 6371008.8


@dataclass
class GpsPoint:
    t: float
    lat: float
    lon: float
    alt: float
    speed: float  # 2D, m/s
    dop: float
    fix: int


def _mag(v) -> float:
    return math.sqrt(sum(x * x for x in v))


def _haversine(a: GpsPoint, b: GpsPoint) -> float:
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(h)))


def _bearing(a: GpsPoint, b: GpsPoint) -> float:
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dl = math.radians(b.lon - a.lon)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def gps_points(tel: Telemetry, max_dop: float = math.inf) -> list[GpsPoint]:
    """Valid GPS samples (2D/3D fix, DOP under max_dop), from GPS9 or GPS5."""
    pts: list[GpsPoint] = []
    if tel.has("GPS9"):
        # lat, lon, alt, speed2d, speed3d, days, secs, dop, fix
        for t, v in zip(tel.times["GPS9"], tel.values["GPS9"]):
            if len(v) >= 9:
                pts.append(GpsPoint(t, v[0], v[1], v[2], v[3], v[7], int(v[8])))
    elif tel.has("GPS5"):
        ft, fv = tel.times.get("GPSF", []), tel.values.get("GPSF", [])
        pt, pv = tel.times.get("GPSP", []), tel.values.get("GPSP", [])

        def latest(ts, vs, t, default):
            i = bisect_right(ts, t + 1e-6) - 1
            return vs[i][0] if i >= 0 else default

        for t, v in zip(tel.times["GPS5"], tel.values["GPS5"]):
            fix = int(latest(ft, fv, t, 3))
            dop = latest(pt, pv, t, 0) / 100.0
            pts.append(GpsPoint(t, v[0], v[1], v[2], v[3], dop, fix))
    return [p for p in pts if p.fix >= 2 and (p.dop == 0 or p.dop <= max_dop)
            and not (p.lat == 0 and p.lon == 0)]


def drop_jumps(pts: list[GpsPoint], margin: float = 20.0, min_step: float = 1.2,
               min_seconds: float = 5.0) -> list[GpsPoint]:
    """Cut the track wherever the position moves much faster than the speed reported with
    it (3x, plus a margin in m/s) and keep only the pieces that then hold together for
    min_seconds. Removes the wandering before GPS settles, at a dog's speed or a plane's."""
    pieces: list[list[GpsPoint]] = []
    for p in pts:
        if pieces:
            q = pieces[-1][-1]
            step = _haversine(q, p)
            if step <= min_step or step <= (3 * max(p.speed, q.speed) + margin) * (p.t - q.t):
                pieces[-1].append(p)
                continue
        pieces.append([p])
    if not pieces:
        return []
    need = min(min_seconds, max(p[-1].t - p[0].t for p in pieces))  # a short clip keeps its best piece
    return [p for piece in pieces if piece[-1].t - piece[0].t >= need for p in piece]


def standing_spells(tel: Telemetry, max_accel: float = 0.5, max_rot: float = 30.0,
                    min_seconds: float = 1.0) -> list[tuple[float, float]]:
    """Times the camera hardly moves: over 1 s, acceleration varies by less than
    max_accel (m/s2, standard deviation) and rotation averages under max_rot (deg/s).
    On a collar, even a slow walk is several times that."""
    acc, gyr = Series(tel, "ACCL"), Series(tel, "GYRO")
    if not acc or not gyr:
        return []
    spells: list[list[float]] = []
    step = 0.1
    for i in range(int(tel.duration / step) + 1):
        t = i * step
        a = [_mag(v) for v in acc.window(t - 0.5, t + 0.5)]
        w = [_mag(v) for v in gyr.window(t - 0.5, t + 0.5)]
        if not a or not w:
            continue
        mean = sum(a) / len(a)
        if (math.sqrt(sum((x - mean) ** 2 for x in a) / len(a)) < max_accel
                and math.degrees(sum(w) / len(w)) < max_rot):
            if spells and t - spells[-1][1] < 1.5 * step:
                spells[-1][1] = t
            else:
                spells.append([t, t])
    return [(a, b) for a, b in spells if b - a >= min_seconds]


def hold_still(pts: list[GpsPoint], spells: list[tuple[float, float]]) -> list[GpsPoint]:
    """Zero the speed and pin the position while standing: GPS keeps wandering then."""
    out, k, pin = [], 0, None
    for p in pts:
        while k < len(spells) and p.t > spells[k][1]:
            k, pin = k + 1, None
        if k < len(spells) and p.t >= spells[k][0]:
            pin = pin or p
            p = replace(p, lat=pin.lat, lon=pin.lon, alt=pin.alt, speed=0.0)
        out.append(p)
    return out


class Series:
    """Windowed lookups over one FourCC's samples."""

    def __init__(self, tel: Telemetry, key: str):
        self.t = tel.times.get(key, [])
        self.v = tel.values.get(key, [])

    def __bool__(self) -> bool:
        return bool(self.t)

    def window(self, a: float, b: float):
        return self.v[bisect_left(self.t, a):bisect_left(self.t, b)]

    def near(self, t: float):
        i = max(bisect_right(self.t, t) - 1, 0)
        return self.v[i]


def build_table(tel: Telemetry, rate: float = 10.0, max_dop: float = math.inf,
                collar: bool = False) -> dict:
    """One row per overlay frame. Missing streams give None values.

    Impossible GPS jumps are removed. Distance comes from GPS speed, because summing the
    steps between positions adds up their wobble (60% too far on a real walk). Altitude
    and vertical speed need a 3D fix: with a 2D one the camera reports an altitude that
    was 400 ft off and jumping about on a real flight.

    collar=True is for a camera on a dog: speed is 0 while the motion sensors say he's
    standing still, and rows get "standing". Not for vehicles, which can move smoothly
    enough to look parked."""
    acc, gyr, grav = Series(tel, "ACCL"), Series(tel, "GYRO"), Series(tel, "GRAV")
    tmp, aud = Series(tel, "TMPC"), Series(tel, "AALP")
    wnd, wet = Series(tel, "WNDM"), Series(tel, "MWET")

    gps = drop_jumps(gps_points(tel, max_dop))
    if collar:
        spells = standing_spells(tel)
        gps = hold_still(gps, spells)
    gt = [p.t for p in gps]
    alt_ok, flat = [], -math.inf  # 3D, and not in the second after 2D, when altitude catches up
    for p in gps:
        if p.fix < 3:
            flat = p.t
        alt_ok.append(p.t - flat > 1.0)
    # cumulative distance, ignoring jitter while stationary
    cum = [0.0]
    for a, b in zip(gps, gps[1:]):
        d = b.speed * min(b.t - a.t, 2.0)
        cum.append(cum[-1] + (d if b.speed > 0.3 else 0.0))

    n = int(math.ceil(tel.duration * rate)) + 1
    rows = []
    heading = None
    max_speed = 0.0
    for f in range(n):
        t = f / rate
        r: dict = {"t": t}
        if acc:
            w = acc.window(t - 0.15, t + 0.05) or [acc.near(t)]
            r["g"] = sum(_mag(v) for v in w) / len(w) / G
            w1 = acc.window(t - 1.0, t) or w
            r["g_peak"] = max(_mag(v) for v in w1) / G
        if gyr:
            w = gyr.window(t - 0.3, t + 0.05) or [gyr.near(t)]
            r["rot"] = math.degrees(sum(_mag(v) for v in w) / len(w))
        if grav:
            w = grav.window(t - 0.3, t + 0.05) or [grav.near(t)]
            g = [sum(v[i] for v in w) / len(w) for i in range(3)]
            r["pitch"] = math.degrees(math.asin(max(-1.0, min(1.0, g[2]))))  # + = down
            r["roll"] = math.degrees(math.atan2(g[0], -g[1]))
        if tmp:
            r["temp"] = tmp.near(t)[0]
        if aud:
            v = aud.near(t)
            # the camera writes -128 dB for "no level yet" (e.g. the first instants)
            r["audio"] = v[0] if v[0] > -120 else None
            r["audio_peak"] = v[1] if len(v) > 1 and v[1] > -120 else None
        if wnd:
            v = wnd.near(t)
            r["wind_on"], r["wind_meter"] = bool(v[0]), (v[1] if len(v) > 1 else None)
        if wet:
            r["mic_wet"] = bool(wet.near(t)[0])
        if gps:
            i = bisect_right(gt, t) - 1
            if i >= 0 and t - gps[i].t < 2.0:
                p = gps[i]
                j = bisect_left(gt, t - 1.0)
                if p.speed > 0.5 and j < i:
                    heading = _bearing(gps[j], p)
                max_speed = max(max_speed, p.speed)
                # vertical speed: altitude change across about 3 s centred on t
                a = bisect_left(gt, t - 1.5)
                b = min(bisect_right(gt, t + 1.5) - 1, len(gps) - 1)
                vs = ((gps[b].alt - gps[a].alt) / (gps[b].t - gps[a].t)
                      if b > a and gps[b].t - gps[a].t > 1.0
                      and all(alt_ok[a:b + 1]) else None)
                r.update(lat=p.lat, lon=p.lon, alt=p.alt if alt_ok[i] else None, speed=p.speed, heading=heading,
                         dist=cum[i], max_speed=max_speed, gps_i=i, vs=vs)
            else:
                r["gps_lost"] = True
        if collar:
            r["standing"] = any(a <= t <= b for a, b in spells)
        rows.append(r)
    track = [(p.lat, p.lon) for p in gps]
    return {"rate": rate, "duration": tel.duration, "rows": rows, "track": track,
            "has_gps": bool(gps), "device": tel.device,
            "has_tilt": bool(grav), "has_gyro": bool(gyr)}


def level_attitude(table: dict, at: float | None = None, pitch_offset: float = 0.0,
                   roll_offset: float = 0.0, window: float = 2.0) -> tuple[float, float]:
    """Zero the camera mount: subtract the mean pitch/roll around `at` seconds
    (if given) plus fixed offsets, in place. Returns the (pitch, roll) removed."""
    rows = table["rows"]
    dp, dr = pitch_offset, roll_offset
    if at is not None:
        w = [r for r in rows if abs(r["t"] - at) <= window / 2 and "pitch" in r]
        if not w:
            raise ValueError(f"no attitude data around {at} s")
        dp += sum(r["pitch"] for r in w) / len(w)
        # averaged as directions: an upside-down camera reads both +179 and -179
        dr += math.degrees(math.atan2(sum(math.sin(math.radians(r["roll"])) for r in w),
                                      sum(math.cos(math.radians(r["roll"])) for r in w)))
    for r in rows:
        if "pitch" in r:
            r["pitch"] -= dp
            r["roll"] = (r["roll"] - dr + 180) % 360 - 180
    return dp, dr


def gps_coverage(table: dict, min_gap: float = 5.0) -> tuple[float, list[tuple[float, float]]]:
    """Fraction of the clip with a usable GPS fix, and the gaps of at least
    `min_gap` seconds as (start, end) times."""
    rows = table["rows"]
    if not rows:
        return 0.0, []
    have = ["speed" in r for r in rows]
    gaps, start = [], None
    for r, ok in zip(rows, have):
        if not ok and start is None:
            start = r["t"]
        elif ok and start is not None:
            gaps.append((start, r["t"]))
            start = None
    if start is not None:
        gaps.append((start, rows[-1]["t"]))
    return sum(have) / len(have), [g for g in gaps if g[1] - g[0] >= min_gap]
