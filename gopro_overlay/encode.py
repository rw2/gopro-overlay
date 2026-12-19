# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Everything that runs ffmpeg on the picture: probing, stills and the final render."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image

from .gpmf import find_gpmd_stream


class ClipError(Exception):
    """Something is wrong with one clip; the others can still be processed."""


def probe_video(path: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams",
                          "-show_entries", "format=duration", "-of", "json", path],
                         check=True, capture_output=True).stdout
    info = json.loads(out)
    if not info.get("streams"):
        raise ClipError("no video track")
    s = info["streams"][0]
    w, h = int(s["width"]), int(s["height"])
    rot = 0
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    return {"w": w, "h": h, "bitrate": int(s.get("bit_rate") or 0),
            "duration": float(s.get("duration") or info["format"]["duration"])}


def _has_encoder(name: str) -> bool:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return f" {name} " in out


def _partial(out: Path) -> Path:
    return out.with_name(f"{out.stem}.partial{out.suffix}")


def still(path: str, sec: float, rend, vid: dict, out: Path, first: int = 0) -> None:
    """One frame with the overlay. `first` is the overlay frame the clip starts at."""
    if sec >= vid["duration"]:
        raise ClipError(f"--preview {sec:g} is past the end ({vid['duration']:.1f} s)")
    png = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(sec), "-i", path, "-frames:v", "1",
                          "-f", "image2pipe", "-vcodec", "png", "-"],
                         check=True, capture_output=True).stdout
    if not png:
        raise ClipError(f"no picture at {sec:g} s")
    frame = Image.open(io.BytesIO(png)).convert("RGBA")
    ov = rend.frame(first + int(round(sec * rend.rate))).resize(frame.size, Image.LANCZOS)
    Image.alpha_composite(frame, ov).convert("RGB").save(out)
    print(f"wrote {out}")


def render(path: str, rend, vid: dict, out: Path, args, first: int = 0, frames: int | None = None) -> None:
    """Burn the overlay into a copy. It is written under a .partial name and renamed
    only when complete, so a file with the final name is always a finished one."""
    enc = args.encoder
    if enc == "auto":
        enc = "videotoolbox" if _has_encoder("h264_videotoolbox") else "x264"
    if enc == "videotoolbox":
        codec = "hevc_videotoolbox" if args.codec == "hevc" else "h264_videotoolbox"
        br = args.bitrate or (f"{max(8, round(vid['bitrate'] / 1e6 * 0.95))}M" if vid["bitrate"] else "40M")
        vargs = ["-c:v", codec, "-b:v", br]
    else:
        codec = "libx265" if args.codec == "hevc" else "libx264"
        vargs = ["-c:v", codec, "-crf", str(args.crf), "-preset", "medium"]
    if args.codec == "hevc":
        vargs += ["-tag:v", "hvc1"]
    n = frames if frames is not None else len(rend.rows) - first
    tmp = _partial(out)
    cmd = ["ffmpeg", "-v", "error", "-stats", "-y",
           "-i", path,
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"1920x{rend.H}",
           "-framerate", str(rend.rate), "-i", "pipe:0",
           "-filter_complex",
           f"[1:v]scale={vid['w']}:{vid['h']}[ov];[0:v][ov]overlay=0:0:eof_action=repeat:shortest=1:format=auto[v]",
           "-map", "[v]", "-map", "0:a?"]
    if not args.no_telemetry_track:
        idx = find_gpmd_stream(path)
        if idx is not None:
            cmd += ["-map", f"0:{idx}", "-c:d", "copy", "-tag:d", "gpmd"]
    cmd += vargs + ["-c:a", "copy", "-movflags", "+faststart", str(tmp)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        try:
            for f in range(n):
                p.stdin.write(rend.frame(first + f).tobytes())
                if f % max(1, int(30 * rend.rate)) == 0:
                    print(f"\noverlay {f / rend.rate:.0f}/{(n - 1) / rend.rate:.0f} s", file=sys.stderr)
            p.stdin.close()
        except BrokenPipeError:
            pass  # ffmpeg stopped reading; its exit status says whether that was a failure
        if p.wait() != 0:
            raise ClipError(f"ffmpeg failed (exit {p.returncode})")
        got = probe_video(str(tmp))["duration"]
        if abs(got - vid["duration"]) > 1.0:
            raise ClipError(f"the render came out {got:.1f} s long instead of {vid['duration']:.1f} s")
        os.replace(tmp, out)
    finally:  # also on Ctrl-C
        if p.poll() is None:
            p.kill()
            p.wait()
        tmp.unlink(missing_ok=True)
    print(f"\nwrote {out}")
