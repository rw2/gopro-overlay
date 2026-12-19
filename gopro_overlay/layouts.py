# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""What differs between gopro-ground, gopro-aviation and gopro-dog. A new layout goes here."""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Callable

from .aviation import ATTITUDE_WARNING, AviationRenderer
from .barks import find_barks, read_audio
from .dog import DogRenderer
from .dogevents import describe, detect
from .ground import GroundRenderer
from .telemetry import level_attitude


@dataclass(frozen=True)
class Layout:
    name: str
    description: str
    add_arguments: Callable[[argparse.ArgumentParser], None]
    make: Callable                     # (table, video, args) -> renderer
    needs_gps: bool = True
    collar: bool = False               # see telemetry.build_table
    warning: str = ""                  # printed before rendering
    analyse: Callable | None = None    # (tel, table, [(path, start)], args): adds to the table
    report: Callable | None = None     # table -> text listing what analyse found


def _shared(args) -> dict:
    return dict(num_font=args.num_font, label_font=args.label_font, satellite=args.satellite)


# ---- ground -----------------------------------------------------------
def _ground_args(ap):
    ap.add_argument("--metric", action="store_true", help="km/h, m, km, °C (default mph, ft, mi, °F)")
    ap.add_argument("--graph-label", choices=["range", "value"], default="range",
                    help="text beside each graph: whole-clip range or current value")


def _ground(table, vid, args):
    return GroundRenderer(table, vid["w"], vid["h"], imperial=not args.metric,
                          graph_label=args.graph_label, **_shared(args))


# ---- aviation ---------------------------------------------------------
def _aviation_args(ap):
    ap.add_argument("--level-at", type=float, metavar="SEC",
                    help="treat the camera's attitude around SEC seconds as level (zeroes the mount)")
    ap.add_argument("--pitch-offset", type=float, default=0.0, metavar="DEG",
                    help="subtract this from pitch (+ = camera tilted down)")
    ap.add_argument("--roll-offset", type=float, default=0.0, metavar="DEG", help="subtract this from roll")
    ap.add_argument("--invert-roll", action="store_true", help="flip the bank direction")
    ap.add_argument("--alt-offset", type=float, default=0.0, metavar="FT",
                    help="add to GPS altitude, e.g. the geoid separation to get MSL")


def _level(tel, table, clips, args):
    if args.level_at is None and not args.pitch_offset and not args.roll_offset:
        return
    dp, dr = level_attitude(table, args.level_at, args.pitch_offset, args.roll_offset)
    print(f"attitude zeroed: removed pitch {dp:+.1f}°, roll {dr:+.1f}°", file=sys.stderr)
    if abs(dp) > 45 or abs(dr) > 45:
        print("  that's a large correction: was the camera really level and facing forward "
              "at that moment? (near straight up or down, roll can't be measured)", file=sys.stderr)


def _aviation(table, vid, args):
    return AviationRenderer(table, vid["w"], vid["h"], invert_roll=args.invert_roll,
                            alt_offset_ft=args.alt_offset, **_shared(args))


# ---- dog --------------------------------------------------------------
def _dog_args(ap):
    ap.add_argument("--metric", action="store_true", help="km/h and km (default mph and mi)")
    ap.add_argument("--sniff-angle", type=float, default=28.0, metavar="DEG",
                    help="camera tilted down at least this far counts as sniffing (default 28)")
    ap.add_argument("--sniff-seconds", type=float, default=2.0, metavar="SEC",
                    help="ignore sniffs shorter than this (default 2)")
    ap.add_argument("--shake-strength", type=float, default=350.0, metavar="DEG/S",
                    help="twisting at least this strong (rms) counts as a shake (default 350)")


def _dog_events(tel, table, clips, args):
    barks, table["has_sound"] = [], False
    for path, start in clips:
        sound = read_audio(path)
        table["has_sound"] |= len(sound) > 0
        barks += [{**b, "start": round(b["start"] + start, 2), "end": round(b["end"] + start, 2)}
                  for b in find_barks(sound)]
    table["events"] = detect(tel, table, args.sniff_angle, args.sniff_seconds, args.shake_strength, barks=barks)
    if tel.device and "HERO9" not in tel.device:
        print(f"note: shakes and sniffs were tuned on a HERO9; {tel.device} may number its sensor axes "
              "differently, so check the list of events against the video", file=sys.stderr)


def _dog(table, vid, args):
    return DogRenderer(table, vid["w"], vid["h"], imperial=not args.metric, **_shared(args))


LAYOUTS = {lay.name: lay for lay in (
    Layout("ground", "GoPro telemetry overlay for ground footage: GPS panel and whole-clip graphs.",
           _ground_args, _ground),
    Layout("aviation", "GoPro telemetry overlay for flying: camera attitude, GS/ALT/VS/TRK/G and route.",
           _aviation_args, _aviation, warning=ATTITUDE_WARNING, analyse=_level),
    Layout("dog", "GoPro telemetry overlay for a camera on a dog's collar: barks, sniffs, shakes, speed and trail.",
           _dog_args, _dog, needs_gps=False, collar=True, analyse=_dog_events,
           report=lambda table: "detected:\n" + describe(table["events"])),
)}
