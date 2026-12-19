# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
import math

import numpy as np
import pytest

from gopro_overlay import cli, layouts
from gopro_overlay.barks import FS, find_barks
from gopro_overlay.dog import DogRenderer
from gopro_overlay.dogevents import describe, detect
from gopro_overlay.gpmf import Telemetry
from gopro_overlay.telemetry import build_table, drop_jumps, gps_points


def walk(dur=60.0, sniff=(), shake=(), gallop=(), still=(), gps=None):
    """A synthetic walk. Each argument is a list of (start, end) seconds."""
    within = lambda t, spans: any(a <= t < b for a, b in spans)
    tel = Telemetry(duration=dur)
    for i in range(int(dur * 200)):
        t = i / 200
        x = y = z = 0.0
        if not within(t, still):
            x = 0.5 * math.sin(2 * math.pi * t)
        if within(t, shake):
            z = 20 * math.sin(2 * math.pi * 5.5 * t)
        if within(t, gallop):
            y, z = 20 * math.sin(2 * math.pi * 3 * t), 10 * math.sin(2 * math.pi * 5 * t)
        tel.add("GYRO", t, (x, y, z))
        if i % 4 == 0:
            p = math.radians(45 if within(t, sniff) else 5)
            tel.add("GRAV", t, (0.0, -math.cos(p), math.sin(p)))
    if gps:
        for i in range(int(gps[0] * 18), int(gps[1] * 18)):
            t = i / 18
            tel.add("GPS5", t, (44 + 0.0003 * math.sin(t / 9), -93 + 0.0004 * math.cos(t / 9), 260, 3.0, 3.0))
    table = build_table(tel)
    table["events"] = detect(tel, table)
    return tel, table


def kinds(table, kind):
    return [e for e in table["events"] if e["kind"] == kind]


def test_sniffs_found_and_short_dips_ignored():
    _, table = walk(sniff=[(10, 18), (30, 31)])
    (e,) = kinds(table, "sniff")
    assert abs(e["start"] - 10) < 0.6 and abs(e["end"] - 18) < 0.8


def test_shake_found_but_not_gallop():
    _, table = walk(shake=[(20, 21.5)], gallop=[(40, 45)])
    (e,) = kinds(table, "shake")
    assert 19.4 <= e["start"] <= 20.2 and 21.3 <= e["end"] <= 22.1 and 4.5 <= e["hz"] <= 7


def test_overboard_needs_a_jolt_and_hides_sniffs():
    # it lands lens down, which must not count as sniffing
    _, table = walk(shake=[(20, 21)], still=[(22, 60)], sniff=[(21, 60)])
    (e,) = kinds(table, "overboard")
    assert e["start"] < 22.5 and e["end"] > 59 and not kinds(table, "sniff") and not kinds(table, "still")
    _, table = walk(still=[(22, 60)])
    assert kinds(table, "still") and not kinds(table, "overboard")


def test_status_over_time():
    _, table = walk(sniff=[(10, 18)], shake=[(20, 21)], still=[(22, 60)])
    r = DogRenderer(table, 1920, 1080)
    assert r.status(5)["mode"] == "ON PATROL"
    assert r.status(12)["mode"] == "SNIFFING" and r.status(12)["banner"] is None
    assert r.status(17)["banner"][0] == "SERIOUS SNIFF"
    assert r.status(20.5)["mode"] == "SHAKING"
    s = r.status(50)
    assert s["mode"] == "OVERBOARD" and s["banner"][0] == "CAMERA OVERBOARD"
    assert s["shakes"] == 1 and s["sniffs"] == 1 and s["worn"] < 22


def test_gps_panels_only_for_fixes_on_the_dog():
    fall = dict(shake=[(20, 21)], still=[(22, 60)])
    assert not DogRenderer(walk()[1], 1920, 1080).has_gps
    assert not DogRenderer(walk(gps=(40, 60), **fall)[1], 1920, 1080).has_gps
    assert DogRenderer(walk(gps=(0, 60), **fall)[1], 1920, 1080).has_gps


@pytest.mark.parametrize("gps", [None, (0, 60), (30, 45)])
@pytest.mark.parametrize("size", [(1920, 1080), (2704, 2028)])
def test_frames(gps, size):
    r = DogRenderer(walk(sniff=[(10, 18), (35, 40)], gps=gps)[1], *size)
    for f in (0, 120, 380, 599, 9999):
        im = r.frame(f)
        assert im.mode == "RGBA" and im.size == (1920, round(1920 * size[1] / size[0]))


def test_no_motion_data():
    tel = Telemetry(duration=5.0)
    tel.add("TMPC", 0.0, (20,))
    table = build_table(tel)
    table["events"] = detect(tel, table)
    assert table["events"] == []
    DogRenderer(table, 1920, 1080).frame(10)


