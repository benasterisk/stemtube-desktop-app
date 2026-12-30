"""
Groove snap — align each madmom beat to the real drum hit.

For each beat, snap to the STRONGEST drum onset within an adaptive window, so we
lock to the actual groove without grabbing off-beats or ghost notes. Beats with
no clear onset keep their madmom position. The result stays strictly increasing.

A song without a drum kit goes through `follow` instead: same measure on the
accompaniment, but the grid moves as a whole (see its docstring).
"""
from __future__ import annotations
import numpy as np
import librosa

from .config import (SR, SNAP_WINDOW_SEC, SNAP_WINDOW_BEAT_FRAC, SNAP_ACCENT_THRESHOLD,
                     FOLLOW_WINDOW_SEC, FOLLOW_ACCENT_THRESHOLD, FOLLOW_SPAN_BEATS)


def _strictly_increasing(out: list[float], bt: list[float]) -> list[float]:
    """Keep the grid in order: a moved beat never crosses a neighbour."""
    eps = 1e-4
    n = len(bt)
    for i in range(n):
        lo_b = (out[i - 1] + eps) if i > 0 else -1e9
        hi_b = (bt[i + 1] - eps) if i < n - 1 else 1e9
        out[i] = min(max(out[i], lo_b), hi_b)
    return [max(0.0, round(x, 4)) for x in out]


def follow(beats: list[float], ref_wavs: list[str],
           window_sec: float = FOLLOW_WINDOW_SEC,
           window_beat_frac: float = SNAP_WINDOW_BEAT_FRAC,
           accent_threshold: float = FOLLOW_ACCENT_THRESHOLD,
           span: int = FOLLOW_SPAN_BEATS) -> tuple[list[float], dict]:
    """Beat grid of a song WITHOUT a drum kit: follow the accompaniment, not each note.

    A drum hit is a point in time. A strummed or picked chord is a spread of attacks, and
    the strongest one near a beat is as often the note before or after it: snapping every
    beat to it (`snap`) makes the click stumble (measured on a guitar-and-voice song: the
    beat-to-beat change of the interval goes from 30 ms to 50 ms). Here the shift of each
    beat to its nearest strong attack is measured the same way, then the shift CURVE is
    median filtered over `span` beats. What remains is where the player sits against the
    detected grid, a few milliseconds that drift slowly, and the grid keeps its regularity.

    `ref_wavs`: the stems of the accompaniment (every stem but the voices), summed.
    """
    bt = [float(x) for x in beats]
    n = len(bt)
    stats = {"snapped": 0, "total": n, "median_shift_ms": 0.0, "max_shift_ms": 0.0}
    if n < 2 or not ref_wavs:
        return bt, stats

    parts = [librosa.load(p, sr=SR, mono=True)[0] for p in ref_wavs]
    size = min(len(p) for p in parts)
    y = np.sum([p[:size] for p in parts], axis=0)
    oenv = librosa.onset.onset_strength(y=y, sr=SR, hop_length=128)
    otimes = librosa.times_like(oenv, sr=SR, hop_length=128)
    oenv = oenv / (float(oenv.max()) or 1.0)

    ibi = np.diff(bt)
    half_beat = np.append(ibi, ibi[-1]) / 2.0
    shift = np.full(n, np.nan)
    for i, g in enumerate(bt):
        win = min(window_sec, window_beat_frac * half_beat[i])
        lo = np.searchsorted(otimes, g - win)
        hi = np.searchsorted(otimes, g + win)
        if win <= 0 or hi <= lo:
            continue
        k = lo + int(np.argmax(oenv[lo:hi]))
        if oenv[k] >= accent_threshold:
            shift[i] = otimes[k] - g
    heard = ~np.isnan(shift)
    stats["snapped"] = int(heard.sum())
    # Too few attacks to tell where the player sits: the detected grid stands.
    if heard.sum() < max(8, n // 4):
        print(f"[FOLLOW] {stats['snapped']}/{n} beats have an attack nearby: grid kept as detected")
        return bt, stats

    curve = np.interp(np.arange(n), np.flatnonzero(heard), shift[heard])
    k = max(3, min(span, n if n % 2 else n - 1) | 1)
    pad = k // 2
    padded = np.pad(curve, pad, mode="edge")
    smooth = np.array([np.median(padded[i:i + k]) for i in range(n)])

    out = _strictly_increasing([g + s for g, s in zip(bt, smooth)], bt)
    stats["median_shift_ms"] = float(np.median(smooth) * 1000.0)
    stats["max_shift_ms"] = float(np.max(np.abs(smooth)) * 1000.0)
    print(f"[FOLLOW] {stats['snapped']}/{n} beats have an attack nearby, grid moved by "
          f"{stats['median_shift_ms']:+.1f}ms (at most {stats['max_shift_ms']:.1f}ms)")
    return out, stats


def snap(beats: list[float], drums_wav: str,
         window_sec: float = SNAP_WINDOW_SEC,
         window_beat_frac: float = SNAP_WINDOW_BEAT_FRAC,
         accent_threshold: float = SNAP_ACCENT_THRESHOLD) -> tuple[list[float], dict]:
    y, _ = librosa.load(drums_wav, sr=SR, mono=True)
    oenv = librosa.onset.onset_strength(y=y, sr=SR, hop_length=128)
    otimes = librosa.times_like(oenv, sr=SR, hop_length=128)
    peak = float(oenv.max()) or 1.0
    oenv = oenv / peak

    bt = [float(x) for x in beats]
    n = len(bt)
    if n >= 2:
        ibi = np.diff(bt)
        half_beat = np.empty(n)
        half_beat[:-1] = ibi / 2.0
        half_beat[-1] = ibi[-1] / 2.0 if len(ibi) else 0.25
    else:
        half_beat = np.array([0.25] * n)

    out = list(bt)
    shifts = []
    snapped = 0
    for i, g in enumerate(bt):
        win = min(window_sec, window_beat_frac * half_beat[i])
        if win <= 0:
            continue
        lo = np.searchsorted(otimes, g - win)
        hi = np.searchsorted(otimes, g + win)
        if hi <= lo:
            continue
        seg = oenv[lo:hi]
        k = int(np.argmax(seg))
        if seg[k] >= accent_threshold:
            out[i] = float(otimes[lo + k])
            shifts.append((out[i] - g) * 1000.0)
            snapped += 1

    # keep strictly increasing (never cross a neighbor)
    out = _strictly_increasing(out, bt)

    sh = np.array(shifts) if shifts else np.array([0.0])
    stats = {"snapped": snapped, "total": n,
             "median_shift_ms": float(np.median(sh)),
             "max_shift_ms": float(np.max(np.abs(sh)))}
    print(f"[SNAP] {snapped}/{n} beats snapped, median shift {stats['median_shift_ms']:+.1f}ms")
    return out, stats
