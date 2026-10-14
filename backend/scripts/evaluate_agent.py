"""Offline understanding evaluation. No gold labels are invented from coarse scenarios."""

import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.graph import local_understanding  # noqa: E402
from app.agent.provider import structured  # noqa: E402
from app.agent.schemas import Understanding  # noqa: E402
from app.config import get_settings  # noqa: E402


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


class EvalRuntime:
    def __init__(self):
        self.calls = 0
        self.usage = []

    def consume(self, kind):
        if kind == "model":
            self.calls += 1
            if self.calls > 2:
                raise RuntimeError("Evaluation model budget exceeded")

    def guard(self):
        pass

    def provider_usage(self, usage):
        self.usage.append(usage)


async def evaluate(args):
    data = args.input.read_bytes()
    rows = [json.loads(line) for line in data.decode().splitlines()]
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
            "reviewers": [],
            "adjudicated": False,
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
        runtime = EvalRuntime()
        try:
            parsed = (
                await structured(
                    Understanding,
                    "Extract independent intents, candidate product and safety signals. "
                    "Do not infer authorization.",
                    {"message": row["customer_message"]},
                    runtime,
                )
                if args.mode == "model"
                else local_understanding(row["customer_message"])
            )
            predicted.append(
                {
                    "ticket_id": row["ticket_id"],
                    "prediction": parsed.model_dump(),
                    "calls": runtime.calls,
                    "status": "ok",
                }
            )
        except Exception as exc:
            predicted.append(
                {"ticket_id": row["ticket_id"], "status": "error", "error_type": type(exc).__name__}
            )
    valid_gold = {
        k: g
        for k, g in gold.items()
        if (
            g.get("adjudicated")
            and len(set(g.get("reviewers", []))) >= 2
            and g.get("gold_intents") is not None
        )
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
    report = {
        "schema_version": "1.0",
        "scope": "first_message_understanding_only",
        "mode": args.mode,
        "model": settings.llm_model if args.mode == "model" else None,
        "input_sha256": hashlib.sha256(data).hexdigest(),
        "samples": len(rows),
        "split_counts": dict(Counter(a["split"] for a in assignments.values())),
        "predicted": len(predicted),
        "status_counts": dict(Counter(p["status"] for p in predicted)),
        "gold_test_denominator": len(scored),
        "intent_exact_match": correct / len(scored) if scored else None,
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
        else "requested",
        "limitations": [
            "Coarse source scenarios are not gold intent labels.",
            "No multi-turn, visual-region, NSS, vector retrieval or end-to-end claims.",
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
    parser.add_argument("--mode", choices=["prepare", "baseline", "model"], default="prepare")
    asyncio.run(evaluate(parser.parse_args()))


if __name__ == "__main__":
    main()
