"""Immutable published-knowledge projections and atomic release pointers."""

import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import select

from app.config import get_settings
from app.db import (
    SOP,
    Document,
    Knowledge,
    KnowledgeIndexManifest,
    KnowledgeIndexPointer,
    now,
    uid,
)

POINTER_KEY = "answer_generation"
MANIFEST_SCHEMA_VERSION = "knowledge-index-manifest.v1"


def _sha(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def document_hash(item: Document) -> str:
    return item.content_sha256 or item.sha256 or ""


def knowledge_hash(item: Knowledge) -> str:
    return _sha(
        {
            "title": item.title,
            "answer": item.answer,
            "conditions": item.conditions,
            "source_ids": item.source_ids,
            "version": item.version,
        }
    )


def sop_hash(item: SOP) -> str:
    return _sha(
        {
            "product": item.product,
            "title": item.title,
            "steps": item.steps,
            "source_hashes": item.source_hashes,
            "version": item.version,
        }
    )


@dataclass(frozen=True)
class PublishedProjection:
    manifest_id: str | None
    index_version: str
    manifest_sha256: str
    document_ids: frozenset[str]
    knowledge_ids: frozenset[str]
    sop_ids: frozenset[str]
    source_hashes: dict[str, str]
    build_config: dict
    released: bool

    def allows(self, source_type: str, source_id: str, source_hash: str) -> bool:
        ids = {
            "document": self.document_ids,
            "knowledge": self.knowledge_ids,
            "sop": self.sop_ids,
        }[source_type]
        return (
            source_id in ids and self.source_hashes.get(f"{source_type}:{source_id}") == source_hash
        )


def _snapshot(db) -> dict:
    documents = list(
        db.scalars(select(Document).where(Document.visibility == "public").order_by(Document.id))
    )
    knowledge = list(
        db.scalars(select(Knowledge).where(Knowledge.state == "published").order_by(Knowledge.id))
    )
    sops = list(db.scalars(select(SOP).where(SOP.state == "published").order_by(SOP.id)))
    source_hashes = {
        **{f"document:{item.id}": document_hash(item) for item in documents},
        **{f"knowledge:{item.id}": knowledge_hash(item) for item in knowledge},
        **{f"sop:{item.id}": sop_hash(item) for item in sops},
    }
    return {
        "document_ids": [item.id for item in documents],
        "knowledge_ids": [item.id for item in knowledge],
        "sop_ids": [item.id for item in sops],
        "source_hashes": source_hashes,
    }


def active_projection(db) -> PublishedProjection:
    pointer = db.get(KnowledgeIndexPointer, POINTER_KEY)
    manifest = db.get(KnowledgeIndexManifest, pointer.manifest_id) if pointer else None
    if manifest:
        return PublishedProjection(
            manifest_id=manifest.id,
            index_version=manifest.index_version,
            manifest_sha256=manifest.manifest_sha256,
            document_ids=frozenset(manifest.document_ids),
            knowledge_ids=frozenset(manifest.knowledge_ids),
            sop_ids=frozenset(manifest.sop_ids),
            source_hashes=dict(manifest.source_hashes),
            build_config=dict(manifest.build_config),
            released=True,
        )
    if get_settings().app_env != "test":
        return PublishedProjection(
            manifest_id=None,
            index_version="unreleased",
            manifest_sha256="",
            document_ids=frozenset(),
            knowledge_ids=frozenset(),
            sop_ids=frozenset(),
            source_hashes={},
            build_config={"schema_version": MANIFEST_SCHEMA_VERSION},
            released=False,
        )
    snapshot = _snapshot(db)
    payload = {
        **snapshot,
        "build_config": {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "compatibility_test_projection": True,
        },
        "evaluation_report_id": None,
    }
    digest = _sha(payload)
    return PublishedProjection(
        manifest_id=None,
        index_version=f"test-projection.{digest[:16]}",
        manifest_sha256=digest,
        document_ids=frozenset(snapshot["document_ids"]),
        knowledge_ids=frozenset(snapshot["knowledge_ids"]),
        sop_ids=frozenset(snapshot["sop_ids"]),
        source_hashes=dict(snapshot["source_hashes"]),
        build_config=dict(payload["build_config"]),
        released=False,
    )


def build_and_activate_manifest(
    db,
    *,
    actor: str,
    reason: str,
    evaluation_report_id: str | None = None,
    build_config: dict | None = None,
) -> KnowledgeIndexManifest:
    snapshot = _snapshot(db)
    config = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "retrieval_mode": "bm25+bge-m3+rrf",
        "embedding_version": "bge-m3-local",
        "reranker_version": "deterministic-rrf.v1",
        "chunker_version": "published-chunks.v1",
        "config_version": "m2-release-gate.v1",
        "release_reason": reason,
        **(build_config or {}),
    }
    payload = {
        **snapshot,
        "build_config": config,
        "evaluation_report_id": evaluation_report_id,
    }
    digest = _sha(payload)
    manifest = db.scalar(
        select(KnowledgeIndexManifest).where(KnowledgeIndexManifest.manifest_sha256 == digest)
    )
    if not manifest:
        manifest = KnowledgeIndexManifest(
            id=uid(),
            index_version=f"published.{digest[:20]}",
            manifest_sha256=digest,
            created_by=actor,
            **payload,
        )
        db.add(manifest)
        db.flush()
    pointer = db.scalar(
        select(KnowledgeIndexPointer)
        .where(KnowledgeIndexPointer.key == POINTER_KEY)
        .with_for_update()
    )
    if not pointer:
        pointer = KnowledgeIndexPointer(
            key=POINTER_KEY,
            manifest_id=manifest.id,
            switched_by=actor,
        )
        db.add(pointer)
    elif pointer.manifest_id != manifest.id:
        pointer.previous_manifest_id = pointer.manifest_id
        pointer.manifest_id = manifest.id
        pointer.version += 1
        pointer.switched_by = actor
        pointer.switched_at = now()
    return manifest


def rollback_manifest(db, *, manifest_id: str, actor: str) -> KnowledgeIndexManifest:
    manifest = db.get(KnowledgeIndexManifest, manifest_id)
    if not manifest:
        raise ValueError("knowledge index manifest not found")
    pointer = db.scalar(
        select(KnowledgeIndexPointer)
        .where(KnowledgeIndexPointer.key == POINTER_KEY)
        .with_for_update()
    )
    if not pointer:
        raise ValueError("knowledge index pointer not initialized")
    if pointer.manifest_id != manifest.id:
        pointer.previous_manifest_id = pointer.manifest_id
        pointer.manifest_id = manifest.id
        pointer.version += 1
        pointer.switched_by = actor
        pointer.switched_at = now()
    return manifest
