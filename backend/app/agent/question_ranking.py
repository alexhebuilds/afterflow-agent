"""Deterministic, auditable ranking for one clarification question per turn."""

import hashlib
import json

from app.agent.schemas import ClarificationOption, QuestionCandidate

RECOGNIZED_FIELDS = {
    "product",
    "order_ref",
    "order_access",
    "line_id",
    "country",
    "seller",
    "purchase_date",
    "sn",
    "address",
    "purchase_proof",
    "fault_evidence",
    "diagnosis",
    "symptom",
    "error_code",
    "part",
    "other",
}


def _question_id(
    field: str,
    source_kind: str,
    task_ids: list[str],
    hypothesis_ids: list[str],
) -> str:
    raw = json.dumps(
        [field, source_kind, sorted(task_ids), sorted(hypothesis_ids)],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"question-{hashlib.sha256(raw.encode()).hexdigest()[:24]}"


def candidate(
    field: str,
    source_kind: str,
    *,
    task_ids: list[str] | None = None,
    hypothesis_ids: list[str] | None = None,
    expected_effect: str = "unblock_task",
    answerability: str = "free_text",
    user_burden: int = 1,
    is_required: bool = False,
    risk_level: str = "normal",
    question: str | None = None,
    options: list[dict] | None = None,
) -> QuestionCandidate:
    tasks = sorted(set(task_ids or []))
    hypotheses = sorted(set(hypothesis_ids or []))
    return QuestionCandidate(
        question_id=_question_id(field, source_kind, tasks, hypotheses),
        field=field,
        source_kind=source_kind,
        target_task_ids=tasks,
        target_hypothesis_ids=hypotheses,
        expected_effect=expected_effect,
        answerability=answerability,
        user_burden=user_burden,
        is_required=is_required,
        risk_level=risk_level,
        question=question,
        options=[ClarificationOption.model_validate(item) for item in (options or [])],
    )


def _field_from_missing(value: str) -> str:
    normalized = value.casefold()
    for field in sorted(RECOGNIZED_FIELDS, key=len, reverse=True):
        if field in normalized:
            return field
    if any(token in normalized for token in ("故障码", "错误码", "error code")):
        return "error_code"
    if any(token in normalized for token in ("症状", "现象", "symptom")):
        return "symptom"
    if any(token in normalized for token in ("部件", "配件", "part", "accessory")):
        return "part"
    return "other"


def collect_question_candidates(
    *,
    tasks: list,
    evidence: dict,
    understanding: dict,
    preferred: QuestionCandidate | None = None,
) -> list[QuestionCandidate]:
    task_ids = [str(item.id) for item in tasks]
    candidates: list[QuestionCandidate] = []
    product = evidence.get("product")
    product_confirmed = bool(product and product.status == "confirmed")
    visual_conflict = evidence.get("visual_product_conflict")
    if visual_conflict and visual_conflict.status == "conflict":
        candidates.append(
            candidate(
                "product",
                "evidence_conflict",
                task_ids=task_ids,
                expected_effect="resolve_conflict",
                answerability="choice",
                is_required=True,
                risk_level="critical",
            )
        )
    elif not product_confirmed and task_ids:
        candidates.append(
            candidate(
                "product",
                "product_resolution",
                task_ids=task_ids,
                answerability="choice",
                is_required=True,
                risk_level="high",
            )
        )

    for item in tasks:
        for field in item.state.get("missing_fields", []):
            candidates.append(
                candidate(
                    str(field),
                    "task_dependency",
                    task_ids=[str(item.id)],
                    answerability=(
                        "upload" if field in {"purchase_proof", "fault_evidence"} else "free_text"
                    ),
                    user_burden=3 if field in {"purchase_proof", "fault_evidence"} else 1,
                    is_required=True,
                    risk_level=(
                        "high" if item.kind in {"after_sales", "logistics", "policy"} else "normal"
                    ),
                )
            )
        hypotheses = item.state.get(
            "diagnostic_hypotheses",
            (item.state.get("knowledge") or {}).get("hypotheses", []),
        )
        for hypothesis in hypotheses:
            if not hypothesis.get("unverified_conditions"):
                continue
            candidates.append(
                candidate(
                    "diagnosis",
                    "diagnostic_hypothesis",
                    task_ids=[str(item.id)],
                    hypothesis_ids=[str(hypothesis.get("hypothesis_id") or "")],
                    expected_effect="separate_hypotheses",
                    answerability="tool_result",
                    user_burden=2,
                )
            )

    visual_part = evidence.get("visual_part_clarification")
    visual_quality = evidence.get("visual_clarification")
    if (
        visual_part
        and visual_part.status == "inferred"
        or visual_quality
        and visual_quality.status == "inferred"
    ):
        candidates.append(
            candidate(
                "fault_evidence",
                "visual_quality",
                task_ids=task_ids,
                expected_effect="improve_evidence",
                answerability="upload",
                user_burden=4,
                is_required=True,
            )
        )

    for missing in understanding.get("missing_info", []):
        candidates.append(
            candidate(
                _field_from_missing(str(missing)),
                "model_gap",
                task_ids=task_ids,
                answerability="free_text",
                user_burden=1,
            )
        )
    if preferred:
        candidates.append(preferred)
    return candidates


def rank_question_candidates(
    candidates: list[QuestionCandidate],
    *,
    question_counts: dict[str, int] | None = None,
    per_gap_limit: int = 2,
) -> list[QuestionCandidate]:
    counts = question_counts or {}
    merged: dict[str, QuestionCandidate] = {}
    for item in candidates:
        existing = merged.get(item.field)
        if not existing:
            merged[item.field] = item.model_copy(deep=True)
            continue
        existing.target_task_ids = sorted(set(existing.target_task_ids + item.target_task_ids))
        existing.target_hypothesis_ids = sorted(
            set(existing.target_hypothesis_ids + item.target_hypothesis_ids)
        )
        existing.is_required = existing.is_required or item.is_required
        existing.risk_level = max(
            (existing.risk_level, item.risk_level),
            key={"normal": 0, "high": 1, "critical": 2}.get,
        )
        if item.question and not existing.question:
            existing.question = item.question
            existing.options = item.options

    ranked = []
    effect_value = {
        "unblock_task": 1600,
        "resolve_conflict": 2600,
        "separate_hypotheses": 1100,
        "select_sop_branch": 1200,
        "improve_evidence": 900,
    }
    risk_value = {"normal": 0, "high": 1200, "critical": 2400}
    answerability_value = {
        "choice": 500,
        "free_text": 250,
        "tool_result": 100,
        "upload": 0,
    }
    for item in merged.values():
        repeats = counts.get(item.field, 0)
        if repeats >= per_gap_limit:
            continue
        breakdown = {
            "required": 5000 if item.is_required else 0,
            "tasks_advanced": min(len(item.target_task_ids), 4) * 900,
            "hypotheses_separated": min(len(item.target_hypothesis_ids), 4) * 650,
            "expected_effect": effect_value[item.expected_effect],
            "risk_reduction": risk_value[item.risk_level],
            "answerability": answerability_value[item.answerability],
            "user_burden": -item.user_burden * 400,
            "repeat_penalty": -repeats * 1800,
        }
        item.repeat_penalty = repeats
        item.score_breakdown = breakdown
        item.score = sum(breakdown.values())
        ranked.append(item)
    return sorted(
        ranked,
        key=lambda item: (
            not item.is_required,
            -item.score,
            item.field,
            item.question_id,
        ),
    )


def question_ranking_audit(candidates: list[QuestionCandidate]) -> dict:
    return {
        "strategy": "question-utility-heuristic.v1",
        "selected_question_id": candidates[0].question_id if candidates else None,
        "candidates": [
            {
                "question_id": item.question_id,
                "field": item.field,
                "source_kind": item.source_kind,
                "target_task_ids": item.target_task_ids,
                "target_hypothesis_ids": item.target_hypothesis_ids,
                "is_required": item.is_required,
                "score": item.score,
                "score_breakdown": item.score_breakdown,
            }
            for item in candidates
        ],
    }
