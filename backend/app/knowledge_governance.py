"""Governed knowledge suggestions, evaluation manifests and rollback."""

import hashlib
import json

from sqlalchemy import func, select, text

from app.agent.ticket_deposit import redact_text
from app.db import (
    Chunk,
    Document,
    Knowledge,
    KnowledgePublication,
    Service,
    StaffWorkItem,
    now,
)
from app.knowledge import checks


def suggest_from_resolution(
    db,
    service: Service,
    work_item: StaffWorkItem,
    actor: str,
) -> Knowledge:
    document_id = f"resolution-{work_item.id}"
    document = db.get(Document, document_id)
    answer, redaction = redact_text(work_item.resolution_summary)
    content = (
        f"产品：{service.product}\n办结代码：{work_item.resolution_code}\n人工处理结论：{answer}"
    )
    digest = hashlib.sha256(content.encode()).hexdigest()
    if not document:
        document = Document(
            id=document_id,
            title=f"人工办结建议 · {service.title}"[:160],
            url=f"/api/v1/services/{service.service_ref}",
            kind="human_resolution",
            source_layer="candidate",
            language="zh-CN",
            visibility="candidate",
        )
        db.add(document)
    document.sha256 = digest
    document.content_sha256 = digest
    document.product_numbers = [service.product] if service.product != "待识别产品" else []
    chunk = db.get(Chunk, f"{document_id}-1")
    if not chunk:
        db.add(Chunk(id=f"{document_id}-1", document_id=document_id, page=1, content=content))
    else:
        chunk.content = content
    item = Knowledge(
        title=document.title,
        answer=answer,
        source_ids=[document_id],
        conditions=f"产品：{service.product}；需复核原服务证据",
        state="draft",
        source_session_id=service.id,
        source_work_item_id=work_item.id,
        resolution_code=work_item.resolution_code,
        permission_class="internal_candidate",
        rights={"status": "pending", "basis": "human_resolution"},
        redaction={"method": "deterministic_pii.v1", "matches": redaction},
        created_by=actor,
        history=[{"action": "suggest", "actor": actor, "at": now().isoformat()}],
    )
    db.add(item)
    db.flush()
    document.source_record_id = item.id
    return item


def evaluate(item: Knowledge, db) -> dict:
    result = checks(db, item)
    peers = list(
        db.scalars(
            select(Knowledge).where(
                Knowledge.id != item.id,
                Knowledge.state == "published",
            )
        )
    )
    normalized_title = " ".join(item.title.casefold().split())
    normalized_content = " ".join(f"{item.conditions}\n{item.answer}".casefold().split())
    duplicate_ids = [
        peer.id
        for peer in peers
        if " ".join(f"{peer.conditions}\n{peer.answer}".casefold().split()) == normalized_content
    ]
    conflict_ids = [
        peer.id
        for peer in peers
        if " ".join(peer.title.casefold().split()) == normalized_title
        and " ".join(f"{peer.conditions}\n{peer.answer}".casefold().split()) != normalized_content
    ]
    result.update(
        {
            "evaluation_version": "knowledge-offline.v1",
            "rights_approved": item.rights.get("status") == "approved",
            "permission_publishable": item.permission_class == "publishable",
            "duplicate_status": "duplicate" if duplicate_ids else "clear",
            "duplicate_ids": duplicate_ids,
            "conflict_status": "conflict" if conflict_ids else "clear",
            "conflict_ids": conflict_ids,
        }
    )
    result["passed"] = bool(
        result["passed"]
        and result["rights_approved"]
        and result["permission_publishable"]
        and not duplicate_ids
        and not conflict_ids
    )
    return result


def publish(db, item: Knowledge, actor: str) -> KnowledgePublication:
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 731_905_421})
    version = (db.scalar(select(func.max(KnowledgePublication.version))) or 0) + 1
    document_ids = sorted(set(item.source_ids))
    manifest = {
        "version": version,
        "knowledge_ids": [item.id],
        "document_ids": document_ids,
        "content": {
            "id": item.id,
            "version": item.version + 1,
            "title": item.title,
            "answer_sha256": hashlib.sha256(item.answer.encode()).hexdigest(),
            "conditions_sha256": hashlib.sha256(item.conditions.encode()).hexdigest(),
            "evaluation": item.evaluation,
        },
    }
    publication = KnowledgePublication(
        version=version,
        manifest_sha256=hashlib.sha256(
            json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest(),
        knowledge_ids=[item.id],
        document_ids=document_ids,
        created_by=actor,
    )
    db.add(publication)
    for document_id in document_ids:
        document = db.get(Document, document_id)
        if document and document.visibility == "candidate":
            document.visibility = "public"
    item.publication_version = version
    return publication


def rollback(db, item: Knowledge, actor: str) -> KnowledgePublication | None:
    publication = db.scalar(
        select(KnowledgePublication)
        .where(
            KnowledgePublication.version == item.publication_version,
            KnowledgePublication.status == "active",
        )
        .with_for_update()
    )
    if not publication:
        return None
    publication.status = "rolled_back"
    publication.rolled_back_by = actor
    publication.rolled_back_at = now()
    for document_id in publication.document_ids:
        document = db.get(Document, document_id)
        if document and document.kind in {"agent_ticket", "human_resolution"}:
            document.visibility = "candidate"
    return publication
