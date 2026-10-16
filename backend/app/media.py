"""Bounded preparation of user-supplied images and short videos for vision models."""

from __future__ import annotations

import hashlib
import math
import re
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

from PIL import Image, ImageChops, ImageStat, UnidentifiedImageError

from app.config import get_settings

if TYPE_CHECKING:
    from app.db import Attachment

MAX_VIDEO_SECONDS = 60.0
MAX_VIDEO_FRAMES = 6
MAX_VISUAL_INPUTS = 8
VIDEO_TIMEOUT_SECONDS = 20.0
_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


class MediaPreparationError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class VisualInput:
    id: str
    source_attachment_id: str
    path: Path
    mime: str
    sha256: str
    frame_index: int | None = None
    timestamp_ms: int | None = None
    selection_reason: str | None = None


@dataclass(frozen=True)
class VideoTrack:
    source_attachment_id: str
    duration_ms: int
    selection_mode: str
    audio_path: Path | None = None


@dataclass(frozen=True)
class MediaIssue:
    attachment_ref: str
    code: str


@dataclass(frozen=True)
class PreparedMedia:
    inputs: tuple[VisualInput, ...]
    issues: tuple[MediaIssue, ...]
    video_tracks: tuple[VideoTrack, ...] = ()


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            value.update(chunk)
    return value.hexdigest()


@lru_cache(maxsize=1)
def ffmpeg_executable() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, OSError) as exc:
        raise MediaPreparationError("VIDEO_BACKEND_UNAVAILABLE") from exc


def video_backend_available() -> bool:
    try:
        path = Path(ffmpeg_executable())
        return path.is_file()
    except MediaPreparationError:
        return False


def probe_video(path: Path) -> float:
    try:
        result = subprocess.run(
            [ffmpeg_executable(), "-hide_banner", "-nostdin", "-i", str(path)],
            capture_output=True,
            check=False,
            text=True,
            timeout=5,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaPreparationError("VIDEO_PROBE_TIMEOUT") from exc
    output = result.stderr[-20000:]
    match = _DURATION.search(output)
    if not match or "Video:" not in output:
        raise MediaPreparationError("VIDEO_INVALID")
    hours, minutes, seconds = match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if duration <= 0:
        raise MediaPreparationError("VIDEO_EMPTY")
    if duration > MAX_VIDEO_SECONDS:
        raise MediaPreparationError("VIDEO_TOO_LONG")
    return duration


def validate_video_bytes(data: bytes, suffix: str) -> float:
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix) as temporary:
            temporary.write(data)
            temporary.flush()
            return probe_video(Path(temporary.name))
    except OSError as exc:
        raise MediaPreparationError("VIDEO_IO_ERROR") from exc


def _validate_image(path: Path) -> None:
    try:
        with Image.open(path) as image:
            if image.width * image.height > 25_000_000:
                raise MediaPreparationError("IMAGE_TOO_LARGE")
            image.verify()
    except (OSError, SyntaxError, UnidentifiedImageError) as exc:
        raise MediaPreparationError("IMAGE_INVALID") from exc


def _uniform_timestamps(duration: float, frame_count: int) -> list[float]:
    return [
        min(duration - 0.05, max(0.0, (index + 0.5) * duration / frame_count))
        for index in range(frame_count)
    ]


def _adaptive_timestamps(
    path: Path,
    duration: float,
    frame_count: int,
    cache: Path,
    deadline: float,
) -> tuple[list[float], str]:
    uniform = _uniform_timestamps(duration, frame_count)
    if frame_count < 3:
        return uniform, "uniform_short_video"
    previews = cache / "scene-previews"
    previews.mkdir(parents=True, exist_ok=True, mode=0o700)
    pattern = previews / "%04d.jpg"
    if not any(previews.glob("*.jpg")):
        timeout = deadline - monotonic()
        if timeout <= 0:
            return uniform, "uniform_budget_fallback"
        try:
            result = subprocess.run(
                [
                    ffmpeg_executable(),
                    "-v",
                    "error",
                    "-nostdin",
                    "-i",
                    str(path),
                    "-vf",
                    "fps=2,scale=160:-2",
                    "-q:v",
                    "6",
                    "-y",
                    str(pattern),
                ],
                capture_output=True,
                check=False,
                timeout=max(0.5, timeout),
            )
        except subprocess.TimeoutExpired:
            return uniform, "uniform_budget_fallback"
        if result.returncode:
            return uniform, "uniform_decode_fallback"
    preview_paths = sorted(previews.glob("*.jpg"))
    if len(preview_paths) < 3:
        return uniform, "uniform_insufficient_previews"
    scored: list[tuple[float, float]] = []
    previous = None
    for index, preview_path in enumerate(preview_paths):
        try:
            with Image.open(preview_path) as source:
                current = source.convert("L").copy()
        except (OSError, UnidentifiedImageError):
            continue
        if previous is not None:
            score = ImageStat.Stat(ImageChops.difference(previous, current)).mean[0]
            timestamp = min(duration - 0.05, max(0.0, (index + 0.5) / 2))
            scored.append((score, timestamp))
        previous = current
    if not scored or max(score for score, _ in scored) < 4.0:
        return uniform, "uniform_no_scene_change"
    selected = [uniform[0], uniform[-1]]
    for _, timestamp in sorted(scored, reverse=True):
        if len(selected) >= frame_count:
            break
        if all(abs(timestamp - existing) >= 0.45 for existing in selected):
            selected.append(timestamp)
    for timestamp in uniform:
        if len(selected) >= frame_count:
            break
        if all(abs(timestamp - existing) >= 0.25 for existing in selected):
            selected.append(timestamp)
    return sorted(selected[:frame_count]), "adaptive_scene_change"


