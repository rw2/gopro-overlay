# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""The picture under the track. Never goes online."""
import io
import math

import pytest
from PIL import Image

from gopro_overlay import satellite
from gopro_overlay.draw import Route

BOX = (100, 50, 500, 250)
TRACK = [(44.0, -93.0), (44.001, -93.004), (44.002, -93.001)]


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def fetch(bounds, size):
        calls.append((bounds, size))
        return Image.new("RGBA", size, (250, 250, 250, 255))
    monkeypatch.setattr(satellite, "fetch", fetch)
    return calls


def test_picture_lines_up_with_the_track(asked):
    rt = Route(TRACK, BOX, sat=True)
    (west, south, east, north), size = asked[0]
    assert size == (400, 200)
    for (lat, lon), (x, y) in zip(TRACK, rt.px):
        assert x == pytest.approx(BOX[0] + (lon - west) / (east - west) * 400, abs=.01)
        assert y == pytest.approx(BOX[1] + (north - lat) / (north - south) * 200, abs=.01)
    # square on the ground, not squashed
    wide, high = (east - west) * math.cos(math.radians(44)), north - south
    assert wide / high == pytest.approx(2, rel=.001)


def test_parked_camera_gets_a_sensible_area(asked):
    Route([(44.0, -93.0)] * 3, BOX, sat=True)
    west, _, east, _ = asked[0][0]
    assert (east - west) * math.cos(math.radians(44)) * 111195 == pytest.approx(150, rel=.01)


def test_nothing_is_fetched_unless_asked_for(asked):
    assert Route(TRACK, BOX).picture is None and Route([], BOX, sat=True).picture is None
    assert asked == []


def png(alpha):
    b = io.BytesIO()
    Image.new("RGBA", (4, 4), (0, 0, 0, alpha)).save(b, "PNG")
    return b.getvalue()


def test_retries_then_gives_up(monkeypatch):
    answers = [OSError("502"), b"<html>busy</html>", png(255)]

    def urlopen(url, timeout):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return io.BytesIO(a)
    monkeypatch.setattr(satellite.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(satellite.time, "sleep", lambda s: None)
    satellite.fetch.cache_clear()
    assert satellite.fetch((0, 0, 1, 1), (4, 4)).size == (4, 4)
    answers += [OSError("offline")] * satellite.TRIES
    with pytest.raises(satellite.SatelliteError, match="offline"):
        satellite.fetch((0, 0, 2, 2), (4, 4))
    answers += [png(0)]
    with pytest.raises(satellite.SatelliteError, match="only covers the US"):
        satellite.fetch((0, 0, 3, 3), (4, 4))
