"""Offline understanding evaluation. No gold labels are invented from coarse scenarios."""

import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.graph import local_understanding  # noqa: E402
from app.agent.provider import structured  # noqa: E402
from app.agent.schemas import Understanding  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.knowledge import retrieve_with_diagnostics  # noqa: E402


def confidence_score(prediction):
    candidates = prediction.get("intents", [])
    return max((item.get("confidence_bps", 0) for item in candidates), default=0) / 10000


def calibration_metrics(rows, bins=10):
    if not rows:
        return None
    brier = sum((row["confidence"] - row["correct"]) ** 2 for row in rows) / len(rows)
    ece = 0.0
    reliability = []
    for index in range(bins):
        lower = index / bins
        upper = (index + 1) / bins
        bucket = [
            row
            for row in rows
            if lower <= row["confidence"] <= upper
            and (index == bins - 1 or row["confidence"] < upper)
        ]
        if not bucket:
            continue
        accuracy = sum(row["correct"] for row in bucket) / len(bucket)
        confidence = sum(row["confidence"] for row in bucket) / len(bucket)
        ece += len(bucket) / len(rows) * abs(accuracy - confidence)
        reliability.append(
            {
                "lower": lower,
                "upper": upper,
                "samples": len(bucket),
                "accuracy": accuracy,
                "mean_confidence": confidence,
            }
        )
    return {"brier": brier, "ece": ece, "reliability": reliability}


def select_threshold(rows, target_accuracy=0.95):
    choices = []
    for threshold_bps in range(5000, 10001, 250):
        selected = [row for row in rows if row["confidence"] * 10000 >= threshold_bps]
        accuracy = (
            sum(row["correct"] for row in selected) / len(selected) if selected else None
        )
        choices.append(
            {
                "threshold_bps": threshold_bps,
                "coverage": len(selected) / len(rows) if rows else 0,
                "accuracy": accuracy,
            }
        )
    eligible = [
        choice
        for choice in choices
        if choice["accuracy"] is not None and choice["accuracy"] >= target_accuracy
    ]
    return max(eligible, key=lambda item: item["coverage"]) if eligible else None


def turns_for(row):
    turns = row.get("turns") or row.get("conversation") or []
    values = []
    for turn in turns:
        if isinstance(turn, str):
            values.append(turn)
        elif isinstance(turn, dict) and turn.get("role", "buyer") in {"buyer", "user"}:
            content = turn.get("content") or turn.get("message")
            if content:
                values.append(str(content))
    return values or [row["customer_message"]]


def field_ready(gold, field):
    reviewers = gold.get("field_reviewers", {}).get(field, gold.get("reviewers", []))
    adjudicated = field in gold.get("adjudicated_fields", []) or gold.get("adjudicated", False)
    return adjudicated and len(set(reviewers)) >= 2 and gold.get(field) is not None


def set_metrics(pairs):
    if not pairs:
        return None
    true_positive = false_positive = false_negative = exact = 0
    for predicted, expected in pairs:
        predicted = set(predicted)
        expected = set(expected)
        true_positive += len(predicted & expected)
        false_positive += len(predicted - expected)
        false_negative += len(expected - predicted)
        exact += predicted == expected
    precision = true_positive / max(1, true_positive + false_positive)
    recall = true_positive / max(1, true_positive + false_negative)
    return {
        "exact_match": exact / len(pairs),
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall)
        if precision + recall
        else 0,
    }


def visual_labels(values):
    labels = []
    for item in values:
        if isinstance(item, str):
            labels.append(item)
            continue
        region = item.get("region") or {}
        labels.append(
            "|".join(
                str(value or "").strip().casefold()
                for value in (
                    item.get("observation_type"),
                    item.get("region_label"),
                    item.get("visible_text"),
                    item.get("product_number"),
                    region.get("x_bps"),
                    region.get("y_bps"),
                    region.get("width_bps"),
                    region.get("height_bps"),
                )
            )
        )
    return labels


