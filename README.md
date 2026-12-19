# gopro-overlay

Burns GoPro telemetry into a copy of the video. One codebase, three commands:

- **`gopro-ground`**: for ground footage. GPS panel (route, speed, elevation,
  heading, distance, coordinates) and whole-clip graphs (speed, elevation,
  audio, camera temp, g-force, rotation) with a moving playhead.
- **`gopro-aviation`**: for flying. Camera attitude indicator, big GS (kt),
  ALT (ft, GPS), VS (fpm), TRK and G readouts, and the route. No graphs.
- **`gopro-dog`**: for a camera hanging from a dog's collar. What he's up to
  (sniffing, shaking, zoomies...), counts of barks, shakes and sniffs, dog time, and,
  when there's GPS, a speed dial and a paw-print trail. Works without GPS.

The original is never modified: the commands refuse to write to a file they were
given, and a render only gets its final name once it's complete.

**Outputs say where they were filmed.** The camera's telemetry track, with the exact
GPS route, is copied into each output so it can be used again. Before sharing a video,
render it with `--no-telemetry-track` to leave that out. (The route, and on the ground
layout the coordinates, are still visible in the picture.)

## Setup

    python3 -m venv .venv && .venv/bin/pip install -e '.[test]'

Needs `ffmpeg` and `ffprobe` on PATH.

## Use

    .venv/bin/gopro-ground --info clip.MP4                  # what telemetry is in it
    .venv/bin/gopro-ground clip.MP4 --preview 300           # one PNG at 5:00
    .venv/bin/gopro-ground clip.MP4                         # writes clip_ground.mp4 beside it
    .venv/bin/gopro-aviation flight.MP4 --level-at 12       # writes flight_aviation.mp4

Shared options: `--out-dir`, `-o`, `--suffix`, `--codec hevc`, `--encoder x264`,
`--bitrate 40M`, `--crf`, `--rate` (overlay updates/s, default 10),
`--max-dop` (drop GPS samples with a higher reported DOP; no limit by default), `--dump-json`,
`--satellite`, `--no-telemetry-track`, `--overwrite`, `--num-font`, `--label-font`.

Long recordings come as several files. To have counts, distance, route and graphs carry
on from one to the next, give them in order with `--join`:

    .venv/bin/gopro-dog GOPR0405-01.MP4 GOPR0405-02.MP4 --join   # still writes two files

If one clip fails, the rest are still done, and the exit status is 1.

### Satellite picture under the track

    .venv/bin/gopro-dog clip.MP4 --satellite

