# Copyright 2026 rw2
# SPDX-License-Identifier: Apache-2.0
"""Find the dog's barks in the clip's sound.

Tuned on one dog with the camera hanging at his throat, from 24 sounds checked by
ear and a stretch of rapid barking. Up close his barks are loud, tonal (about
320-550 Hz) and muffled: almost nothing above 1500 Hz. Footsteps and knocks have a
low thump or more treble. A person talking near the camera can pass for a bark.
"""
from __future__ import annotations

import subprocess

import numpy as np

FS = 16000
FRAME, HOP = 512, 160
ONSET_DB = 10.0              # how far a sound must rise above its surroundings to be looked at
MIN_RISE_DB, MIN_LEVEL = 22.0, 17.0
MAX_LOW_DB = -6.0            # share of energy under 200 Hz
MAX_TOP_DB = -17.0           # share of energy over 1500 Hz
PITCH = (300.0, 600.0)
LENGTH = (0.17, 4.0)         # s, of a bark or a string of them
DIP_DB = 6.0                 # how far the level drops between two barks in a string
MIN_GAP = 0.15               # s between barks
QUIETER_DB = 20.0            # peaks this far below the loudest in the string don't count


def read_audio(path: str) -> np.ndarray:
    """The clip's first audio track as mono floats at FS; empty if it has none."""
    kind = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                           "stream=codec_type", "-of", "csv=p=0", path],
                          check=True, capture_output=True).stdout
    if not kind.strip():
        return np.zeros(0)
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1",
                          "-ar", str(FS), "-f", "s16le", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, "<i2").astype(float) / 32768


def _db(x):
    return 10 * np.log10(x + 1e-9)


def _bursts(x: np.ndarray) -> list[tuple[float, float, float, float]]:
    """Sounds that stand out from the few seconds around them: (start, length, rise, level)."""
    n = (len(x) - FRAME) // HOP
    if n < 1:
        return []
    frames = np.lib.stride_tricks.sliding_window_view(x, FRAME)[::HOP][:n]
    freq = np.fft.rfftfreq(FRAME, 1 / FS)
    band = (freq >= 300) & (freq < 3500)
    win = np.hanning(FRAME)
    level = np.concatenate([_db((np.abs(np.fft.rfft(frames[i:i + 4096] * win, axis=1)) ** 2)[:, band].sum(1))
                            for i in range(0, n, 4096)])
    around = np.repeat([np.median(level[max(0, i - 200):i + 200]) for i in range(0, n, 20)], 20)[:n]
    loud = level - around > ONSET_DB
    out, i = [], 0
    while i < n:
        if not loud[i]:
            i += 1
            continue
        j = i
        while j < n and loud[max(j - 3, 0):j + 4].any():
            j += 1
        k = i + int(np.argmax(level[i:j]))
        out.append((i * HOP / FS, (j - i) * HOP / FS, level[k] - around[k], level[k]))
        i = j + 1
    return out


def _tone(s: np.ndarray) -> tuple[float, float, float]:
    """Pitch in Hz, and the energy under 200 Hz and over 1500 Hz as dB of the total."""
    size = 1024
    total, pitch, energy = 0.0, [], []
    win = np.hanning(size)
    for i in range(0, max(1, len(s) - size + 1), HOP):
        q = s[i:i + size]
        q = np.pad(q, (0, size - len(q)))
        q = q - q.mean()
        spec = np.abs(np.fft.rfft(q * win, 2 * size)) ** 2
        total = total + spec
        auto = np.fft.irfft(np.abs(np.fft.rfft(q, 4 * size)) ** 2)[16:100]  # lags for 160-1000 Hz
        pitch.append(FS / (16 + int(np.argmax(auto))))
        energy.append(spec.sum())
    energy = np.array(energy)
    freq = np.fft.rfftfreq(2 * size, 1 / FS)
    whole = total.sum() + 1e-12
    return (float(np.median(np.array(pitch)[energy >= energy.max() * .1])),
            float(_db(total[freq < 200].sum() / whole)), float(_db(total[freq >= 1500].sum() / whole)))


def _peaks(s: np.ndarray) -> list[float]:
    """Times of the separate barks in a burst: loudness peaks with a dip of DIP_DB between."""
    freq = np.fft.rfftfreq(FRAME, 1 / FS)
    band = (freq >= 300) & (freq < 1500)
    win = np.hanning(FRAME)
    v = np.array([_db((np.abs(np.fft.rfft(s[i:i + FRAME] * win)) ** 2)[band].sum())
                  for i in range(0, len(s) - FRAME + 1, HOP)])
    if not len(v):
        return []
    v = np.convolve(np.pad(v, 2, mode="edge"), np.ones(5) / 5, "valid")
    found, rising, top, low = [], True, 0, 0
    for i in range(len(v)):
        if rising:
            if v[i] > v[top]:
                top = i
            if v[i] < v[top] - DIP_DB:
                found.append(top)
                rising, low = False, i
        else:
            if v[i] < v[low]:
                low = i
            if v[i] > v[low] + DIP_DB:
                rising, top = True, i
    if rising:
        found.append(top)
    kept: list[int] = []
    for i in found:
        if v[i] < v.max() - QUIETER_DB:
            continue
        if kept and (i - kept[-1]) * HOP / FS < MIN_GAP:
            if v[i] > v[kept[-1]]:
                kept[-1] = i
        else:
            kept.append(i)
    return [i * HOP / FS for i in kept]


def find_barks(x: np.ndarray) -> list[dict]:
    """One event per bark. He often barks in strings, which reach us as one long burst:
    the whole burst has to sound like him, and then each peak in it is a bark."""
    out: list[dict] = []
    for start, length, rise, level in _bursts(x):
        if not (LENGTH[0] <= length <= LENGTH[1] and rise >= MIN_RISE_DB and level >= MIN_LEVEL):
            continue
        s = x[int(start * FS):int((start + length) * FS)]
        pitch, low, top = _tone(s)
        if not (PITCH[0] <= pitch <= PITCH[1] and low <= MAX_LOW_DB and top <= MAX_TOP_DB):
            continue
        each = [(t, *_tone(s[int(max(0, t - .05) * FS):int((t + .1) * FS)])) for t in _peaks(s)]
        # drop clicks and thumps that landed in the middle of a string
        each = [(t, hz) for t, hz, lo, hi in each if lo <= MAX_LOW_DB + 2 and hi <= MAX_TOP_DB + 4]
        # a single peak's pitch is often read an octave low, so ask only that most are right;
        # people talking are lower most of the time
        if not each or sum(PITCH[0] - 50 <= hz <= PITCH[1] + 100 for _, hz in each) * 2 <= len(each):
            continue
        for k, (t, _) in enumerate(each):
            a = start if k == 0 else start + max(t - .08, (t + each[k - 1][0]) / 2)
            b = start + length if k == len(each) - 1 else start + min(t + .2, (t + each[k + 1][0]) / 2)
            out.append({"kind": "bark", "start": round(a, 2), "end": round(b, 2), "pitch": round(pitch)})
    return out
