# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""gopro-ground / gopro-aviation / gopro-dog: burn GoPro telemetry into a copy of the video.

The commands share reading, resampling and encoding; layouts.py holds what differs.
"""
from __future__ import annotations

import argparse
import json
import math
import signal
import struct
import subprocess
import sys
from pathlib import Path

from .encode import ClipError, probe_video, render, still
from .gpmf import join, read_telemetry
from .layouts import LAYOUTS, Layout
from .telemetry import build_table, gps_coverage


def _mmss(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def _gps_status(tel, table) -> tuple[str, bool]:
    """A one-line description of the clip's GPS, and whether it has any usable fix."""
    if not (tel.has("GPS5") or tel.has("GPS9")):
        return "no GPS recorded (GPS was off on the camera, or the model has none)", False
    if not table["has_gps"]:
        return "GPS recorded, but it never got a usable fix", False
    frac, gaps = gps_coverage(table)
    msg = f"GPS fix for {frac:.0%} of the clip"
    if gaps:
        shown = ", ".join(f"{_mmss(a)}–{_mmss(b)}" for a, b in gaps[:4])
        more = f" and {len(gaps) - 4} more" if len(gaps) > 4 else ""
        msg += f"; no fix {shown}{more}"
    return msg, True


def _info(name: str, tel, table) -> None:
    print(name)
    print(f"  device: {tel.device or 'unknown'}   duration: {tel.duration:.2f} s")
    keys = sorted(tel.times)
    print("  telemetry streams: " + (", ".join(f"{k}({len(tel.times[k])})" for k in keys) or "none"))
    print(f"  GPS: {_gps_status(tel, table)[0]}")


def _number(least: float, inclusive: bool):
    def parse(text: str) -> float:
        v = float(text)
        if not math.isfinite(v) or v < least or (v == least and not inclusive):
            raise argparse.ArgumentTypeError(f"must be {'at least' if inclusive else 'more than'} {least:g}")
        return v
    parse.__name__ = "number"
    return parse


def _parser(layout: Layout) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"gopro-{layout.name}", description=layout.description)
    ap.add_argument("inputs", nargs="+", help="GoPro MP4 files")
    ap.add_argument("-o", "--output", help="output file (single input only)")
    ap.add_argument("--out-dir", help="folder for outputs (default: next to each input)")
    ap.add_argument("--suffix", default=f"_{layout.name}",
                    help=f"added to output names (default: _{layout.name})")
    ap.add_argument("--join", action="store_true",
                    help="the inputs are consecutive chapters of one recording, in order: counts, distance, "
                         "route and graphs carry on from one to the next (still one output per input)")
    ap.add_argument("--info", action="store_true", help="print what telemetry the clip has, then stop")
    ap.add_argument("--preview", type=_number(0, True), metavar="SEC",
                    help="write one PNG with the overlay at SEC seconds instead of a video")
    ap.add_argument("--dump-json", metavar="PATH",
                    help="also write the resampled telemetry table (single input, or --join)")
    ap.add_argument("--satellite", action="store_true",
                    help="put a satellite picture under the GPS track (US only; needs the internet, "
                         "and tells the USGS map server which area the clip is from)")
    ap.add_argument("--rate", type=_number(0, False), default=10.0,
                    help="overlay updates per second (default 10)")
    ap.add_argument("--max-dop", type=float, default=math.inf,
                    help="drop GPS samples whose reported DOP is higher than this (default: no limit, "
                         "because the HERO9 reports a high DOP for good fixes)")
    ap.add_argument("--codec", choices=["h264", "hevc"], default="h264")
    ap.add_argument("--encoder", choices=["auto", "videotoolbox", "x264"], default="auto")
    ap.add_argument("--bitrate", help="videotoolbox bitrate, e.g. 40M (default: ~source)")
    ap.add_argument("--crf", type=int, default=18, help="x264/x265 quality (default 18)")
    ap.add_argument("--no-telemetry-track", action="store_true",
                    help="leave the camera's telemetry, including exactly where it was filmed, "
                         "out of the output file (it's kept by default)")
    ap.add_argument("--overwrite", action="store_true", help="replace existing outputs (never an input)")
    if layout.needs_gps:
        ap.add_argument("--allow-no-gps", action="store_true",
                        help="render clips that have no usable GPS (by default they fail)")
    ap.add_argument("--num-font")
    ap.add_argument("--label-font")
    layout.add_arguments(ap)
    return ap


def _output(path: str, args) -> Path:
    if args.output:
        return Path(args.output)
    src = Path(path)
    folder = Path(args.out_dir) if args.out_dir else src.parent
    if args.preview is not None:
        return folder / f"{src.stem}{args.suffix}_{args.preview:g}s.png"
    return folder / f"{src.stem}{args.suffix}.mp4"


