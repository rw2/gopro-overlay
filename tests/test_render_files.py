# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""The commands end to end on small generated videos, with real ffmpeg and made-up telemetry."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time

import pytest
from PIL import Image

from gopro_overlay import cli, encode, satellite
from gopro_overlay.encode import probe_video
from gopro_overlay.gpmf import Telemetry
from test_dog import walk

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
X264 = ["--encoder", "x264", "--crf", "40"]


def make_clip(path, seconds=3):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s=640x360:r=30:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=d={seconds}", "-c:v", "mpeg4", "-c:a", "aac", str(path)], check=True)
    return path


@pytest.fixture
def clip(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "read_telemetry", lambda p: walk(dur=3.0, gps=(0, 3))[0])
    return make_clip(tmp_path / "clip.MP4")


def names(clip):
    return sorted(p.name for p in clip.parent.iterdir())


@pytest.mark.parametrize("main", [cli.main_ground, cli.main_aviation, cli.main_dog])
def test_render(clip, main):
    main([str(clip), *X264, "--suffix", "_out"])
    assert names(clip) == ["clip.MP4", "clip_out.mp4"]
    v = probe_video(str(clip.parent / "clip_out.mp4"))
    assert (v["w"], v["h"]) == (640, 360) and abs(v["duration"] - 3) < .2


@pytest.mark.parametrize("extra", [["--suffix", ""], ["-o", "{clip}"], ["--dump-json", "{clip}"]])
def test_never_writes_over_the_original(clip, extra):
    before = clip.read_bytes()
    with pytest.raises(SystemExit) as e:
        cli.main_dog([str(clip), "--overwrite", *X264, *(a.format(clip=clip) for a in extra)])
    if extra[0] == "--suffix" and not (clip.parent / "CLIP.mp4").exists():
        pytest.skip("disk tells clip.mp4 and clip.MP4 apart")
    assert e.value.code == 2 and clip.read_bytes() == before and names(clip) == ["clip.MP4"]


def test_failed_render_leaves_nothing_and_batch_goes_on(clip, capfd):
    bad = clip.parent / "bad.MP4"
    bad.write_bytes(b"not a video")
    with pytest.raises(SystemExit) as e:
        cli.main_dog([str(bad), str(clip), *X264])
    assert e.value.code == 1 and names(clip) == ["bad.MP4", "clip.MP4", "clip_dog.mp4"]
    assert "bad.MP4: ERROR" in capfd.readouterr().err


def test_failure_keeps_the_previous_output(clip, monkeypatch):
    old = clip.parent / "clip_dog.mp4"
    old.write_bytes(b"earlier render")
    real = encode.probe_video
    monkeypatch.setattr(encode, "probe_video", lambda p: {**real(p), "duration": 1.0})  # looks cut short
    with pytest.raises(SystemExit):
        cli.main_dog([str(clip), *X264, "--overwrite"])
    assert old.read_bytes() == b"earlier render" and names(clip) == ["clip.MP4", "clip_dog.mp4"]


def test_killed_render_leaves_nothing(tmp_path):
    clip = make_clip(tmp_path / "clip.MP4", 60)
    here = os.path.dirname(__file__)
    code = ("import sys; sys.path.insert(0, sys.argv[1])\n"
            "from gopro_overlay import cli; from test_dog import walk\n"
            "cli.read_telemetry = lambda p: walk(dur=60.0, gps=(0, 60))[0]\n"
            "cli.main_dog([sys.argv[2], '--encoder', 'x264', '--rate', '30'])")
    p = subprocess.Popen([sys.executable, "-c", code, here, str(clip)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    partial = tmp_path / "clip_dog.partial.mp4"
    for _ in range(300):
        if partial.exists():
            break
        time.sleep(.1)
    assert partial.exists() and p.poll() is None
    p.send_signal(signal.SIGTERM)
    assert p.wait(20) == 143 and names(clip) == ["clip.MP4"]


def test_existing_output_is_skipped(clip):
    out = clip.parent / "clip_dog.mp4"
    out.write_bytes(b"x")
    cli.main_dog([str(clip), *X264])
    assert out.read_bytes() == b"x"


def test_joined_chapters_carry_on(clip, monkeypatch):
    two = make_clip(clip.parent / "two.MP4")
    whole = walk(dur=6.0, sniff=[(0.2, 2.8)], gps=(0, 6))[0]
    halves = [Telemetry(duration=3.0), Telemetry(duration=3.0)]
    for key, times in whole.times.items():
        for t, v in zip(times, whole.values[key]):
            halves[t >= 3].add(key, t % 3, v)
    parts = {str(clip): halves[0], str(two): halves[1]}
    monkeypatch.setattr(cli, "read_telemetry", parts.__getitem__)
    table = clip.parent / "t.json"
    cli.main_dog([str(clip), str(two), "--join", *X264, "--dump-json", str(table)])
    assert names(clip) == ["clip.MP4", "clip_dog.mp4", "t.json", "two.MP4", "two_dog.mp4"]
    t = json.loads(table.read_text())
    assert t["duration"] == 6 and t["rows"][-1]["dist"] > 15 and [e["kind"] for e in t["events"]] == ["sniff"]


def test_preview_and_bad_numbers(clip, capfd):
    cli.main_dog([str(clip), "--preview", "1"])
    assert "clip_dog_1s.png" in names(clip)
    with pytest.raises(SystemExit):
        cli.main_dog([str(clip), "--preview", "99"])
    assert "past the end" in capfd.readouterr().err
    for bad in (["--rate", "0"], ["--rate", "nan"], ["--preview", "-1"]):
        with pytest.raises(SystemExit) as e:
            cli.main_dog([str(clip), *bad])
        assert e.value.code == 2


@pytest.mark.parametrize("main", [cli.main_ground, cli.main_aviation, cli.main_dog])
def test_satellite_failure_is_reported_before_rendering(clip, main, monkeypatch, capfd):
    def fail(bounds, size):
        raise satellite.SatelliteError("server is down")
    monkeypatch.setattr(satellite, "fetch", fail)
    with pytest.raises(SystemExit) as e:
        main([str(clip), *X264, "--satellite"])
    assert e.value.code == 1 and names(clip) == ["clip.MP4"]
    assert "server is down" in capfd.readouterr().err
    monkeypatch.setattr(satellite, "fetch", lambda b, size: Image.new("RGBA", size, (90, 120, 80, 255)))
    main([str(clip), *X264, "--satellite", "--suffix", "_sat"])
    assert names(clip) == ["clip.MP4", "clip_sat.mp4"]
