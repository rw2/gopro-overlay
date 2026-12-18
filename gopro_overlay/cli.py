"""gopro-ground / gopro-aviation / gopro-dog: burn GoPro telemetry into a copy of the video.

The commands share reading, resampling and encoding; they differ in layout.
"""
from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image

from .gpmf import find_gpmd_stream, read_telemetry
from .aviation import ATTITUDE_WARNING, AviationRenderer
from .dog import DogRenderer
from .dogevents import describe, detect
from .ground import GroundRenderer
from .telemetry import build_table, gps_coverage, level_attitude


def _probe_video(path: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams",
                          "-of", "json", path], check=True, capture_output=True).stdout
    s = json.loads(out)["streams"][0]
    w, h = int(s["width"]), int(s["height"])
    rot = 0
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    return {"w": w, "h": h, "bitrate": int(s.get("bit_rate") or 0)}


def _has_encoder(name: str) -> bool:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return f" {name} " in out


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


def _info(path: str, tel, table) -> None:
    print(f"{path}")
    print(f"  device: {tel.device or 'unknown'}   duration: {tel.duration:.2f} s")
    keys = sorted(tel.times)
    print("  telemetry streams: " + (", ".join(f"{k}({len(tel.times[k])})" for k in keys) or "none"))
    print(f"  GPS: {_gps_status(tel, table)[0]}")


def _overlay_still(path: str, sec: float, rend, vid: dict, out: Path) -> None:
    png = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(sec), "-i", path, "-frames:v", "1",
                          "-f", "image2pipe", "-vcodec", "png", "-"],
                         check=True, capture_output=True).stdout
    frame = Image.open(io.BytesIO(png)).convert("RGBA")
    ov = rend.frame(int(round(sec * rend.rate))).resize(frame.size, Image.LANCZOS)
    Image.alpha_composite(frame, ov).convert("RGB").save(out)
    print(f"wrote {out}")


