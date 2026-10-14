"""Risk-aware confidence gates layered on top of deterministic evidence status."""

from sqlalchemy import select

from app.agent.audit import append_decision_event
from app.agent.schemas import GateResult
from app.config import get_settings
from app.db import Evidence, GateDecision

VERIFIED_SOURCE_KINDS = {"authorized_tool", "staff_verified"}


def threshold_for(risk: str) -> int:
    settings = get_settings()
    return {
        "informational": settings.gate_informational_threshold_bps,
        "guidance": settings.gate_guidance_threshold_bps,
        "transactional": settings.gate_transactional_threshold_bps,
        "safety": 10000,
    }[risk]


def assess_gate(
    db,
    service,
    *,
    risk: str,
    required_fields: list[str] | tuple[str, ...] = (),
    verified_fields: list[str] | tuple[str, ...] = (),
    signal_scores_bps: list[int] | tuple[int, ...] = (),
    task_id: str | None = None,
) -> GateResult:
    evidence = {
        item.field: item
        for item in db.scalars(select(Evidence).where(Evidence.session_id == service.id))
    }
    refs = [
        item.id
        for item in evidence.values()
        if item.status == "confirmed" and item.field in set(required_fields)
    ]
    reasons = []
    if any(score < 0 or score > 10000 for score in signal_scores_bps):
        raise ValueError("gate signal score must be between 0 and 10000 basis points")
    scores = list(signal_scores_bps)
    for field in required_fields:
        item = evidence.get(field)
        if not item or item.status == "missing":
            reasons.append(f"MISSING_{field.upper()}")
            continue
        if item.status == "conflict":
            reasons.append(f"CONFLICT_{field.upper()}")
            continue
        if item.status != "confirmed":
            reasons.append(f"UNCONFIRMED_{field.upper()}")
            continue
        source_kinds = {source.get("kind") for source in item.sources}
        if field in verified_fields and not (source_kinds & VERIFIED_SOURCE_KINDS):
            reasons.append(f"UNVERIFIED_{field.upper()}")
            continue
        scores.append(item.confidence_bps)

    threshold = threshold_for(risk)
    score = min(scores) if scores else (10000 if not required_fields else 0)
    if risk == "safety":
        decision = "handoff"
        reasons.append("SAFETY_HUMAN_REQUIRED")
    elif any(code.startswith("CONFLICT_") for code in reasons):
        decision = "block"
    elif reasons:
        decision = "handoff" if risk == "transactional" else "clarify"
    elif score >= threshold:
        decision = "allow"
    else:
        decision = "handoff" if risk == "transactional" else "clarify"
        reasons.append("CONFIDENCE_BELOW_THRESHOLD")

    settings = get_settings()
    result = GateResult(
        risk=risk,
        score_bps=score,
        threshold_bps=threshold,
        decision=decision,
        reason_codes=reasons,
        evidence_refs=refs,
        calibration_version=settings.gate_calibration_version,
    )
    row = GateDecision(
        session_id=service.id,
        task_id=task_id,
        **result.model_dump(),
    )
    db.add(row)
    db.flush()
    append_decision_event(
        db,
        service.id,
        "gate_decision",
        {
            "gate_id": row.id,
            "risk": result.risk,
            "score_bps": result.score_bps,
            "threshold_bps": result.threshold_bps,
            "decision": result.decision,
            "reason_codes": result.reason_codes,
            "evidence_refs": result.evidence_refs,
            "calibration_version": result.calibration_version,
        },
    )
    return result
