# gopro-overlay

Burns GoPro telemetry into a copy of the video. One codebase, three commands:

- **`gopro-ground`**: for ground footage. GPS panel (route, speed, elevation,
  heading, distance, coordinates) and whole-clip graphs (speed, elevation,
  audio, camera temp, g-force, rotation) with a moving playhead.
- **`gopro-aviation`**: for flying. Camera attitude indicator, big GS (kt),
  ALT (ft, GPS), VS (fpm), TRK and G readouts, and the route. No graphs.
- **`gopro-dog`**: for a camera hanging from a dog's collar. What he's up to
  (sniffing, shaking, zoomies...), counts of shakes and sniffs, dog time, and,
  when there's GPS, a speed dial and a paw-print trail. Works without GPS.

The original file is never modified.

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
`--max-dop 5` (drop GPS samples less precise than this), `--dump-json`,
`--no-telemetry-track`, `--overwrite`, `--num-font`, `--label-font`.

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
footage. To check: fly a steady 360° turn and compare the indicator with the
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
- **Overboard**: no movement for 10 s or more, with a shake or jolt in the 10 s
  before. Sniffs and GPS are ignored from then on. Without a jolt it shows as
  "holding still"; a chapter that begins after the camera fell off does too.

Tuned on two HERO9 clips of one dog, lens facing forward, with the same clips
used to check it: sniffs agreed with 51 of 56 hand-labelled frames, and both
known shakes were found with no false ones seen. Another dog, mount or camera may need other
thresholds. Walk/trot/zoomies come from GPS speed (2, 5 and 12 mph). That part
and the trail have only been tested with synthetic GPS. Barks aren't detected.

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
3. `ground.py`, `aviation.py` and `dog.py` draw RGBA frames with Pillow (shared pieces in
   `draw.py`) on a 1920-wide canvas whose height matches the video's aspect
   ratio; everything is bottom-anchored.
4. `cli.py` pipes the frames to ffmpeg, which scales and composites them over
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
  is processed on its own; graphs and distance restart per chapter.
- GPS parsing is covered by synthetic tests (GPS5 and GPS9) but hasn't yet
  been run on a real clip with GPS.
- The route is drawn on a plain panel. A street map underneath would need a
  map tile service.

## Tests

    .venv/bin/pytest -q