def rag_metrics(pairs):
    if not pairs:
        return None
    recall = 0
    reciprocal_rank = 0.0
    for predicted, expected in pairs:
        expected = set(expected)
        top_five = predicted[:5]
        recall += bool(expected.intersection(top_five))
        ranks = [
            index
            for index, source_id in enumerate(predicted, start=1)
            if source_id in expected
        ]
        reciprocal_rank += 1 / min(ranks) if ranks else 0
    return {"recall_at_5": recall / len(pairs), "mrr": reciprocal_rank / len(pairs)}


class EvalRuntime:
    def __init__(self):
        self.calls = 0
        self.usage = []

    def consume(self, kind):
        if kind == "model":
            self.calls += 1
            if self.calls > get_settings().llm_max_attempts:
                raise RuntimeError("Evaluation model budget exceeded")

    def guard(self):
        pass

    def provider_usage(self, usage):
        self.usage.append(usage)


async def evaluate(args):
    data = args.input.read_bytes()
    rows = [json.loads(line) for line in data.decode().splitlines()]
    if args.ticket_id:
        selected = set(args.ticket_id)
        rows = [row for row in rows if row["ticket_id"] in selected]
        missing = selected - {row["ticket_id"] for row in rows}
        if missing:
            raise ValueError(f"Unknown ticket IDs: {sorted(missing)}")
    settings = get_settings()
    # Group assignment is deterministic, including shared order/attachment connected groups.
    parent = {r["ticket_id"]: r["ticket_id"] for r in rows}

    def root(key):
        if parent[key] != key:
            parent[key] = root(parent[key])
        return parent[key]

    seen = {}
    for row in rows:
        links = [row.get("case_group_id"), row.get("order_ref")]
        links += [json.dumps(a, sort_keys=True) for a in row.get("attachments", [])]
        links += ["text:" + " ".join(row["customer_message"].casefold().split())]
        for link in filter(None, links):
            if link in seen:
                parent[root(row["ticket_id"])] = root(seen[link])
            seen[link] = row["ticket_id"]
    assignments = {}
    for row in rows:
        group = root(row["ticket_id"])
        bucket = int(hashlib.sha256(group.encode()).hexdigest()[:8], 16) % 10
        assignments[row["ticket_id"]] = {
            "group_id": group,
            "split": "test" if bucket >= 8 else "calibration" if bucket >= 6 else "dev",
        }
    annotations = [
        {
            "ticket_id": r["ticket_id"],
            **assignments[r["ticket_id"]],
            "source_row": r["source_row"],
            "gold_intents": None,
            "gold_product": None,
            "gold_safety": None,
            "gold_multiturn_intents": None,
            "gold_visual_observations": None,
            "gold_rag_source_ids": None,
            "gold_e2e_predicates": None,
            "reviewers": [],
            "adjudicated": False,
            "field_reviewers": {},
            "adjudicated_fields": [],
        }
        for r in rows
    ]
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "annotation_template.jsonl").write_text(
        "".join(json.dumps(a, ensure_ascii=False) + "\n" for a in annotations)
    )
    gold = {}
    if args.gold:
        gold = {
            g["ticket_id"]: g
            for g in (json.loads(line) for line in args.gold.read_text().splitlines())
        }
    predicted = []
    configured = bool(settings.llm_api_key and settings.llm_model)
    for row in rows:
        if args.mode == "prepare" or (args.mode == "model" and not configured):
            break
        try:
            turn_predictions = []
            total_calls = 0
            evaluation_images = []
            if args.mode == "model" and settings.llm_vision:
                for attachment in row.get("attachments", []):
                    path = args.input.parent / "attachments" / attachment["filename"]
                    if attachment.get("evaluation_eligible") and path.is_file():
                        evaluation_images.append(
                            SimpleNamespace(
                                id=attachment["attachment_id"],
                                mime=attachment["media_type"],
                                path=str(path),
                            )
                        )
            for turn_index, content in enumerate(turns_for(row)):
                runtime = EvalRuntime()
                parsed = (
                    await structured(
                        Understanding,
                        "Extract independent intents, candidate product, safety signals, and only "
                        "directly visible regional image facts. Include attachment_index, quality, "
                        "visible_text, product_number only when readable, and normalized region "
                        "coordinates. Do not infer authorization or invisible facts.",
                        {"message": content},
                        runtime,
                        images=evaluation_images if turn_index == 0 else [],
                    )
                    if args.mode == "model"
                    else local_understanding(content)
                )
                total_calls += runtime.calls
                turn_predictions.append(parsed.model_dump())
            prediction = turn_predictions[0]
            product = (
                (prediction.get("product_resolution") or {}).get("product_number")
                or prediction.get("product_candidate")
                or row.get("sku")
                or ""
            )
            retrieval_source_ids = []
            retrieval_status = "not_run"
            if product:
                try:
                    with SessionLocal() as db:
                        retrieval = retrieve_with_diagnostics(
                            db,
                            row["customer_message"],
                            limit=5,
                            product=product,
                        )
                    retrieval_source_ids = [
                        item["document_id"] for item in retrieval["sources"]
                    ]
                    retrieval_status = "ok"
                except Exception as exc:
                    retrieval_status = f"error:{type(exc).__name__}"
            predicted.append(
                {
                    "ticket_id": row["ticket_id"],
                    "prediction": prediction,
                    "turn_predictions": turn_predictions,
                    "retrieval_source_ids": retrieval_source_ids,
                    "retrieval_status": retrieval_status,
                    "visual_observations": prediction.get("visual_observations", []),
                    "e2e_predicates": {},
                    "calls": total_calls,
                    "status": "ok",
                }
            )
        except Exception as exc:
            predicted.append(
                {
                    "ticket_id": row["ticket_id"],
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "error_code": str(exc)[:120],
                }
            )
    valid_gold = {
        k: g
        for k, g in gold.items()
        if field_ready(g, "gold_intents")
    }
    scored = [
        p
        for p in predicted
        if p["ticket_id"] in valid_gold and assignments[p["ticket_id"]]["split"] == "test"
    ]
    calibrated = [
        p
        for p in predicted
        if p["ticket_id"] in valid_gold
        and assignments[p["ticket_id"]]["split"] == "calibration"
    ]

    def score_rows(items):
        return [
            {
                "ticket_id": item["ticket_id"],
                "confidence": confidence_score(item["prediction"])
                if item["status"] == "ok"
                else 0,
                "correct": int(
                    item["status"] == "ok"
                    and set(candidate["intent"] for candidate in item["prediction"]["intents"])
                    == set(valid_gold[item["ticket_id"]]["gold_intents"])
                ),
            }
            for item in items
        ]

    calibration_rows = score_rows(calibrated)
    test_rows = score_rows(scored)
    correct = sum(
        p["status"] == "ok"
        and set(c["intent"] for c in p["prediction"]["intents"])
        == set(valid_gold[p["ticket_id"]]["gold_intents"])
        for p in scored
    )
    multiturn_pairs = []
    visual_pairs = []
    rag_pairs = []
    e2e_pairs = []
    for item in predicted:
        gold_item = gold.get(item["ticket_id"], {})
        if field_ready(gold_item, "gold_multiturn_intents"):
            predicted_turns = [
                [candidate["intent"] for candidate in turn["intents"]]
                for turn in item.get("turn_predictions", [])
            ]
            expected_turns = gold_item["gold_multiturn_intents"]
            if len(predicted_turns) == len(expected_turns):
                multiturn_pairs.extend(zip(predicted_turns, expected_turns, strict=True))
        if field_ready(gold_item, "gold_visual_observations"):
            visual_pairs.append(
                (
                    visual_labels(item.get("visual_observations", [])),
                    visual_labels(gold_item["gold_visual_observations"]),
                )
            )
        if field_ready(gold_item, "gold_rag_source_ids"):
            rag_pairs.append(
                (item.get("retrieval_source_ids", []), gold_item["gold_rag_source_ids"])
            )
        if field_ready(gold_item, "gold_e2e_predicates"):
            e2e_pairs.append(
                (item.get("e2e_predicates", {}), gold_item["gold_e2e_predicates"])
            )
    end_to_end_exact = (
        sum(predicted_value == expected for predicted_value, expected in e2e_pairs)
        / len(e2e_pairs)
        if e2e_pairs
        else None
    )
    report = {
        "schema_version": "2.0",
        "scope": "offline_multi_suite_evaluation",
        "mode": args.mode,
        "model": settings.llm_model if args.mode == "model" else None,
        "input_sha256": hashlib.sha256(data).hexdigest(),
        "samples": len(rows),
        "selected_ticket_ids": args.ticket_id or [],
        "split_counts": dict(Counter(a["split"] for a in assignments.values())),
        "predicted": len(predicted),
        "status_counts": dict(Counter(p["status"] for p in predicted)),
        "gold_test_denominator": len(scored),
        "intent_exact_match": correct / len(scored) if scored else None,
        "suites": {
            "first_message_understanding": {
                "denominator": len(scored),
                "intent_exact_match": correct / len(scored) if scored else None,
                "status": "measured" if scored else "blocked_missing_double_reviewed_gold",
            },
            "multiturn_understanding": {
                "denominator": len(multiturn_pairs),
                "intent_metrics": set_metrics(multiturn_pairs),
                "status": "measured"
                if multiturn_pairs
                else "blocked_missing_double_reviewed_gold_or_turns",
            },
            "visual_region_understanding": {
                "denominator": len(visual_pairs),
                "metrics": set_metrics(visual_pairs),
                "status": "measured"
                if visual_pairs
                else "blocked_missing_double_reviewed_gold",
            },
            "rag_retrieval": {
                "denominator": len(rag_pairs),
                "metrics": rag_metrics(rag_pairs),
                "status": "measured"
                if rag_pairs and any(pair[0] for pair in rag_pairs)
                else "blocked_retrieval_runner_not_connected"
                if rag_pairs
                else "blocked_missing_double_reviewed_gold",
            },
            "end_to_end_business_predicates": {
                "denominator": len(e2e_pairs),
                "exact_match": end_to_end_exact,
                "status": "measured"
                if e2e_pairs and any(pair[0] for pair in e2e_pairs)
                else "blocked_e2e_runner_not_connected"
                if e2e_pairs
                else "blocked_missing_double_reviewed_gold",
            },
        },
        "calibration": {
            "denominator": len(calibration_rows),
            "metrics": calibration_metrics(calibration_rows),
            "selected_threshold": select_threshold(calibration_rows),
            "target_accuracy": 0.95,
        },
        "test_confidence": calibration_metrics(test_rows),
        "quality_status": "measured" if scored else "blocked_missing_double_reviewed_gold",
        "provider_status": "blocked_not_configured"
        if args.mode == "model" and not configured
        else "not_applicable"
        if args.mode != "model"
        else "completed"
        if predicted and all(item["status"] == "ok" for item in predicted)
        else "completed_with_errors",
        "limitations": [
            "Coarse source scenarios are not gold intent labels.",
            "Every suite requires field-level adjudication by at least two distinct reviewers.",
            "The visual runner executes only in model mode with LLM_VISION enabled and local "
            "evaluation attachments; metrics still require double-reviewed regional gold.",
            "End-to-end business predicates are measured by the separate frozen C01-C10 runner.",
            "RAG scores are withheld when retrieval predictions are not produced.",
            "Split draft prevents exact duplicate/order/attachment leakage; "
            "near duplicates need review.",
        ],
    }
    (args.output / "predictions.jsonl").write_text(
        "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in predicted)
    )
    (args.output / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input", type=Path, default=ROOT / "var/competition/normalized/tickets.jsonl"
    )
    parser.add_argument("--output", type=Path, default=ROOT / "var/evaluation")
    parser.add_argument("--gold", type=Path)
    parser.add_argument("--ticket-id", action="append")
    parser.add_argument("--mode", choices=["prepare", "baseline", "model"], default="prepare")
    asyncio.run(evaluate(parser.parse_args()))


if __name__ == "__main__":
    main()
