"""Short-lived, owner-bound uploads reused by product identification and services."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings

STAGED_UPLOAD_TTL_SECONDS = 30 * 60
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{40,64}$")


class StagedUploadUnavailable(Exception):
    """The staged upload is missing, expired, or does not belong to this owner."""


@dataclass(frozen=True)
class StagedUpload:
    token: str
    owner: str
    name: str
    mime: str
    size: int
    sha256: str
    path: Path
    metadata_path: Path

    def public_view(self) -> dict[str, str | int]:
        return {
            "token": self.token,
            "name": self.name,
            "mime": self.mime,
            "size": self.size,
        }


def _root() -> Path:
    root = Path(get_settings().upload_dir) / ".staged"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def _paths(token: str) -> tuple[Path, Path]:
    root = _root()
    return root / f"{token}.blob", root / f"{token}.json"


def cleanup_staged_uploads() -> None:
    cutoff = time.time() - STAGED_UPLOAD_TTL_SECONDS
    for path in _root().iterdir():
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            continue


def stage_upload(owner: str, name: str, mime: str, data: bytes) -> StagedUpload:
    cleanup_staged_uploads()
    token = secrets.token_urlsafe(32)
    path, metadata_path = _paths(token)
    safe_name = Path(name or "图片").name[:180]
    sha256 = hashlib.sha256(data).hexdigest()
    metadata = {
        "owner": owner,
        "name": safe_name,
        "mime": mime,
        "size": len(data),
        "sha256": sha256,
        "created_at": time.time(),
    }
    try:
        path.write_bytes(data)
        path.chmod(0o600)
        metadata_path.write_text(
            json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        metadata_path.chmod(0o600)
    except Exception:
        path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        raise
    return StagedUpload(token, owner, safe_name, mime, len(data), sha256, path, metadata_path)


def resolve_staged_upload(token: str, owner: str) -> StagedUpload:
    cleanup_staged_uploads()
    if not _TOKEN.fullmatch(token):
        raise StagedUploadUnavailable()
    path, metadata_path = _paths(token)
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        created_at = float(metadata["created_at"])
        size = int(metadata["size"])
        if (
            metadata["owner"] != owner
            or time.time() - created_at > STAGED_UPLOAD_TTL_SECONDS
            or not path.is_file()
            or path.stat().st_size != size
        ):
            raise StagedUploadUnavailable()
        return StagedUpload(
            token=token,
            owner=owner,
            name=str(metadata["name"]),
            mime=str(metadata["mime"]),
            size=size,
            sha256=str(metadata["sha256"]),
            path=path,
            metadata_path=metadata_path,
        )
    except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError) as exc:
        raise StagedUploadUnavailable() from exc


def discard_staged_upload(upload: StagedUpload, *, include_data: bool = True) -> None:
    if include_data:
        upload.path.unlink(missing_ok=True)
    upload.metadata_path.unlink(missing_ok=True)
