"""Rank the next question for both intake and retrieval."""

from app.agent.domain import facts
from app.agent.question_ranking import candidate as question_candidate
from app.agent.question_ranking import (
    collect_question_candidates,
    question_ranking_audit,
    rank_question_candidates,
)
from app.agent.schemas import QuestionCandidate
from app.agent.turn_context import active_tasks
from app.db import Service, SessionLocal

CLARIFIABLE_FIELDS = ("symptom", "error_code", "part", "other")

CLARIFY_INSTRUCTION = (
    "Decide whether exactly one missing free-text field blocks answering this request. "
    "Ask for at most one field per turn, only from the allowed set. "
    "needs_clarification=false when the information is already sufficient, the gap "
    "cannot be filled by a single free-text field, or the field belongs to "
    "product/order/dealer identity (those follow fixed forms). "
    "field must be one of: symptom (what happened / what to reproduce), "
    "error_code (numeric or letter-digit code shown on the device), "
    "part (which accessory or part is involved), other (any other free text). "
    "question is the user-facing prompt written in the user's locale. "
    "options are optional suggested completions (max 8); leave empty to show a "
    "free-text input. reason is an internal short note, never shown to the user."
)


def ranked_question(
    db,
    service,
    understanding: dict,
    preferred: QuestionCandidate,
    *,
    allowed_fields: set[str] | None = None,
) -> tuple[QuestionCandidate | None, dict]:
    candidates = collect_question_candidates(
        tasks=active_tasks(db, service),
        evidence=facts(db, service),
        understanding=understanding,
        preferred=preferred,
    )
    if allowed_fields is not None:
        candidates = [item for item in candidates if item.field in allowed_fields]
    question_limit = min(
        2,
        (service.agent_state.get("emotion") or {})
        .get("strategy", {})
        .get("max_clarification_questions", 2),
    )
    ranked = rank_question_candidates(
        candidates,
        question_counts=service.agent_state.get("question_counts", {}),
        per_gap_limit=question_limit,
    )
    return (ranked[0] if ranked else None), question_ranking_audit(ranked)


def select_clarification(service_id, understanding, clarification, source):
    if not clarification or not clarification.needs_clarification or not clarification.field:
        return None
    with SessionLocal() as db:
        service = db.get(Service, service_id)
        selected, audit = ranked_question(
            db,
            service,
            understanding,
            question_candidate(
                clarification.field,
                "model_gap",
                task_ids=[item.id for item in active_tasks(db, service)],
                question=clarification.question,
                options=[
                    {"value": item.value, "label": item.label} for item in clarification.options
                ],
            ),
            allowed_fields=set(CLARIFIABLE_FIELDS),
        )
    if not selected:
        return None
    return {
        "field": selected.field,
        "question": selected.question or "",
        "options": [item.model_dump() for item in selected.options],
        "reason": clarification.reason,
        "question_id": selected.question_id,
        "ranking_audit": audit,
        "source": source,
    }