Puts an aerial picture under the route, in any of the three layouts. It comes from the
[USGS National Map](https://www.usgs.gov/programs/national-geospatial-program/national-map):
public domain, no account needed, US only. Things to know:

- It needs the internet, and tells the USGS server which area the clip is from. Nothing
  is sent without `--satellite`.
- It makes the place much easier to recognise in a video you share.
- The server can take 10 to 20 seconds or more. If there's no picture, the clip fails before rendering
  starts, and the message says why.
- Pictures can be a few years old, and are summer ones in most places.

### GPS check

Before rendering, each clip's GPS is checked and reported, e.g.
`GPS fix for 92% of the clip; no fix 0:00–0:41`. A clip with **no usable GPS**
(none recorded, or never got a fix) is **not rendered**: the command prints an
error, moves on to the next clip, and exits with status 1 at the end.
`--allow-no-gps` renders such clips anyway, with a warning. (`gopro-dog` always
renders, and leaves out the speed and trail panels when there's no GPS.) Clips with partial
GPS render normally; the gaps are listed. `--info` reports the same status.

Ground only: `--metric`, `--graph-label range|value`.

Dog only:
- `--metric`
- `--sniff-angle 28`, `--sniff-seconds 2`, `--shake-strength 350`: detection
  thresholds, see below. `--info` lists what was detected and when, without rendering.

Aviation only:
- `--level-at SEC`: treat the camera's attitude around SEC as level, which
  zeroes the mount offset. Pick a moment of straight-and-level flight, or
  sitting level on the ramp.
- `--pitch-offset DEG`, `--roll-offset DEG`: fixed corrections instead of, or on top of, `--level-at`.
- `--invert-roll`: if banks show the wrong way.
- `--alt-offset FT`: added to GPS altitude, e.g. to go from ellipsoid height to MSL.

### The aviation attitude indicator: read this

`gopro-aviation` prints this warning on every run, because it matters:
the attitude comes from the GoPro's own sensor fusion (its gravity vector),
not an aircraft instrument. It should hold through brief turns, but in a
sustained coordinated turn the accelerometer keeps reporting "down = cabin
floor", so it may drift toward reading less bank than flown. It assumes the
camera faces forward. The direction of roll hasn't been verified on flight
footage, but one clip suggests it's backwards for a forward-facing camera: with the
camera facing aft, which mirrors roll, a left bank showed as left. If so, forward-facing
clips need `--invert-roll`. An upside-down mount needs `--level-at`. To check: fly a steady 360° turn and compare the indicator with the
real horizon in the video.

Altitude is GPS altitude, not pressure altitude, and may be height above the
WGS84 ellipsoid rather than MSL (about 100 ft different in parts of the US);
`--alt-offset` corrects it. GS is groundspeed, not airspeed. VS is the GPS
altitude change across about 3 s.

### How the dog events are detected

Every run prints the list of detected events with times, so they can be checked
against the video. The rules are in `dogevents.py`:

- **Sniff**: the camera tips down when his nose goes to the ground. A sniff
  starts at `--sniff-angle` degrees down (1 s average) and ends 4° above that.
  Eating, digging or climbing with his head down count too.
- **Shake**: back-and-forth twisting of at least 4 Hz, stronger about the lens
  axis than about the other two. Running swings the camera as hard, but slower
  and mostly about the other axes.
- **Bark** (`barks.py`, from the sound): a loud burst pitched 300-600 Hz,
  with little energy under 200 Hz or over 1500 Hz. Strings of barks are split
  where the level dips 6 dB. Tuned on one dog, from 24 sounds checked by ear; the
  one it still gets wrong is a person talking near the camera. It can't tell him
  from another dog up close.
- **Overboard**: no movement for 10 s or more, with a shake or jolt in the 10 s
  before. Sniffs and GPS are ignored from then on. Without a jolt it shows as
  "holding still"; a chapter that begins after the camera fell off does too.

GPS claims up to 4 mph while he stands still, so when the accelerometer and gyro are
quiet for a second or more, speed is 0 and the position is held.

A count shows as "–" if the camera has no sensor or sound for it. The sniff and shake
rules assume the HERO9's sensor axes.

Tuned on two HERO9 clips of one dog, lens facing forward, with the same clips
used to check it: sniffs agreed with 51 of 56 hand-labelled frames, and both
known shakes were found with no false ones seen. Another dog, mount or camera may need other
thresholds. Walk/trot/zoomies come from GPS speed (2, 5 and 12 mph).

## What counts as good GPS

- **DOP isn't used** unless you give `--max-dop`. The HERO9 reports a DOP of 7 to 16
  with a steady 3D fix and a good track; a limit of 5 threw away 80% of a real walk
  and 30 s of a real cruise.
- **Jumps are.** Where the position moves much faster than the reported speed, the track
  is cut, and pieces under 5 s are dropped. This removes the wandering before GPS settles.
- **Distance is added up from GPS speed**, not from the positions, whose wobble made a
  real walk come out 60% too long.
- **Altitude and vertical speed need a 3D fix**, and show "–" without one. With a 2D fix
  on a real flight the altitude was 400 ft off and gave vertical speeds near 10,000 fpm.

## How it works

1. `gpmf.py` finds the `gpmd` track with ffprobe, pulls it out with ffmpeg and
   decodes the GPMF KLV stream. Sample times come from each MP4 packet's
   timestamp, spread evenly across the packet.
2. `telemetry.py` resamples to 10 rows a second: g-force (mean over 0.2 s,
   peak over 1 s), rotation rate, tilt from the gravity vector, camera temp,
   audio level, wind/mic flags, and GPS (GPS9 on HERO11+, else GPS5 with
   GPSF fix and GPSP precision). GPS samples without a 2D/3D fix or with DOP
   over `--max-dop` are dropped. Distance only accumulates while moving
   (>0.3 m/s) so a parked camera doesn't drift. Heading comes from positions
   ~1 s apart while moving faster than 0.5 m/s.
3. `layouts.py` lists the layouts: their options, analysis and renderer.
   `ground.py`, `aviation.py` and `dog.py` draw RGBA frames with Pillow (shared pieces in
   `draw.py`) on a 1920-wide canvas whose height matches the video's aspect
   ratio; everything is bottom-anchored.
4. `encode.py` pipes the frames to ffmpeg, which scales and composites them over
   the (auto-rotated) video, copies the audio and the GPMF track, and encodes
   with VideoToolbox (macOS) or libx264.

With `--allow-no-gps`, `gopro-ground` leaves out the GPS panel and speed/elevation
graphs; `gopro-aviation` shows dashes for GS/ALT/VS/TRK and "No GPS" in the
route panel.

## Notes on GoPro fields

- From the gravity vector, pitch is positive when the camera points down
  (checked against footage; the aviation display shows it the usual way, nose
  up positive). The sign of roll hasn't been checked; near straight up or down
  roll is undefined.
- `WNDM` is [wind processing on/off, wind meter]; `MWET` is [mic wet,
  all mics, confidence]. Easy to misread as a single flag.
- `AALP` uses -128 dB to mean "no level yet"; it's treated as missing.
- `SCEN` (scene classification: snow/urban/indoor/water/vegetation/beach) is
  read by nothing here on purpose: on test footage it called snow "water" or
  "beach" most of the time.
- The timecode track and the file's creation time can disagree by tens of
  seconds on a HERO9.
- Long recordings are split into chapters (GX01xxxx, GX02xxxx...). Each file
  is processed on its own unless you use `--join`.
- GPS5 parsing has been run on real HERO9 clips (a walk and a flight); GPS9
  (HERO11 and later) only on synthetic data.

## Tests

    .venv/bin/pytest -q

`test_real_clips.py` checks the detectors and GPS rules against hand-labelled pieces
of real recordings; add to it when a new clip shows a mistake. `test_render_files.py`
runs the commands with real ffmpeg.

## License

Copyright 2026 rw2. Licensed under the Apache License 2.0; see [LICENSE](LICENSE).
