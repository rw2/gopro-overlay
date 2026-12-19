# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Aerial pictures from the USGS National Map: public domain, no account, US only.

Asking for one tells the USGS server which area is wanted, so this is only used
when --satellite is given.
"""
from __future__ import annotations

import io
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache

from PIL import Image

URL = "https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPPlus/ImageServer/exportImage"
CREDIT = "Imagery: USGS"
TRIES = 4


class SatelliteError(ValueError):
    pass


@lru_cache(maxsize=8)  # --join asks for the same picture once per chapter
def fetch(bounds: tuple[float, float, float, float], size: tuple[int, int]) -> Image.Image:
    """The picture of (west, south, east, north) in degrees, stretched to exactly `size`."""
    query = urllib.parse.urlencode({
        "bbox": ",".join(f"{v:.7f}" for v in bounds), "bboxSR": 4326, "imageSR": 4326,
        "size": f"{size[0]},{size[1]}", "adjustAspectRatio": "false", "format": "jpgpng", "f": "image",
        "interpolation": "RSP_BilinearInterpolation"})
    print("getting the satellite picture from USGS...", file=sys.stderr)
    for attempt in range(TRIES):
        try:
            with urllib.request.urlopen(f"{URL}?{query}", timeout=60) as r:
                im = Image.open(io.BytesIO(r.read())).convert("RGBA")
            break
        except (OSError, urllib.error.URLError) as e:  # also an error page instead of a picture
            if attempt == TRIES - 1:
                raise SatelliteError(f"couldn't get the satellite picture ({e}); "
                                     "try again later, or leave out --satellite") from e
            time.sleep(2 * (attempt + 1))
    if im.getextrema()[3][1] == 0:
        raise SatelliteError("there's no satellite picture for this place (USGS only covers the US); "
                             "leave out --satellite")
    return im
