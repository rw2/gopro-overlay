# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""The detectors against real recordings, labelled by hand: see tests/data/README.md."""
import math
from pathlib import Path

import numpy as np
import pytest

from gopro_overlay.barks import find_barks
from gopro_overlay.dogevents import find_shakes, find_sniffs
from gopro_overlay.gpmf import Telemetry
from gopro_overlay.telemetry import build_table, gps_coverage, standing_spells

DATA = np.load(Path(__file__).parent / "data" / "real_clips.npz")


def motion(tag, *keys):
    tel = Telemetry()
    for k in keys:
        tel.times[k] = DATA[f"{tag}_{k}_t"].astype(float).tolist()
        tel.values[k] = [tuple(v) for v in DATA[f"{tag}_{k}"].astype(float).tolist()]
        tel.duration = tel.times[k][-1]
    return tel


def gps(tag, dur):
    tel = Telemetry(duration=dur)
    tel.times["GPS5"] = DATA[tag + "_t"].tolist()
    tel.values["GPS5"] = [tuple(v) for v in DATA[tag + "_gps"].tolist()]
    tel.times["GPSF"] = tel.times["GPSP"] = DATA[tag + "_ft"].tolist()
    tel.values["GPSF"] = [(v,) for v in DATA[tag + "_fix"].tolist()]
    tel.values["GPSP"] = [(v,) for v in DATA[tag + "_dop"].tolist()]
    return tel


def barks_at(tag):
    at = float(DATA[tag + "_at"])
    return [b for b in find_barks(DATA[tag] / 32768) if b["start"] - .15 <= at + .1 <= b["end"] + .15]


@pytest.mark.parametrize("i", range(12))
def test_bark_confirmed_by_ear(i):
    assert barks_at(f"bark{i:02d}")


@pytest.mark.parametrize("i", range(11))
def test_other_sound_rejected_by_ear(i):
    assert not barks_at(f"other{i:02d}")


@pytest.mark.xfail(reason="a person talking near the camera sounds like a bark", strict=True)
def test_person_talking():
    assert not barks_at("talking")


def test_rapid_barks_counted_separately():
    starts = [b["start"] for b in find_barks(DATA["rapid"] / 32768)]
    groups = [sum(a <= s < b for s in starts) for a, b in ((2, 5), (5.5, 8), (9, 10.5))]
    assert groups == [5, 4, 2]


def test_sniffs_agree_with_labelled_frames():
    right = total = 0
    for clip in ("0403", "0404"):
        rows = [{"t": i / 10, "pitch": float(p)} for i, p in enumerate(DATA["tilt" + clip])]
        found = find_sniffs(rows)
        for label, want in (("sniff", True), ("nosniff", False)):
            for t in DATA[label + clip]:
                total += 1
                right += any(e["start"] <= t <= e["end"] for e in found) == want
    assert total == 56 and right >= 51


def test_shakes_but_not_a_chase():
    assert len(find_shakes(motion("shake1", "GYRO"))) == 1
    assert len(find_shakes(motion("shake2", "GYRO"))) == 1
    assert find_shakes(motion("chase", "GYRO")) == []


def test_standing_still():
    spells = standing_spells(motion("stand", "ACCL", "GYRO"))  # he stood from 0:54 to 1:12
    assert len(spells) == 1 and abs(spells[0][0] - 9) < 1 and abs(spells[0][1] - 27.5) < 1


def test_high_dop_kept_and_startup_jump_dropped_on_a_walk():
    table = build_table(gps("walk", 120.0))
    assert gps_coverage(table)[0] > .85
    xy = np.array(table["track"])
    assert np.ptp(xy, axis=0).max() * 111195 < 200  # the bad start was 390 m away
    assert table["rows"][-1]["max_speed"] * 2.237 < 17


def test_flight_speed_kept_and_altitude_only_with_3d_fix():
    rows = build_table(gps("flight", 180.0))["rows"]  # fix from 8 s, 3D from 77 s
    assert all("speed" in r for r in rows[120:])
    kt = [r["speed"] * 1.944 for r in rows[120:]]
    assert 80 < min(kt) and max(kt) < 115
    assert all(r.get("alt") is None and r.get("vs") is None for r in rows[:740])
    late = [r for r in rows if r.get("alt") is not None]  # includes the moment 3D arrives
    assert len(late) > 1000
    assert all(1700 < r["alt"] * 3.281 < 1950 for r in late)
    assert max(abs(r["vs"]) for r in late if r["vs"] is not None) * 196.85 < 1500
