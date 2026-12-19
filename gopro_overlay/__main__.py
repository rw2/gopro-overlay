# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
import sys

from .cli import run

# python -m gopro_overlay [ground|aviation|dog] ...
layout = sys.argv.pop(1) if len(sys.argv) > 1 and sys.argv[1] in ("ground", "aviation", "dog") else "ground"
run(layout)
