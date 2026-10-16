"""Reviewed competition-sandbox SOP manifest loading and deterministic seeding."""

import hashlib
import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.agent.schemas import SOPPublish
from app.config import get_settings
from app.db import SOP, Document, User, now

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CompetitionSOP(Strict):
    id: str = Field(min_length=8, max_length=80)
    product: str
    title: str
    symptoms: list[str]
    source_ids: list[str]
    countries: list[str] = Field(default_factory=list)
    channels: list[str] = Field(default_factory=list)
    steps: list[dict]


class CompetitionSOPManifest(Strict):
    schema_version: str
    manifest_version: str
    scope: str
    provenance: str
    sops: list[CompetitionSOP] = Field(min_length=1)


def _manifest_path() -> Path:
    configured = Path(get_settings().competition_sop_manifest_path)
    return configured if configured.is_absolute() else BACKEND_ROOT / configured


def load_competition_sop_manifest() -> tuple[CompetitionSOPManifest, str]:
    raw = _manifest_path().read_bytes()
    payload = json.loads(raw)
    manifest = CompetitionSOPManifest.model_validate(payload)
    if manifest.schema_version != "competition-sops.v1":
        raise ValueError("Unsupported competition SOP manifest schema")
    if manifest.scope != "competition_sandbox_review_required":
        raise ValueError("Competition SOP manifest scope is not sandbox-only")
    ids = [item.id for item in manifest.sops]
    if len(ids) != len(set(ids)):
        raise ValueError("Competition SOP manifest contains duplicate IDs")
    for item in manifest.sops:
        SOPPublish.model_validate(
            {
                "product": item.product,
                "title": item.title,
                "symptoms": item.symptoms,
                "source_ids": item.source_ids,
                "countries": item.countries,
                "channels": item.channels,
                "steps": item.steps,
            }
        )
        if any(step["source_id"] not in item.source_ids for step in item.steps):
            raise ValueError(f"{item.id} contains an unbound step source")
    return manifest, hashlib.sha256(raw).hexdigest()


def seed_competition_sops(db, creator_id: str, reviewer_id: str) -> dict:
    if creator_id == reviewer_id:
        raise ValueError("Competition SOP creator and reviewer must be different")
    creator = db.get(User, creator_id)
    reviewer = db.get(User, reviewer_id)
    if not creator or creator.role != "seller" or not reviewer or reviewer.role != "seller":
        raise ValueError("Competition SOP creator and reviewer must both be staff users")
    manifest, manifest_sha256 = load_competition_sop_manifest()
    created = existing = 0
    for specification in manifest.sops:
        sources = [db.get(Document, source_id) for source_id in specification.source_ids]
        if any(
            not source
            or source.visibility != "public"
            or not source.sha256
            or specification.product not in source.product_numbers
            for source in sources
        ):
            raise ValueError(f"{specification.id} has unavailable or invalid source documents")
        expected = {
            "product": specification.product,
            "title": specification.title,
            "symptoms": specification.symptoms,
            "steps": specification.steps,
            "source_ids": specification.source_ids,
            "source_hashes": {
                source.id: source.sha256 for source in sources if source is not None
            },
            "countries": specification.countries,
            "channels": specification.channels,
        }
        current = db.scalar(select(SOP).where(SOP.id == specification.id))
        if current:
            actual = {key: getattr(current, key) for key in expected}
            if (
                actual != expected
                or current.state != "published"
                or current.published_by != creator_id
                or current.reviewed_by != reviewer_id
            ):
                raise ValueError(f"{specification.id} already exists with different content")
            existing += 1
            continue
        timestamp = now()
        db.add(
            SOP(
                id=specification.id,
                **expected,
                version=1,
                state="published",
                published_by=creator_id,
                reviewed_by=reviewer_id,
                published_at=timestamp,
                effective_from=timestamp,
            )
        )
        created += 1
    return {
        "manifest_version": manifest.manifest_version,
        "manifest_sha256": manifest_sha256,
        "scope": manifest.scope,
        "created": created,
        "existing": existing,
        "sops": len(manifest.sops),
    }
