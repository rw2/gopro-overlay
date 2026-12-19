# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
import math

from gopro_overlay.gpmf import Telemetry
from gopro_overlay.ground import GroundRenderer as Renderer
from gopro_overlay.telemetry import build_table


def fake_tel(gps=True):
    tel = Telemetry(duration=20.0)
    for i in range(20 * 200):
        t = i / 200
        tel.add("ACCL", t, (9.8 + math.sin(t), 0.5, 0.2))
        tel.add("GYRO", t, (0.1, math.sin(t), 0.0))
        if i % 3 == 0:  # ~67 Hz gravity vector: camera tilted 10 deg down, rolled 20 deg
            p, r = math.radians(10), math.radians(20)
            tel.add("GRAV", t, (math.cos(p) * math.sin(r), -math.cos(p) * math.cos(r), math.sin(p)))
    for i in range(20):
        tel.add("TMPC", float(i), (25 + i * 0.3,))
        tel.add("AALP", float(i), (-50 + i, -40 + i))
        if gps:
            tel.add("GPSF", float(i), (3,)); tel.add("GPSP", float(i), (120,))
    if gps:
        for i in range(20 * 18):
            t = i / 18
            tel.add("GPS5", t, (44 + 0.0003 * math.sin(t / 3), -93 + 0.0004 * math.cos(t / 3), 260 + t, 2 + math.sin(t), 2.0))
    return tel


def test_frames_with_and_without_gps():
    for gps in (True, False):
        table = build_table(fake_tel(gps))
        r = Renderer(table, 1920, 1080)
        assert r.has_gps == gps
        assert len(r.graphs) == (6 if gps else 4)
        im = r.frame(100)
        assert im.size == (1920, 1080) and im.mode == "RGBA"


def test_aspect_follows_video():
    r = Renderer(build_table(fake_tel()), 2704, 2028)  # 4:3
    assert r.frame(0).size == (1920, 1440)


from gopro_overlay.aviation import AviationRenderer
from gopro_overlay.telemetry import level_attitude


def test_aviation_frames():
    for gps in (True, False):
        table = build_table(fake_tel(gps))
        r = AviationRenderer(table, 1920, 1080)
        assert r.has_att and r.has_gps == gps
        assert r.frame(100).size == (1920, 1080)


def test_vertical_speed_from_gps():
    rows = build_table(fake_tel())["rows"]
    vs = rows[100]["vs"]  # altitude rises 1 m/s in fake data
    assert abs(vs - 1.0) < 0.05


def test_attitude_from_gravity_and_levelling():
    table = build_table(fake_tel())
    r = table["rows"][50]
    assert abs(r["pitch"] - 10) < 0.5 and abs(r["roll"] - 20) < 0.5
    dp, dr = level_attitude(table, at=5.0)
    assert abs(dp - 10) < 0.5 and abs(dr - 20) < 0.5
    assert abs(table["rows"][50]["pitch"]) < 0.5 and abs(table["rows"][50]["roll"]) < 0.5


def test_gps_coverage_and_gaps():
    from gopro_overlay.telemetry import gps_coverage
    tel = fake_tel()
    # knock out GPS between 5 s and 12 s
    keep = [i for i, t in enumerate(tel.times["GPS5"]) if not 5 <= t < 12]
    tel.times["GPS5"] = [tel.times["GPS5"][i] for i in keep]
    tel.values["GPS5"] = [tel.values["GPS5"][i] for i in keep]
    frac, gaps = gps_coverage(build_table(tel))
    assert 0.7 < frac < 0.8  # 7 s missing, but the last fix is held for 2 s
    assert len(gaps) == 1 and 6.5 < gaps[0][0] < 7.5 and 11.5 < gaps[0][1] < 12.5  # fix held 2 s
    assert gps_coverage(build_table(fake_tel(gps=False))) == (0.0, [(0.0, 20.0)])


def test_aviation_extreme_pitch_does_not_crash():
    table = build_table(fake_tel())
    for p in (-90, -60, 60, 90):
        for row in table["rows"]:
            row["pitch"] = p
        AviationRenderer(table, 1920, 1080).frame(10)


def test_level_at_with_an_upside_down_camera():
    rows = [{"t": i / 10, "pitch": 0.0, "roll": 179.0 if i % 2 else -179.0} for i in range(100)]
    level_attitude({"rows": rows}, at=5.0)
    assert max(abs(r["roll"]) for r in rows) < 2