def _same_file(a: Path, b: Path) -> bool:
    """Also true for clip.mp4 and clip.MP4 on a disk that ignores case."""
    try:
        return a.samefile(b)
    except OSError:
        return a.resolve() == b.resolve()


def _why(e: Exception) -> str:
    if isinstance(e, subprocess.CalledProcessError):
        said = (e.stderr or b"").decode(errors="replace").strip().splitlines()
        return f"{e.cmd[0]} failed" + (f": {said[-1]}" if said else "")
    return str(e) or type(e).__name__


CLIP_PROBLEMS = (ClipError, subprocess.CalledProcessError, OSError, ValueError, struct.error)


def _process(layout: Layout, paths: list[str], args) -> list[str]:
    """Handle one clip, or with --join all of them as one. Returns the clips that failed."""
    for path in paths:
        if not Path(path).is_file():
            raise ClipError(f"{path}: no such file" if len(paths) > 1 else "no such file")
    tels = [read_telemetry(p) for p in paths]
    tel, starts = join(tels)
    table = build_table(tel, rate=args.rate, max_dop=args.max_dop, collar=layout.collar)
    if not tel.times and not args.info:
        raise ClipError("no GoPro telemetry track")
    if layout.analyse:
        layout.analyse(tel, table, list(zip(paths, starts)), args)
    if args.dump_json:
        Path(args.dump_json).write_text(json.dumps(table))
    name = " + ".join(paths)
    if args.info:
        _info(name, tel, table)
        if layout.report:
            print(layout.report(table))
        return []

    status, gps_ok = _gps_status(tel, table)
    if gps_ok or not layout.needs_gps:
        print(f"{name}: {status}", file=sys.stderr)
    elif args.allow_no_gps:
        print(f"{name}: WARNING: {status}; rendering anyway (--allow-no-gps)", file=sys.stderr)
    else:
        raise ClipError(f"{status}. Not rendering; use --allow-no-gps to render it anyway.")
    if layout.report:
        print(layout.report(table), file=sys.stderr)

    failed = []
    for path, start, one in zip(paths, starts, tels):
        out = _output(path, args)
        try:
            if args.preview is None and out.exists() and not args.overwrite:
                print(f"{out} already exists, skipped; use --overwrite to replace it", file=sys.stderr)
                continue
            vid = probe_video(path)
            if vid["w"] < vid["h"]:
                print(f"{path}: portrait video; the layout is designed for landscape", file=sys.stderr)
            rend = layout.make(table, vid, args)
            first = round(start * args.rate)
            if args.preview is not None:
                still(path, args.preview, rend, vid, out, first)
            else:
                render(path, rend, vid, out, args, first, math.ceil(one.duration * args.rate) + 1)
        except CLIP_PROBLEMS as e:
            print(f"{path}: ERROR: {_why(e)}", file=sys.stderr)
            failed.append(path)
    return failed


def run(name: str, argv=None) -> None:
    layout = LAYOUTS[name]
    ap = _parser(layout)
    args = ap.parse_args(argv)
    several = len(args.inputs) > 1
    if args.output and several:
        ap.error("-o works with one input; use --out-dir for several")
    if args.dump_json and several and not args.join:
        ap.error("--dump-json works with one input, or several with --join")
    # nothing we write may land on a clip we were given
    writes = [] if args.info else [_output(p, args) for p in args.inputs]
    writes += [Path(args.dump_json)] if args.dump_json else []
    for out in writes:
        for path in args.inputs:
            if _same_file(out, Path(path)):
                ap.error(f"{out} is the original clip {path}; pick another --suffix, --out-dir or -o")
    if len({str(w.resolve()).lower() for w in writes}) < len(writes):
        ap.error("two outputs would have the same name; run those clips separately")
    if layout.warning and not args.info:
        print(layout.warning + "\n", file=sys.stderr)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so a killed render cleans up

    failed = []
    for group in [args.inputs] if args.join else [[p] for p in args.inputs]:
        try:
            failed += _process(layout, group, args)
        except CLIP_PROBLEMS as e:
            print(f"{' + '.join(group)}: ERROR: {_why(e)}", file=sys.stderr)
            failed += group
    if failed:
        print(f"{len(failed)} of {len(args.inputs)} clip(s) failed: " + ", ".join(failed), file=sys.stderr)
        sys.exit(1)


def main_ground(argv=None) -> None:
    run("ground", argv)


def main_aviation(argv=None) -> None:
    run("aviation", argv)


def main_dog(argv=None) -> None:
    run("dog", argv)