def _extract_audio(path: Path, cache: Path, deadline: float) -> Path | None:
    output = cache / "audio-16000-mono.wav"
    if output.is_file() and output.stat().st_size > 44:
        return output
    temporary = output.with_suffix(".tmp.wav")
    timeout = deadline - monotonic()
    if timeout <= 0:
        return None
    try:
        result = subprocess.run(
            [
                ffmpeg_executable(),
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                "-y",
                str(temporary),
            ],
            capture_output=True,
            check=False,
            timeout=max(0.5, timeout),
        )
    except subprocess.TimeoutExpired:
        temporary.unlink(missing_ok=True)
        return None
    if result.returncode or not temporary.is_file() or temporary.stat().st_size <= 44:
        temporary.unlink(missing_ok=True)
        return None
    temporary.chmod(0o600)
    temporary.replace(output)
    return output


def _extract_video(
    attachment: Attachment,
    path: Path,
    budget: int,
) -> tuple[list[VisualInput], VideoTrack]:
    duration = probe_video(path)
    frame_count = min(
        budget,
        MAX_VIDEO_FRAMES,
        max(1, math.ceil(duration / 2)),
    )
    cache = Path(get_settings().media_cache_dir) / f"{attachment.sha256}-frames-v2"
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    deadline = monotonic() + VIDEO_TIMEOUT_SECONDS
    timestamps, selection_mode = _adaptive_timestamps(
        path, duration, frame_count, cache, deadline
    )
    frames = []
    for index, timestamp in enumerate(timestamps):
        output = cache / f"{index:02d}-{round(timestamp * 1000):08d}.jpg"
        if not output.is_file():
            temporary = output.with_suffix(".tmp.jpg")
            timeout = deadline - monotonic()
            if timeout <= 0:
                raise MediaPreparationError("VIDEO_EXTRACT_TIMEOUT")
            try:
                result = subprocess.run(
                    [
                        ffmpeg_executable(),
                        "-v",
                        "error",
                        "-nostdin",
                        "-ss",
                        f"{timestamp:.3f}",
                        "-i",
                        str(path),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale='min(1600,iw)':-2",
                        "-q:v",
                        "3",
                        "-y",
                        str(temporary),
                    ],
                    capture_output=True,
                    check=False,
                    timeout=max(0.5, timeout),
                )
            except subprocess.TimeoutExpired as exc:
                temporary.unlink(missing_ok=True)
                raise MediaPreparationError("VIDEO_EXTRACT_TIMEOUT") from exc
            if result.returncode or not temporary.is_file():
                temporary.unlink(missing_ok=True)
                continue
            temporary.chmod(0o600)
            temporary.replace(output)
        _validate_image(output)
        timestamp_ms = round(timestamp * 1000)
        frames.append(
            VisualInput(
                id=f"{attachment.id}:frame:{index}",
                source_attachment_id=attachment.id,
                path=output,
                mime="image/jpeg",
                sha256=_digest(output),
                frame_index=index,
                timestamp_ms=timestamp_ms,
                selection_reason=selection_mode,
            )
        )
    if not frames:
        raise MediaPreparationError("VIDEO_NO_DECODABLE_FRAMES")
    return frames, VideoTrack(
        source_attachment_id=attachment.id,
        duration_ms=round(duration * 1000),
        selection_mode=selection_mode,
        audio_path=_extract_audio(path, cache, deadline),
    )


def prepare_visual_inputs(attachments: list[Attachment]) -> PreparedMedia:
    inputs: list[VisualInput] = []
    issues: list[MediaIssue] = []
    video_tracks: list[VideoTrack] = []
    upload_dir = Path(get_settings().upload_dir)
    for attachment in attachments:
        if len(inputs) >= MAX_VISUAL_INPUTS:
            break
        path = upload_dir / attachment.id
        try:
            if not path.is_file():
                raise MediaPreparationError("MEDIA_FILE_MISSING")
            if attachment.mime.startswith("image/"):
                _validate_image(path)
                inputs.append(
                    VisualInput(
                        id=attachment.id,
                        source_attachment_id=attachment.id,
                        path=path,
                        mime=attachment.mime,
                        sha256=attachment.sha256,
                    )
                )
            elif attachment.mime.startswith("video/"):
                frames, track = _extract_video(
                    attachment,
                    path,
                    MAX_VISUAL_INPUTS - len(inputs),
                )
                inputs.extend(frames)
                video_tracks.append(track)
        except (MediaPreparationError, OSError) as exc:
            code = exc.code if isinstance(exc, MediaPreparationError) else "MEDIA_IO_ERROR"
            issues.append(MediaIssue(attachment_ref=attachment.id, code=code))
    return PreparedMedia(
        inputs=tuple(inputs[:MAX_VISUAL_INPUTS]),
        issues=tuple(issues),
        video_tracks=tuple(video_tracks),
    )
