"""Best-effort acoustic measurements; never a standalone business decision."""

from __future__ import annotations

import math
import statistics
import subprocess
import sys
from array import array

import imageio_ffmpeg

SAMPLE_RATE = 16_000
MAX_DECODED_SECONDS = 120


def _decode_pcm(audio_bytes: bytes) -> array:
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-t",
        str(MAX_DECODED_SECONDS),
        "-f",
        "s16le",
        "pipe:1",
    ]
    completed = subprocess.run(
        command,
        input=audio_bytes,
        capture_output=True,
        check=False,
        timeout=12,
    )
    if completed.returncode or not completed.stdout:
        raise ValueError("audio decode failed")
    samples = array("h")
    samples.frombytes(completed.stdout)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def _frame_rms(frame: list[int]) -> float:
    return math.sqrt(sum(sample * sample for sample in frame) / max(1, len(frame))) / 32768


def _pitch_hz(frame: list[int]) -> float | None:
    mean = sum(frame) / len(frame)
    centered = [sample - mean for sample in frame]
    energy = sum(sample * sample for sample in centered)
    if energy <= 0:
        return None
    best_lag = 0
    best_score = 0.0
    for lag in range(SAMPLE_RATE // 400, SAMPLE_RATE // 70 + 1):
        left = centered[:-lag]
        right = centered[lag:]
        denominator = math.sqrt(
            sum(sample * sample for sample in left)
            * sum(sample * sample for sample in right)
        )
        if not denominator:
            continue
        score = sum(a * b for a, b in zip(left, right, strict=True)) / denominator
        if score > best_score:
            best_lag = lag
            best_score = score
    return SAMPLE_RATE / best_lag if best_lag and best_score >= 0.35 else None


def analyze_acoustics(audio_bytes: bytes, text: str) -> dict:
    """Return privacy-bounded aggregate features; raw audio is not retained."""
    try:
        samples = _decode_pcm(audio_bytes)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {
            "schema_version": "voice-acoustic.v1",
            "quality": "unavailable",
            "source": "server_audio_aggregate",
            "decision_eligible": False,
        }
    duration_seconds = len(samples) / SAMPLE_RATE
    if duration_seconds < 0.15:
        return {
            "schema_version": "voice-acoustic.v1",
            "quality": "limited",
            "source": "server_audio_aggregate",
            "duration_ms": round(duration_seconds * 1000),
            "decision_eligible": False,
        }
    frame_size = SAMPLE_RATE // 50
    frames = [
        list(samples[index : index + frame_size])
        for index in range(0, len(samples), frame_size)
    ]
    rms_values = [_frame_rms(frame) for frame in frames if frame]
    voiced = [value for value in rms_values if value >= 0.015]
    peak = max(abs(sample) for sample in samples) / 32768
    pitch_values = []
    pitch_frame = SAMPLE_RATE // 25
    for index in range(0, len(samples) - pitch_frame, pitch_frame * 4):
        frame = list(samples[index : index + pitch_frame])
        if _frame_rms(frame) < 0.02:
            continue
        if pitch := _pitch_hz(frame):
            pitch_values.append(pitch)
        if len(pitch_values) >= 24:
            break
    pitch_median = statistics.median(pitch_values) if pitch_values else None
    pitch_variation = (
        statistics.pstdev(pitch_values) / pitch_median
        if len(pitch_values) > 1 and pitch_median
        else 0
    )
    spoken_characters = sum(character.isalnum() for character in text)
    speech_rate = spoken_characters / max(duration_seconds, 0.1)
    mean_voiced_rms = statistics.fmean(voiced) if voiced else 0
    arousal = min(
        1.0,
        0.45 * min(1.0, mean_voiced_rms / 0.12)
        + 0.30 * min(1.0, speech_rate / 8.0)
        + 0.25 * min(1.0, pitch_variation / 0.35),
    )
    return {
        "schema_version": "voice-acoustic.v1",
        "quality": "good" if voiced and duration_seconds >= 0.5 else "limited",
        "source": "server_audio_aggregate",
        "duration_ms": round(duration_seconds * 1000),
        "mean_rms_bps": round(mean_voiced_rms * 10000),
        "peak_bps": round(peak * 10000),
        "silence_ratio_bps": round((1 - len(voiced) / max(1, len(rms_values))) * 10000),
        "speech_rate_cps_bps": round(speech_rate * 1000),
        "pitch_median_hz": round(pitch_median, 1) if pitch_median else None,
        "pitch_variation_bps": round(pitch_variation * 10000),
        "arousal_bps": round(arousal * 10000),
        "decision_eligible": False,
    }
