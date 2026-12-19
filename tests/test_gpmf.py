# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
import math
import struct

from gopro_overlay.gpmf import Telemetry, parse_payload
from gopro_overlay.telemetry import build_table


def klv(key, typ, ssize, rep, body):
    pad = (-len(body)) % 4
    return key.encode() + typ.encode() + bytes([ssize]) + struct.pack(">H", rep) + body + b"\0" * pad


def nest(key, *items):
    body = b"".join(items)
    return klv(key, "\0", 1, len(body), body)


def gps5_payload(lat, lon, n=18, speed=2.0):
    scal = klv("SCAL", "l", 4, 5, struct.pack(">5i", 10_000_000, 10_000_000, 1000, 1000, 100))
    rows = b"".join(struct.pack(">5i", int((lat + k * 1e-5) * 1e7), int(lon * 1e7), 250_000,
                                int(speed * 1000), int(speed * 100)) for k in range(n))
    strm = nest("STRM", klv("GPSF", "L", 4, 1, struct.pack(">I", 3)),
                klv("GPSP", "S", 2, 1, struct.pack(">H", 130)), scal,
                klv("GPS5", "l", 20, n, rows))
    return nest("DEVC", klv("DVNM", "c", 1, 11, b"HERO9 Black"), strm)


def test_gps5_scaled_and_fix():
    tel = Telemetry(duration=3.0)
    for s in range(3):
        parse_payload(gps5_payload(44.0 + s * 18e-5, -93.0), float(s), 1.0, tel)
    assert len(tel.values["GPS5"]) == 54
    lat, lon, alt, s2, s3 = tel.values["GPS5"][0]
    assert math.isclose(lat, 44.0) and math.isclose(lon, -93.0)
    assert math.isclose(alt, 250.0) and math.isclose(s2, 2.0)
    assert tel.values["GPSF"][0] == (3,) and tel.values["GPSP"][0] == (130,)
    assert tel.device == "HERO9 Black"
    table = build_table(tel, rate=10)
    assert table["has_gps"]
    r = table["rows"][15]
    assert math.isclose(r["speed"], 2.0)
    assert r["dist"] > 0 and r["heading"] is not None and abs(r["heading"]) < 1  # moving north


def test_gps9_complex_type():
    fmt = "lllllllSS"
    scal = klv("SCAL", "l", 4, 9, struct.pack(">9i", 10_000_000, 10_000_000, 1000, 1000, 100, 1, 1000, 100, 1))
    row = struct.pack(">7i2H", int(51.5 * 1e7), int(-0.12 * 1e7), 30_000, 4500, 450, 9000, 1000, 150, 3)
    strm = nest("STRM", scal, klv("TYPE", "c", 1, len(fmt), fmt.encode()), klv("GPS9", "?", 32, 1, row))
    tel = Telemetry(duration=1.0)
    parse_payload(nest("DEVC", strm), 0.0, 1.0, tel)
    v = tel.values["GPS9"][0]
    assert math.isclose(v[0], 51.5) and math.isclose(v[1], -0.12)
    assert math.isclose(v[3], 4.5) and math.isclose(v[7], 1.5) and v[8] == 3


def test_no_fix_is_dropped():
    tel = Telemetry(duration=1.0)
    buf = gps5_payload(44.0, -93.0).replace(struct.pack(">I", 3), struct.pack(">I", 0), 1)
    parse_payload(buf, 0.0, 1.0, tel)
    assert not build_table(tel)["has_gps"]
