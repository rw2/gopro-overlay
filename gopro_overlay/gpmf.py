# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Minimal GoPro GPMF reader.

Pulls the telemetry track out of a GoPro MP4 with ffmpeg/ffprobe and decodes
the KLV stream into time-stamped samples per FourCC (ACCL, GYRO, GPS5, ...).
"""
from __future__ import annotations

import json
import struct
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field

# GPMF type char -> (struct code, size). Fixed-point types are handled separately.
_TYPES = {
    "b": ("b", 1), "B": ("B", 1), "s": ("h", 2), "S": ("H", 2),
    "l": ("i", 4), "L": ("I", 4), "f": ("f", 4), "d": ("d", 8),
    "j": ("q", 8), "J": ("Q", 8), "F": ("4s", 4),
    "q": ("i", 4),  # Q15.16 fixed point
    "Q": ("q", 8),  # Q31.32 fixed point
}
_FIXED = {"q": 65536.0, "Q": 4294967296.0}

# Keys that are per-stream metadata, never scaled by SCAL.
_UNSCALED = {
    "TMPC", "GPSF", "GPSP", "GPSU", "GPSA", "STNM", "UNIT", "SIUN", "TSMP",
    "STMP", "TYPE", "ORIN", "ORIO", "MTRX", "TICK", "TOCK", "EMPT", "DVNM",
    "DVID", "SCAL", "RMRK", "TIMO", "MWET", "WNDM", "AALP",
}


@dataclass
class Telemetry:
    """Samples per FourCC as parallel lists of times (s) and value tuples."""
    times: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    values: dict[str, list[tuple]] = field(default_factory=lambda: defaultdict(list))
    duration: float = 0.0
    device: str = ""

    def add(self, key: str, t: float, v: tuple) -> None:
        self.times[key].append(t)
        self.values[key].append(v)

    def has(self, key: str) -> bool:
        return bool(self.times.get(key))


def _klv(buf: bytes):
    i, n = 0, len(buf)
    while i + 8 <= n:
        key = buf[i:i + 4].decode("latin1")
        typ = chr(buf[i + 4])
        ssize = buf[i + 5]
        rep = struct.unpack(">H", buf[i + 6:i + 8])[0]
        size = ssize * rep
        body = buf[i + 8:i + 8 + size]
        i += 8 + ((size + 3) & ~3)
        if key == "\0\0\0\0":
            continue
        yield key, typ, ssize, rep, body


def _decode(typ: str, ssize: int, rep: int, body: bytes, complex_type: str | None):
    """Return a list of tuples (one per repeat), or a str for 'c'/'U'."""
    if typ in ("c", "U"):
        return body.decode("latin1").rstrip("\0")
    if typ == "?":
        if not complex_type:
            return None
        fmt = ">" + "".join(_TYPES[c][0] for c in complex_type)
        sz = struct.calcsize(fmt)
        out = []
        for r in range(rep):
            vals = struct.unpack(fmt, body[r * sz:(r + 1) * sz])
            out.append(tuple(v / _FIXED[c] if c in _FIXED else v
                             for c, v in zip(complex_type, vals)))
        return out
    if typ not in _TYPES:
        return None
    code, sz = _TYPES[typ]
    cnt = ssize // sz
    if cnt == 0:
        return None
    vals = struct.unpack(">" + code * (cnt * rep), body[:cnt * rep * sz])
    if typ in _FIXED:
        vals = tuple(v / _FIXED[typ] for v in vals)
    if typ == "F":
        vals = tuple(v.decode("latin1") for v in vals)
    return [tuple(vals[k * cnt:(k + 1) * cnt]) for k in range(rep)]


def parse_payload(buf: bytes, t0: float, dur: float, tel: Telemetry) -> None:
    """Decode one GPMF payload (one MP4 sample) covering [t0, t0+dur)."""
    for key, typ, ssize, rep, body in _klv(buf):
        if key != "DEVC":
            continue
        for k2, t2, s2, r2, b2 in _klv(body):
            if k2 == "DVNM" and not tel.device:
                tel.device = b2.decode("latin1").rstrip("\0")
            if k2 != "STRM":
                continue
            scal = None
            ctype = None
            for k3, t3, s3, r3, b3 in _klv(b2):
                if k3 == "SCAL":
                    v = _decode(t3, s3, r3, b3, None)
                    scal = [x for row in v for x in row] if v else None
                    continue
                if k3 == "TYPE":
                    ctype = b3.decode("latin1").rstrip("\0")
                    continue
                if t3 == "\0":
                    continue
                v = _decode(t3, s3, r3, b3, ctype)
                if v is None or isinstance(v, str):
                    continue
                if scal and k3 not in _UNSCALED:
                    v = [tuple(x / (scal[j] if len(scal) == len(row) else scal[0])
                               if isinstance(x, (int, float)) else x
                               for j, x in enumerate(row)) for row in v]
                n = len(v)
                for j, row in enumerate(v):
                    tel.add(k3, t0 + j * dur / n, row)


def join(tels: list[Telemetry]) -> tuple[Telemetry, list[float]]:
    """Consecutive chapters as one recording, and the time each of them starts."""
    if len(tels) == 1:
        return tels[0], [0.0]
    out, starts = Telemetry(device=tels[0].device), []
    for tel in tels:
        starts.append(out.duration)
        for key in tel.times:
            out.times[key] += [t + out.duration for t in tel.times[key]]
            out.values[key] += tel.values[key]
        out.duration += tel.duration
    return out, starts


def _run(cmd: list[str]) -> bytes:
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def find_gpmd_stream(path: str) -> int | None:
    info = json.loads(_run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", path]))
    for s in info.get("streams", []):
        if s.get("codec_tag_string") == "gpmd":
            return int(s["index"])
    return None


def read_telemetry(path: str) -> Telemetry:
    tel = Telemetry()
    idx = find_gpmd_stream(path)
    fmt = json.loads(_run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                           "-of", "json", path]))
    tel.duration = float(fmt["format"]["duration"])
    if idx is None:
        return tel
    pk = json.loads(_run(["ffprobe", "-v", "error", "-select_streams", str(idx),
                          "-show_entries", "packet=pts_time,duration_time,size",
                          "-of", "json", path]))["packets"]
    blob = _run(["ffmpeg", "-v", "error", "-i", path, "-map", f"0:{idx}",
                 "-c", "copy", "-f", "data", "-"])
    off = 0
    for p in pk:
        size = int(p["size"])
        t0 = float(p.get("pts_time") or 0.0)
        dur = float(p.get("duration_time") or 1.001)
        try:
            parse_payload(blob[off:off + size], t0, dur, tel)
        except struct.error:  # damaged or cut off; the rest of the track is still good
            print(f"{path}: skipped unreadable telemetry at {t0:.0f} s", file=sys.stderr)
        off += size
    return tel
