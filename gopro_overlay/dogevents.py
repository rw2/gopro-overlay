# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Work out what the dog is doing from the camera's motion sensors.

Thresholds were tuned on two HERO9 clips of one dog with the camera hanging from
the collar, lens forward. See "How the dog events are detected" in README.md.
"""
from __future__ import annotations

import math
from bisect import bisect_left

from .gpmf import Telemetry

SHAKE_WINDOW = 0.6       # s
SHAKE_MIN_HZ = 4.0       # galloping swings the camera at about 2.5-3.3 Hz, shakes run 5 Hz and up
SNIFF_HYSTERESIS = 4.0   # degrees the camera may come back up before a sniff ends
SNIFF_JOIN = 1.0         # s; shorter head-ups don't split a sniff
STILL_ROT = 3.0          # deg/s; a camera on a dog is hardly ever this quiet
STILL_SECONDS = 10.0
JOLT_ROT = 400.0         # deg/s shortly before going still = it came off


def _event(kind: str, start: float, end: float, **extra) -> dict:
    return {"kind": kind, "start": round(start, 2), "end": round(end, 2), **extra}


def _swing(samples: list[tuple], axis: int) -> tuple[list[float], float]:
    """One gyro axis in deg/s with its mean removed, and the rms of that."""
    x = [math.degrees(s[axis]) for s in samples]
    mean = sum(x) / len(x)
    x = [q - mean for q in x]
    return x, math.sqrt(sum(q * q for q in x) / len(x))


def find_shakes(tel: Telemetry, min_rms: float = 350.0) -> list[dict]:
    """Fast back-and-forth twisting about the lens axis."""
    t, v = tel.times.get("GYRO", []), tel.values.get("GYRO", [])
    if len(t) < 2:
        return []
    out: list[dict] = []
    step, a = 0.1, t[0]
    while a + SHAKE_WINDOW <= t[-1]:
        w = v[bisect_left(t, a):bisect_left(t, a + SHAKE_WINDOW)]
        if w:
            (_, rms_x), (_, rms_y), (x, rms) = (_swing(w, axis) for axis in range(3))
            # running throws the camera about just as hard, but mostly around the other axes
            if rms >= min_rms and rms > max(rms_x, rms_y):
                # count reversals, ignoring wobble smaller than half the rms
                side = flips = 0
                for q in x:
                    s = 1 if q > rms / 2 else -1 if q < -rms / 2 else 0
                    if s and s != side:
                        flips += side != 0
                        side = s
                hz = flips / 2 / SHAKE_WINDOW
                if hz >= SHAKE_MIN_HZ:
                    peak = max(abs(q) for q in x)
                    if out and a <= out[-1]["end"] + 1.0:
                        e = out[-1]
                        e["end"] = round(a + SHAKE_WINDOW, 2)
                        e["hz"], e["peak"] = max(e["hz"], hz), max(e["peak"], peak)
                    else:
                        out.append(_event("shake", a, a + SHAKE_WINDOW, hz=hz, peak=peak))
        a += step
    return out


def find_still(rows: list[dict], shakes: list[dict]) -> list[dict]:
    """Long spells with no movement: 'overboard' if a jolt came just before, else 'still'."""
    out = []
    i, n = 0, len(rows)
    while i < n:
        j = i
        while j < n and rows[j].get("rot") is not None and rows[j]["rot"] < STILL_ROT:
            j += 1
        if j > i and rows[j - 1]["t"] - rows[i]["t"] >= STILL_SECONDS:
            t0 = rows[i]["t"]
            jolts = [r["t"] for r in rows[:i] if t0 - r["t"] <= 10 and r.get("rot", 0) > JOLT_ROT]
            jolts += [s["end"] for s in shakes if 0 <= t0 - s["end"] <= 10]
            end = rows[j - 1]["t"]
            out.append(_event("overboard", max(jolts), end) if jolts else _event("still", t0, end))
        i = max(j, i + 1)
    return out


def find_sniffs(rows: list[dict], angle: float = 28.0, min_seconds: float = 2.0,
                exclude: list[dict] = ()) -> list[dict]:
    """Spells with the camera tipped down, which it is when his nose is on the ground."""
    pts = [(r["t"], r["pitch"]) for r in rows if "pitch" in r]
    spans: list[list[float]] = []
    start = None
    lo = 0
    total = 0.0
    hi = 0
    for t, _ in pts:  # 1 s centred mean
        while hi < len(pts) and pts[hi][0] <= t + 0.5:
            total += pts[hi][1]
            hi += 1
        while pts[lo][0] < t - 0.5:
            total -= pts[lo][1]
            lo += 1
        p = total / (hi - lo)
        off = any(e["start"] <= t <= e["end"] for e in exclude)
        if start is None and p >= angle and not off:
            start = t
        elif start is not None and (p < angle - SNIFF_HYSTERESIS or off):
            spans.append([start, t])
            start = None
    if start is not None:
        spans.append([start, pts[-1][0]])
    joined: list[list[float]] = []
    for a, b in spans:
        if joined and a - joined[-1][1] < SNIFF_JOIN:
            joined[-1][1] = b
        else:
            joined.append([a, b])
    return [_event("sniff", a, b) for a, b in joined if b - a >= min_seconds]


def detect(tel: Telemetry, table: dict, sniff_angle: float = 28.0, sniff_seconds: float = 2.0,
           shake_strength: float = 350.0,
           barks: list[dict] = ()) -> list[dict]:
    shakes = find_shakes(tel, shake_strength)
    still = find_still(table["rows"], shakes)
    sniffs = find_sniffs(table["rows"], sniff_angle, sniff_seconds, exclude=still)
    # once the camera is off the dog, whatever it hears isn't known to be him
    off = [e for e in still if e["kind"] == "overboard"]
    barks = [b for b in barks if not any(e["start"] <= b["start"] <= e["end"] for e in off)]
    return sorted(shakes + still + sniffs + barks, key=lambda e: e["start"])


def describe(events: list[dict]) -> str:
    def ts(t):
        return f"{int(t // 60)}:{t % 60:04.1f}"
    lines = []
    grouped: list[dict] = []
    for e in events:  # show a string of barks as one line
        prev = grouped[-1] if grouped else None
        if e["kind"] == "bark" and prev and prev["kind"] == "bark" and e["start"] - prev["end"] < 1.0:
            prev["end"], prev["n"] = e["end"], prev["n"] + 1
        else:
            grouped.append({**e, "n": 1})
    for e in grouped:
        extra = f"  {e['hz']:.1f} Hz, peak {e['peak']:.0f}°/s" if e["kind"] == "shake" else \
                f"  x{e['n']}, {e['pitch']} Hz" if e["kind"] == "bark" else ""
        lines.append(f"  {ts(e['start']):>7}–{ts(e['end']):<7} {e['kind']:<9} {e['end'] - e['start']:5.1f} s{extra}")
    return "\n".join(lines) or "  nothing detected"
