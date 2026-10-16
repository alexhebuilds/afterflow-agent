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

from PIL import Image, UnidentifiedImageError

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


@dataclass(frozen=True)
class MediaIssue:
    attachment_ref: str
    code: str


@dataclass(frozen=True)
class PreparedMedia:
    inputs: tuple[VisualInput, ...]
    issues: tuple[MediaIssue, ...]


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


def _extract_video(attachment: Attachment, path: Path, budget: int) -> list[VisualInput]:
    duration = probe_video(path)
    frame_count = min(
        budget,
        MAX_VIDEO_FRAMES,
        max(1, math.ceil(duration / 2)),
    )
    timestamps = [
        min(duration - 0.05, max(0.0, (index + 0.5) * duration / frame_count))
        for index in range(frame_count)
    ]
    cache = (
        Path(get_settings().media_cache_dir)
        / f"{attachment.sha256}-frames-v1"
    )
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    deadline = monotonic() + VIDEO_TIMEOUT_SECONDS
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
            )
        )
    if not frames:
        raise MediaPreparationError("VIDEO_NO_DECODABLE_FRAMES")
    return frames


def prepare_visual_inputs(attachments: list[Attachment]) -> PreparedMedia:
    inputs: list[VisualInput] = []
    issues: list[MediaIssue] = []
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
                inputs.extend(
                    _extract_video(
                        attachment,
                        path,
                        MAX_VISUAL_INPUTS - len(inputs),
                    )
                )
        except (MediaPreparationError, OSError) as exc:
            code = exc.code if isinstance(exc, MediaPreparationError) else "MEDIA_IO_ERROR"
            issues.append(MediaIssue(attachment_ref=attachment.id, code=code))
    return PreparedMedia(inputs=tuple(inputs[:MAX_VISUAL_INPUTS]), issues=tuple(issues))
