import math

import pytest

from gopro_overlay import cli
from gopro_overlay.dog import DogRenderer
from gopro_overlay.dogevents import detect
from gopro_overlay.gpmf import Telemetry
from gopro_overlay.telemetry import build_table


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


def test_cli_renders_without_gps(monkeypatch, tmp_path):
    tel, _ = walk(sniff=[(10, 18)])
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"")
    done = []
    monkeypatch.setattr(cli, "read_telemetry", lambda p: tel)
    monkeypatch.setattr(cli, "_probe_video", lambda p: {"w": 1920, "h": 1080, "bitrate": 0})
    monkeypatch.setattr(cli, "_encode", lambda path, rend, vid, out, args: done.append(out.name))
    cli.main_dog([str(clip)])
    assert done == ["a_dog.mp4"]
    with pytest.raises(SystemExit):
        cli.main_ground([str(clip)])
    assert len(done) == 1
