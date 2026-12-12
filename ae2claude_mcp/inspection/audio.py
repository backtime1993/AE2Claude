"""Local, non-destructive beat and phrase cues from AE's rendered composition mix."""

from __future__ import annotations

import math
from typing import Annotated

import numpy as np
from pydantic import Field, model_validator

from .host import Target, native, state, verify
from .pixels import unpack

BANDS = [(30, 180), (180, 2500), (2500, 10500)]


class Audio(Target):
    start: Annotated[float, Field(ge=0, le=86400)] = 0
    duration: Annotated[float, Field(ge=0.1, le=120)]
    min_bpm: Annotated[int, Field(ge=40, le=180)] = 65
    max_bpm: Annotated[int, Field(ge=60, le=260)] = 190
    band_window_ms: Annotated[int, Field(ge=50, le=2000)] = 250

    @model_validator(mode="after")
    def bounds(self):
        if self.max_bpm <= self.min_bpm:
            raise ValueError("max_bpm must be greater than min_bpm")
        return self


def _tempo(env, attacks, rate, lo, hi):
    """Estimate a single dominant pulse. Do not invent a beat grid for silence or a lone onset."""
    from scipy.signal import correlate

    if len(attacks) < 3 or not np.any(env):
        return None, 0.0, []
    x = env - np.mean(env)
    ac = correlate(x, x, mode="full", method="fft")[len(x) - 1 :]
    if ac[0] <= 1e-10:
        return None, 0.0, []
    ac /= ac[0]
    lag_min = math.ceil(60 * rate / hi)
    lag_max = min(math.floor(60 * rate / lo), len(x) // 2)
    if lag_max < lag_min:
        return None, 0.0, []
    best = lag_min + int(np.argmax(ac[lag_min : lag_max + 1]))
    strength = float(ac[best])
    if strength < 0.12:
        return None, max(strength, 0.0), []
    # Refine the lag with actual peak spacing to avoid cumulative drift on long cues.
    diffs = np.diff(attacks)
    intervals = diffs / np.maximum(1, np.rint(diffs / best))
    close = intervals[abs(intervals - best) < 0.06 * best]
    lag = float(close.mean()) if len(close) >= 2 else float(best)
    lag = np.clip(lag, 60 * rate / hi, 60 * rate / lo)
    order = np.argsort(env[attacks])[::-1][:32]

    def score(pos):
        residual = np.abs((attacks - pos + lag / 2) % lag - lag / 2)
        return np.sum(env[attacks] * (residual < 0.09 * lag))

    anchor = max(attacks[order], key=score)
    beats = []
    for t in np.arange(anchor % lag, len(env), lag):
        nearest = min(attacks, key=lambda f: abs(t - f))
        observed = abs(t - nearest) < 0.09 * lag
        beats.append((int(nearest) if observed else int(round(t)), bool(observed)))
    return round(float(60 * rate / lag), 3), round(strength, 4), beats


def analyze_pcm(pcm, sample_rate, q, step):
    from scipy.ndimage import gaussian_filter1d, median_filter
    from scipy.signal import find_peaks

    if sample_rate != 22050 or pcm.ndim != 1 or len(pcm) > 2650000 or not np.isfinite(pcm).all():
        raise ValueError("invalid PCM layout or values")
    if not len(pcm):
        return {"hasAudio": False, "bpm": None, "beats": [], "onsets": [], "bands": [], "phrases": []}
    hop, nfft = 220, 1024
    rate = sample_rate / hop
    window = np.hanning(nfft).astype(np.float32)
    padded = np.pad(pcm, (nfft // 2, nfft // 2))
    slices = np.lib.stride_tricks.sliding_window_view(padded, nfft)[: len(pcm) : hop]
    frequencies = np.fft.rfftfreq(nfft, d=1 / sample_rate)
    bands = [(frequencies >= a) & (frequencies < b) for a, b in BANDS]
    env = np.zeros(len(slices), dtype=np.float64)
    powers = np.zeros((len(slices), 3), dtype=np.float64)
    last = np.zeros(nfft // 2 + 1, np.float32)
    for i in range(0, len(slices), 256):
        spec = np.abs(np.fft.rfft(slices[i : i + 256] * window, axis=1)) / (nfft / 2)
        for k, mask in enumerate(bands):
            powers[i : i + len(spec), k] = np.sum(spec[:, mask] ** 2, axis=1)
        spec = np.log1p(80.0 * spec)
        delta = np.diff(spec, axis=0, prepend=last[None, :])
        env[i : i + len(spec)] = np.maximum(0.0, delta[:, 1:]).sum(axis=1)
        last = spec[-1]
    env = np.maximum(0.0, env - median_filter(env, size=17))
    envelope = gaussian_filter1d(env, 0.75)
    norm = max(float(np.max(envelope)), 1e-7)
    envelope /= norm
    attack, _ = find_peaks(
        np.r_[0.0, envelope, 0.0],
        distance=round(0.085 * rate),
        height=max(0.04, float(np.mean(envelope)) * 0.9),
        prominence=0.035,
    )
    attack -= 1
    if np.max(np.abs(pcm)) < 1e-5:
        attack = np.array([], dtype=int)
    tempo, strength, beats = _tempo(envelope, attack, rate, q.min_bpm, q.max_bpm)

    def marker(idx):
        t = float(q.start + max(0, idx) / rate)
        return {"time": round(t, 6), "frame": int(math.floor(t / step + 0.5))}

    hits = []
    for i in attack:
        energy = powers[i : min(i + 6, len(powers))].sum(axis=0)
        k = int(np.argmax(energy))
        hits.append(
            {
                **marker(i),
                "strength": round(float(envelope[i]), 4),
                "dominantBand": ["low", "mid", "high"][k],
                "percussionCandidate": ["kick", "snare", "hat"][k],
            }
        )
    n = max(1, round(q.band_window_ms / 1000 * rate))
    track = []
    for i in range(0, len(powers), n):
        db = 10 * np.log10(np.maximum(1e-12, powers[i : i + n].mean(axis=0)))
        track.append({**marker(i), "energyDb": np.round(db, 2).tolist()})
    # Detect sustained spectral changes across a local musical window and re-entries after silence.
    span = max(5, round(rate * min(2.0, 120 / (tempo or 120))))
    avg = np.vstack([np.zeros(3), np.cumsum(powers, axis=0)])
    evidence = np.zeros(len(powers))
    if len(powers) > 2 * span:
        diff = (avg[span:] - avg[:-span]) / span
        db = 10 * np.log10(np.maximum(1e-8, diff))
        evidence[span : len(powers) - span] = np.linalg.norm(db[span:-1] - db[: -span - 1], axis=1)
    breaks, _ = find_peaks(evidence, distance=max(1, round(2 * rate)), prominence=7, height=9)
    candidates = []
    for i in breaks:
        idx = min(attack, key=lambda j: abs(i - j), default=i)
        if abs(i - idx) > 0.25 * rate:
            idx = i
        candidates.append({**marker(idx), "contrastDb": round(float(evidence[i]), 2)})
    return {
        "hasAudio": True,
        "peak": float(np.max(np.abs(pcm))),
        "bpm": tempo,
        "periodicity": strength,
        "beats": [
            {**marker(i), "onsetAligned": hit} for i, hit in beats if i / rate < len(pcm) / sample_rate
        ],
        "onsets": hits,
        "bands": track,
        "bandLimitsHz": BANDS,
        "phrases": candidates,
        "actualDuration": len(pcm) / sample_rate,
        "resolutionMs": 1000 / rate,
    }


def audio(ae, q: Audio):
    s = state(ae, q.comp_id)
    if q.start + q.duration > s["duration"] + 1e-6:
        raise ValueError("audio interval outside composition")
    data = native(ae, "audio_pcm", comp_id=q.comp_id, start=q.start, duration=q.duration)
    verify(ae, s)
    raw = unpack(data["pcmZlib"], data["samples"] * 4)
    result = analyze_pcm(np.frombuffer(raw, dtype="<f4"), data["sampleRate"], q, s["step"])
    return {
        "ok": True,
        "compId": q.comp_id,
        "start": q.start,
        "sampleRate": data["sampleRate"],
        "frameStep": s["step"],
        **result,
        "scope": "Mono mix. Times are composition seconds, frames are nearest grid cues. Tempo, "
        "percussion and phrase boundaries are estimates from spectral changes.",
    }
