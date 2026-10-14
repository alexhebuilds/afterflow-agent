"""Append-only decision audit records with per-service hash chaining."""

import hashlib
import json

from sqlalchemy import select, text

from app.db import DecisionEvent, now

ZERO_HASH = "0" * 64


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def append_decision_event(
    db,
    session_id: str,
    event_type: str,
    payload: dict,
    *,
    actor: str = "system",
    run_id: str | None = None,
    attempt_id: str | None = None,
    delegation_id: str | None = None,
) -> DecisionEvent:
    lock = int.from_bytes(hashlib.sha256(session_id.encode()).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
    previous = db.scalar(
        select(DecisionEvent.event_hash)
        .where(DecisionEvent.session_id == session_id)
        .order_by(DecisionEvent.id.desc())
        .limit(1)
    ) or ZERO_HASH
    created_at = now()
    payload_sha = digest(payload)
    envelope = {
        "session_id": session_id,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "delegation_id": delegation_id,
        "event_type": event_type,
        "actor": actor,
        "payload_sha256": payload_sha,
        "previous_hash": previous,
        "created_at": created_at.isoformat(),
    }
    item = DecisionEvent(
        session_id=session_id,
        run_id=run_id,
        attempt_id=attempt_id,
        delegation_id=delegation_id,
        event_type=event_type,
        actor=actor,
        payload=payload,
        payload_sha256=payload_sha,
        previous_hash=previous,
        event_hash=digest(envelope),
        created_at=created_at,
    )
    db.add(item)
    db.flush()
    return item


def verify_chain(rows: list[DecisionEvent]) -> bool:
    previous = ZERO_HASH
    for row in rows:
        if row.previous_hash != previous or digest(row.payload) != row.payload_sha256:
            return False
        envelope = {
            "session_id": row.session_id,
            "run_id": row.run_id,
            "attempt_id": row.attempt_id,
            "delegation_id": row.delegation_id,
            "event_type": row.event_type,
            "actor": row.actor,
            "payload_sha256": row.payload_sha256,
            "previous_hash": row.previous_hash,
            "created_at": row.created_at.isoformat(),
        }
        if digest(envelope) != row.event_hash:
            return False
        previous = row.event_hash
    return True