def _encode(path: str, rend, vid: dict, out: Path, args) -> None:
    enc = args.encoder
    if enc == "auto":
        enc = "videotoolbox" if _has_encoder("h264_videotoolbox") else "x264"
    if enc == "videotoolbox":
        codec = "hevc_videotoolbox" if args.codec == "hevc" else "h264_videotoolbox"
        br = args.bitrate or (f"{max(8, round(vid['bitrate'] / 1e6 * 0.95))}M" if vid["bitrate"] else "40M")
        vargs = ["-c:v", codec, "-b:v", br]
        if args.codec == "hevc":
            vargs += ["-tag:v", "hvc1"]
    else:
        codec = "libx265" if args.codec == "hevc" else "libx264"
        vargs = ["-c:v", codec, "-crf", str(args.crf), "-preset", "medium"]
        if args.codec == "hevc":
            vargs += ["-tag:v", "hvc1"]
    n = len(rend.rows)
    cmd = ["ffmpeg", "-v", "error", "-stats", "-y" if args.overwrite else "-n",
           "-i", path,
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{1920}x{rend.H}",
           "-framerate", str(rend.rate), "-i", "pipe:0",
           "-filter_complex",
           f"[1:v]scale={vid['w']}:{vid['h']}[ov];[0:v][ov]overlay=0:0:eof_action=repeat:shortest=1:format=auto[v]",
           "-map", "[v]", "-map", "0:a?"]
    if not args.no_telemetry_track:
        idx = find_gpmd_stream(path)
        if idx is not None:
            cmd += ["-map", f"0:{idx}", "-c:d", "copy", "-tag:d", "gpmd"]
    cmd += vargs + ["-c:a", "copy", "-movflags", "+faststart", str(out)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for f in range(n):
            p.stdin.write(rend.frame(f).tobytes())
            if f % int(30 * rend.rate) == 0:
                print(f"\noverlay {f / rend.rate:.0f}/{(n - 1) / rend.rate:.0f} s", file=sys.stderr)
        p.stdin.close()
    except BrokenPipeError:
        pass
    if p.wait() != 0:
        sys.exit(f"ffmpeg failed for {path} (exit {p.returncode})")
    print(f"\nwrote {out}")


LAYOUTS = {
    "ground": "GoPro telemetry overlay for ground footage: GPS panel and whole-clip graphs.",
    "aviation": "GoPro telemetry overlay for flying: camera attitude, GS/ALT/VS/TRK/G and route.",
    "dog": "GoPro telemetry overlay for a camera on a dog's collar: sniffs, shakes, speed and trail.",
}


def _parser(layout: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"gopro-{layout}", description=LAYOUTS[layout])
    ap.add_argument("inputs", nargs="+", help="GoPro MP4 files")
    ap.add_argument("-o", "--output", help="output file (single input only)")
    ap.add_argument("--out-dir", help="folder for outputs (default: next to each input)")
    ap.add_argument("--suffix", default=f"_{layout}", help=f"added to output names (default: _{layout})")
    ap.add_argument("--info", action="store_true", help="print what telemetry the clip has, then stop")
    ap.add_argument("--preview", type=float, metavar="SEC",
                    help="write one PNG with the overlay at SEC seconds instead of a video")
    ap.add_argument("--dump-json", metavar="PATH", help="also write the resampled telemetry table")
    ap.add_argument("--rate", type=float, default=10.0, help="overlay updates per second (default 10)")
    ap.add_argument("--max-dop", type=float, default=5.0, help="drop GPS samples less precise than this")
    ap.add_argument("--codec", choices=["h264", "hevc"], default="h264")
    ap.add_argument("--encoder", choices=["auto", "videotoolbox", "x264"], default="auto")
    ap.add_argument("--bitrate", help="videotoolbox bitrate, e.g. 40M (default: ~source)")
    ap.add_argument("--crf", type=int, default=18, help="x264/x265 quality (default 18)")
    ap.add_argument("--no-telemetry-track", action="store_true",
                    help="don't copy the original GPMF track into the output")
    ap.add_argument("--overwrite", action="store_true")
    if layout != "dog":  # the dog layout works without GPS
        ap.add_argument("--allow-no-gps", action="store_true",
                        help="render clips that have no usable GPS (by default they fail)")
    ap.add_argument("--num-font")
    ap.add_argument("--label-font")
    if layout == "ground":
        ap.add_argument("--metric", action="store_true", help="km/h, m, km, °C (default mph, ft, mi, °F)")
        ap.add_argument("--graph-label", choices=["range", "value"], default="range",
                        help="text beside each graph: whole-clip range or current value")
    elif layout == "dog":
        ap.add_argument("--metric", action="store_true", help="km/h and km (default mph and mi)")
        ap.add_argument("--sniff-angle", type=float, default=28.0, metavar="DEG",
                        help="camera tilted down at least this far counts as sniffing (default 28)")
        ap.add_argument("--sniff-seconds", type=float, default=2.0, metavar="SEC",
                        help="ignore sniffs shorter than this (default 2)")
        ap.add_argument("--shake-strength", type=float, default=350.0, metavar="DEG/S",
                        help="twisting at least this strong (rms) counts as a shake (default 350)")
    else:
        ap.add_argument("--level-at", type=float, metavar="SEC",
                        help="treat the camera's attitude around SEC seconds as level (zeroes the mount)")
        ap.add_argument("--pitch-offset", type=float, default=0.0, metavar="DEG",
                        help="subtract this from pitch (+ = camera tilted down)")
        ap.add_argument("--roll-offset", type=float, default=0.0, metavar="DEG",
                        help="subtract this from roll")
        ap.add_argument("--invert-roll", action="store_true", help="flip the bank direction")
        ap.add_argument("--alt-offset", type=float, default=0.0, metavar="FT",
                        help="add to GPS altitude, e.g. the geoid separation to get MSL")
    return ap


def _renderer(layout: str, table: dict, vid: dict, args):
    common = dict(num_font=args.num_font, label_font=args.label_font)
    if layout == "ground":
        return GroundRenderer(table, vid["w"], vid["h"], imperial=not args.metric,
                              graph_label=args.graph_label, **common)
    if layout == "dog":
        return DogRenderer(table, vid["w"], vid["h"], imperial=not args.metric, **common)
    if args.level_at is not None or args.pitch_offset or args.roll_offset:
        dp, dr = level_attitude(table, args.level_at, args.pitch_offset, args.roll_offset)
        print(f"attitude zeroed: removed pitch {dp:+.1f}°, roll {dr:+.1f}°", file=sys.stderr)
        if abs(dp) > 45 or abs(dr) > 45:
            print("  that's a large correction: was the camera really level and facing forward "
                  "at that moment? (near straight up or down, roll can't be measured)", file=sys.stderr)
    return AviationRenderer(table, vid["w"], vid["h"], invert_roll=args.invert_roll,
                            alt_offset_ft=args.alt_offset, **common)


def run(layout: str, argv=None) -> None:
    ap = _parser(layout)
    args = ap.parse_args(argv)
    if args.output and len(args.inputs) > 1:
        ap.error("-o works with one input; use --out-dir for several")
    if layout == "aviation" and not args.info:
        print(ATTITUDE_WARNING + "\n", file=sys.stderr)

    failed = []
    for path in args.inputs:
        if not Path(path).is_file():
            print(f"{path}: no such file", file=sys.stderr)
            failed.append(path)
            continue
        tel = read_telemetry(path)
        table = build_table(tel, rate=args.rate, max_dop=args.max_dop)
        if layout == "dog":
            table["events"] = detect(tel, table, args.sniff_angle, args.sniff_seconds, args.shake_strength)
        if args.info:
            _info(path, tel, table)
            if layout == "dog":
                print("  detected:\n" + describe(table["events"]))
            continue
        if not tel.times:
            print(f"{path}: no GoPro telemetry track", file=sys.stderr)
            failed.append(path)
            continue
        status, gps_ok = _gps_status(tel, table)
        if gps_ok:
            print(f"{path}: {status}", file=sys.stderr)
        elif layout == "dog":
            print(f"{path}: {status}; leaving out the speed and trail panels", file=sys.stderr)
        elif args.allow_no_gps:
            print(f"{path}: WARNING: {status}; rendering anyway (--allow-no-gps)", file=sys.stderr)
        else:
            print(f"{path}: ERROR: {status}. Not rendering; use --allow-no-gps to render it anyway.",
                  file=sys.stderr)
            failed.append(path)
            continue
        if layout == "dog":
            print("detected:\n" + describe(table["events"]), file=sys.stderr)
        vid = _probe_video(path)
        if vid["w"] < vid["h"]:
            print(f"{path}: portrait video; the layout is designed for landscape", file=sys.stderr)
        rend = _renderer(layout, table, vid, args)
        if args.dump_json:
            Path(args.dump_json).write_text(json.dumps(table))
        src = Path(path)
        folder = Path(args.out_dir) if args.out_dir else src.parent
        if args.preview is not None:
            out = Path(args.output) if args.output else folder / f"{src.stem}{args.suffix}_{args.preview:g}s.png"
            _overlay_still(path, args.preview, rend, vid, out)
            continue
        out = Path(args.output) if args.output else folder / f"{src.stem}{args.suffix}.mp4"
        if out.exists() and not args.overwrite:
            print(f"{out} exists; use --overwrite", file=sys.stderr)
            continue
        _encode(path, rend, vid, out, args)
    if failed:
        print(f"{len(failed)} of {len(args.inputs)} clip(s) not rendered: " + ", ".join(failed),
              file=sys.stderr)
        sys.exit(1)


def main_ground(argv=None) -> None:
    run("ground", argv)


def main_aviation(argv=None) -> None:
    run("aviation", argv)


def main_dog(argv=None) -> None:
    run("dog", argv)
