"""Part damage and absence assessment with fail-closed BOM rules."""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from app.agent.schemas import Strict, VisualEvidence
from app.config import get_settings

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class PartManifestUnavailable(RuntimeError):
    pass


class PartDefinition(Strict):
    part_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=160)
    aliases: list[str] = Field(default_factory=list, max_length=30)
    expected: bool = False
    required_views: list[str] = Field(default_factory=list, max_length=12)


class ProductPartManifest(Strict):
    product_number: str = Field(min_length=2, max_length=80)
    trust: Literal["identification_only", "official_bom"]
    parts: list[PartDefinition] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def unique_parts(self):
        ids = [part.part_id for part in self.parts]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate part_id")
        return self


class PartManifestSet(Strict):
    schema_version: Literal["part-manifest.v1"]
    manifest_version: str = Field(min_length=3, max_length=80)
    provenance: str = Field(min_length=3, max_length=500)
    products: list[ProductPartManifest] = Field(default_factory=list, max_length=200)


def _resolved(path_value: str) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else BACKEND_ROOT / path


@lru_cache(maxsize=8)
def _load(path_value: str, modified_ns: int) -> PartManifestSet:
    del modified_ns
    try:
        payload = json.loads(Path(path_value).read_text(encoding="utf-8"))
        return PartManifestSet.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValidationError, ValueError) as exc:
        raise PartManifestUnavailable("部件清单不可用") from exc


def get_part_manifests() -> PartManifestSet:
    path = _resolved(get_settings().part_manifest_path)
    try:
        return _load(str(path), path.stat().st_mtime_ns)
    except OSError as exc:
        raise PartManifestUnavailable("部件清单不存在") from exc


def _normalized(value: str) -> str:
    return re.sub(
        r"[\W_]+",
        "",
        unicodedata.normalize("NFKC", value).casefold(),
        flags=re.UNICODE,
    )


def _product_manifest(
    product_number: str | None,
) -> tuple[PartManifestSet, ProductPartManifest | None]:
    manifests = get_part_manifests()
    product = (product_number or "").strip().upper()
    return manifests, next(
        (item for item in manifests.products if item.product_number.upper() == product),
        None,
    )


def _part_lookup(manifest: ProductPartManifest) -> dict[str, PartDefinition]:
    lookup = {}
    for part in manifest.parts:
        for value in (part.part_id, part.name, *part.aliases):
            key = _normalized(value)
            if key:
                lookup[key] = part
    return lookup


def assess_part_evidence(
    product_number: str | None,
    observations: list[VisualEvidence],
    *,
    missing_claimed: bool = False,
) -> dict:
    safety_hazard = any(
        observation.observation_type == "safety_hazard"
        or observation.severity == "safety"
        or observation.damage_type in {"burn", "leak"}
        for observation in observations
    )
    try:
        manifests, manifest = _product_manifest(product_number)
    except PartManifestUnavailable:
        return {
            "schema_version": "part-assessment.v1",
            "manifest_version": None,
            "product_number": product_number,
            "trust": "unavailable",
            "items": [],
            "missing_confirmed": False,
            "safety_hazard": safety_hazard,
            "requires_clarification": missing_claimed,
            "reason_codes": ["PART_MANIFEST_UNAVAILABLE"],
        }
    if not manifest:
        return {
            "schema_version": "part-assessment.v1",
            "manifest_version": manifests.manifest_version,
            "product_number": product_number,
            "trust": "unavailable",
            "items": [],
            "missing_confirmed": False,
            "safety_hazard": safety_hazard,
            "requires_clarification": missing_claimed,
            "reason_codes": ["PRODUCT_PART_MANIFEST_NOT_FOUND"],
        }

    lookup = _part_lookup(manifest)
    grouped: dict[str, list[VisualEvidence]] = {}
    unknown_parts = False
    for observation in observations:
        raw_part = observation.part_id or observation.part_name or ""
        part = lookup.get(_normalized(raw_part))
        if not part:
            unknown_parts = unknown_parts or bool(raw_part)
            continue
        grouped.setdefault(part.part_id, []).append(observation)

    items = []
    reason_codes = []
    missing_confirmed = False
    unresolved_absence = False
    severity_order = {"none": 0, "unknown": 1, "cosmetic": 2, "functional": 3, "safety": 4}
    by_id = {part.part_id: part for part in manifest.parts}
    for part_id, evidence in grouped.items():
        part = by_id[part_id]
        clear = [item for item in evidence if item.quality == "clear"]
        present = any(item.presence == "present" for item in clear)
        absent_views = {
            item.view_label
            for item in clear
            if item.presence == "absent"
            and item.coverage == "full"
            and item.view_label
        }
        absence_allowed = (
            manifest.trust == "official_bom"
            and part.expected
            and bool(part.required_views)
            and set(part.required_views).issubset(absent_views)
        )
        damage = max(
            evidence,
            key=lambda item: severity_order[item.severity],
        )
        damage_visible = damage.damage_type not in {"none", "unknown", "missing"}
        if damage.severity == "safety" or damage.damage_type in {"burn", "leak"}:
            safety_hazard = True
        if present and damage_visible:
            status = "damaged"
        elif present:
            status = "present"
        elif absence_allowed:
            status = "missing_confirmed"
            missing_confirmed = True
        else:
            status = "uncertain"
            unresolved_absence = unresolved_absence or any(
                item.presence == "absent" or item.damage_type == "missing"
                for item in evidence
            )
        items.append(
            {
                "part_id": part.part_id,
                "part_name": part.name,
                "status": status,
                "damage_type": damage.damage_type if damage_visible else "none",
                "severity": damage.severity if damage_visible else "none",
                "required_views": part.required_views,
                "covered_views": sorted(absent_views),
                "evidence_refs": list(
                    dict.fromkeys(item.attachment_ref for item in evidence)
                ),
                "timestamps_ms": sorted(
                    {
                        item.media_timestamp_ms
                        for item in evidence
                        if item.media_timestamp_ms is not None
                    }
                ),
            }
        )

    if manifest.trust != "official_bom" and (missing_claimed or unresolved_absence):
        reason_codes.append("MANIFEST_IDENTIFICATION_ONLY")
    if unresolved_absence:
        reason_codes.append("REQUIRED_VIEWS_OR_COVERAGE_INCOMPLETE")
    if unknown_parts:
        reason_codes.append("PART_NOT_IN_MANIFEST")
    requires_clarification = bool(
        (missing_claimed and not missing_confirmed)
        or unresolved_absence
        or unknown_parts
    )
    return {
        "schema_version": "part-assessment.v1",
        "manifest_version": manifests.manifest_version,
        "product_number": manifest.product_number,
        "trust": manifest.trust,
        "items": items,
        "missing_confirmed": missing_confirmed,
        "safety_hazard": safety_hazard,
        "requires_clarification": requires_clarification,
        "reason_codes": list(dict.fromkeys(reason_codes)),
    }
