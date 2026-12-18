"""Turn raw GPMF samples into a fixed-rate table the renderer can draw from."""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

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


def gps_points(tel: Telemetry, max_dop: float = 5.0) -> list[GpsPoint]:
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


def build_table(tel: Telemetry, rate: float = 10.0, max_dop: float = 5.0) -> dict:
    """One row per overlay frame. Missing streams give None values."""
    acc, gyr, grav = Series(tel, "ACCL"), Series(tel, "GYRO"), Series(tel, "GRAV")
    tmp, aud = Series(tel, "TMPC"), Series(tel, "AALP")
    wnd, wet = Series(tel, "WNDM"), Series(tel, "MWET")

    gps = gps_points(tel, max_dop)
    gt = [p.t for p in gps]
    # cumulative distance, ignoring jitter while stationary
    cum = [0.0]
    for a, b in zip(gps, gps[1:]):
        d = _haversine(a, b)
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
                      if b > a and gps[b].t - gps[a].t > 1.0 else None)
                r.update(lat=p.lat, lon=p.lon, alt=p.alt, speed=p.speed, heading=heading,
                         dist=cum[i], max_speed=max_speed, gps_i=i, vs=vs)
            else:
                r["gps_lost"] = True
        rows.append(r)
    track = [(p.lat, p.lon) for p in gps]
    return {"rate": rate, "duration": tel.duration, "rows": rows, "track": track,
            "has_gps": bool(gps), "device": tel.device}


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
        dr += sum(r["roll"] for r in w) / len(w)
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