def test_only_the_dog_renders_without_gps(monkeypatch, tmp_path):
    tel, _ = walk(sniff=[(10, 18)])
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"")
    done = []
    monkeypatch.setattr(cli, "read_telemetry", lambda p: tel)
    monkeypatch.setattr(layouts, "read_audio", lambda p: np.zeros(0))
    monkeypatch.setattr(cli, "probe_video", lambda p: {"w": 1920, "h": 1080, "bitrate": 0, "duration": 60.0})
    monkeypatch.setattr(cli, "render", lambda path, rend, vid, out, *_: done.append(out.name))
    cli.main_dog([str(clip)])
    assert done == ["a_dog.mp4"]
    with pytest.raises(SystemExit):
        cli.main_ground([str(clip)])
    assert len(done) == 1


def test_missing_sensors_are_not_shown_as_zero():
    tel, _ = walk()
    tel.times.pop("GRAV"), tel.values.pop("GRAV")
    table = build_table(tel)
    table["events"], table["has_sound"] = detect(tel, table), False
    assert DogRenderer(table, 1920, 1080).knows == {"barks": False, "shakes": True, "sniffs": False}


def test_gps_ignores_dop_and_drops_startup_jump():
    tel = Telemetry(duration=60.0)
    for i in range(60):
        tel.add("GPSF", float(i), (3,))
        tel.add("GPSP", float(i), (900,))  # DOP 9
    for i in range(60 * 18):
        t = i / 18
        wobble = 4e-6 * (-1) ** i  # about half a metre
        far = 0.004 if t < 4 else 0.0  # 400 m off until it settles
        tel.add("GPS5", t, (44 + far + wobble + t * 1.8e-5, -93, 260, 2.0, 2.0))
    assert not build_table(tel, max_dop=5)["has_gps"]
    pts = drop_jumps(gps_points(tel, math.inf))
    assert pts[0].t == pytest.approx(4, abs=0.1) and pts[-1].t > 59
    last = build_table(tel, max_dop=math.inf, collar=True)["rows"][-1]
    assert last["dist"] == pytest.approx(112, abs=2)  # 2 m/s for 56 s


def sound(*events, dur=12.0):
    """Quiet noise with (start, length, [(hz, amplitude), ...]) tones on top."""
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.0005, int(dur * FS))
    for start, length, tones in events:
        t = np.arange(int(length * FS)) / FS
        i = int(start * FS)
        x[i:i + len(t)] += np.hanning(len(t)) * sum(a * np.sin(2 * np.pi * hz * t) for hz, a in tones)
    return x


BARK = [(450, .4), (900, .2)]


def test_barks_found_and_other_sounds_ignored():
    x = sound((2, .4, BARK), (5, .4, [(90, .4), (450, .1)]),  # footstep thump
              (7, .4, [(450, .2), (2500, .2)]),                # too much treble
              (9, .4, [(900, .4)]))                            # too high
    (b,) = find_barks(x)
    assert b["start"] == pytest.approx(2, abs=.1) and b["pitch"] == pytest.approx(450, abs=15)
    assert find_barks(np.zeros(0)) == [] and find_barks(np.zeros(FS * 3)) == []


def test_barks_counted_until_the_camera_comes_off():
    tel, table = walk(shake=[(20, 21)], still=[(22, 60)])
    barks = [{"kind": "bark", "start": s, "end": s + .4, "pitch": 450} for s in (5.0, 8.0, 40.0)]
    table["events"] = detect(tel, table, barks=barks)
    assert len(kinds(table, "bark")) == 2
    r = DogRenderer(table, 1920, 1080)
    assert r.status(4)["barks"] == 0 and r.status(5.5)["banner"] == ("WOOF!", "bark number 1")
    assert r.status(7)["banner"] is None and r.status(50)["barks"] == 2


def test_speed_and_position_held_while_standing():
    tel = Telemetry(duration=40.0)
    for i in range(40 * 200):
        t = i / 200
        k = 0.02 if 10 <= t < 30 else 1.0
        tel.add("ACCL", t, (9.8 + 4 * k * math.sin(12 * t), 0.0, 0.0))
        tel.add("GYRO", t, (2 * k * math.sin(6 * t), 0.0, 0.0))
    for i in range(40 * 18):
        t = i / 18
        tel.add("GPS5", t, (44 + 1e-5 * t, -93, 260, 1.0, 1.0))  # wanders on regardless
    table = build_table(tel, max_dop=math.inf, collar=True)
    rows = table["rows"]
    assert all(r["speed"] == 0 and r["standing"] for r in rows[112:288])
    assert len({r["lat"] for r in rows[112:288]}) == 1 and rows[112]["dist"] == rows[288]["dist"]
    assert rows[50]["speed"] == 1.0 and rows[350]["speed"] == 1.0 and not rows[350]["standing"]
    table["events"] = []
    r = DogRenderer(table, 1920, 1080)
    assert r.status(20)["mode"] == "HOLDING STILL" and r.status(35)["mode"] == "WALKING"


def test_string_of_barks_counted_one_by_one():
    x = sound(*[(2 + .3 * k, .28, BARK) for k in range(5)])
    b = find_barks(x)
    assert len(b) == 5 and all(p["end"] <= q["start"] + .011 for p, q in zip(b, b[1:]))
    assert "x5" in describe(b)
    assert len(find_barks(sound(*[(2 + .3 * k, .28, [(190, .4), (380, .2)]) for k in range(5)]))) == 0  # talking
