"""Reproducible Module 4 evaluation against annotated and policy fixtures."""

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.emotion import (  # noqa: E402
    CLASSIFIER_VERSION,
    advance_emotion_state,
    assess_emotion,
)

LEVEL_BY_SOURCE_LABEL = {
    "生气": "enraged",
    "不满": "dissatisfied",
    "轻微不满": "dissatisfied",
    "轻微生气": "dissatisfied",
}
STRATEGY_BY_LEVEL = {
    "neutral": "standard",
    "dissatisfied": "comfort_first",
    "enraged": "rapid_resolution",
    "complaint_risk": "escalation_alert",
}
COMPOUND_FIXTURES = [
    {
        "text": "体验太差了，你们就是垃圾！马上处理，否则我去12315投诉并曝光。",
        "level": "complaint_risk",
        "labels": ["dissatisfaction", "rage", "complaint_risk"],
        "urgency": "high",
    },
    {
        "text": "机器又坏了，我真的很失望，请尽快处理。",
        "level": "dissatisfied",
        "labels": ["dissatisfaction"],
        "urgency": "medium",
    },
    {
        "text": "你们这个服务太离谱了，马上给我解决。",
        "level": "enraged",
        "labels": ["rage"],
        "urgency": "high",
    },
    {
        "text": "电源线破皮露出铜丝，我不敢用了。",
        "level": "neutral",
        "labels": [],
        "urgency": "critical",
    },
]


def metrics(rows):
    labels = ["neutral", "dissatisfied", "enraged", "complaint_risk"]
    result = {}
    for label in labels:
        tp = sum(gold == predicted == label for gold, predicted in rows)
        fp = sum(gold != label and predicted == label for gold, predicted in rows)
        fn = sum(gold == label and predicted != label for gold, predicted in rows)
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision is not None and recall is not None and precision + recall
            else None
        )
        result[label] = {
            "support": sum(gold == label for gold, _ in rows),
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }
    return result


def evaluate(input_path: Path):
    payload = input_path.read_bytes()
    with input_path.open(encoding="utf-8-sig", newline="") as source:
        source_rows = list(csv.DictReader(source))
    outcomes = []
    errors = []
    for row in source_rows:
        gold = LEVEL_BY_SOURCE_LABEL.get(row["情绪"], "neutral")
        assessment = assess_emotion(row["用户消息"])
        outcomes.append((gold, assessment.level))
        if gold != assessment.level:
            errors.append(
                {
                    "source_row": int(row["编号"]),
                    "source_label": row["情绪"],
                    "gold": gold,
                    "predicted": assessment.level,
                }
            )

    fixture_results = []
    for fixture in COMPOUND_FIXTURES:
        assessment = assess_emotion(fixture["text"])
        actual = {
            "level": assessment.level,
            "labels": assessment.labels,
            "urgency": assessment.urgency,
        }
        fixture_results.append(
            {
                "expected": {key: fixture[key] for key in ("level", "labels", "urgency")},
                "actual": actual,
                "passed": actual["level"] == fixture["level"]
                and set(actual["labels"]) == set(fixture["labels"])
                and actual["urgency"] == fixture["urgency"],
            }
        )

    state = None
    transitions = []
    for turn, text in enumerate(
        [
            "这次体验很差，处理太慢了。",
            "你们太垃圾了，马上给我处理。",
            "我要去12315投诉并曝光。",
            "好的，谢谢。",
        ],
        start=1,
    ):
        state = advance_emotion_state(
            state.model_dump() if state else None,
            assess_emotion(text),
            f"evaluation-message-{turn}",
        )
        transitions.append(
            {
                "turn": turn,
                "level": state.assessment.level,
                "transition": state.transition,
                "strategy": state.strategy.code,
                "effective_turn": state.effective_turn,
                "adjustment_lag_turns": state.adjustment_lag_turns,
            }
        )

    correct = sum(gold == predicted for gold, predicted in outcomes)
    accuracy = correct / len(outcomes)
    policy_mismatches = sum(
        item["strategy"] != STRATEGY_BY_LEVEL[item["level"]] for item in transitions
    )
    max_lag = max(item["adjustment_lag_turns"] for item in transitions)
    passed = (
        accuracy >= 0.95
        and all(item["passed"] for item in fixture_results)
        and policy_mismatches == 0
        and max_lag <= 1
    )
    return {
        "schema_version": "emotion-evaluation.v1",
        "classifier_version": CLASSIFIER_VERSION,
        "input": {
            "path": str(input_path.relative_to(ROOT)),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "samples": len(outcomes),
            "provenance": "teammate_submission_simulated_with_source_emotion_labels",
        },
        "emotion_level_accuracy": accuracy,
        "correct": correct,
        "confusion_matrix": {
            f"{gold}->{predicted}": count
            for (gold, predicted), count in sorted(Counter(outcomes).items())
        },
        "per_class": metrics(outcomes),
        "errors": errors,
        "compound_policy_fixtures": fixture_results,
        "transition_trace": transitions,
        "strategy_mismatches": policy_mismatches,
        "max_adjustment_lag_turns": max_lag,
        "thresholds": {
            "emotion_level_accuracy_min": 0.95,
            "strategy_mismatches_max": 0,
            "adjustment_lag_turns_max": 1,
        },
        "quality_status": "passed" if passed else "failed",
        "limitations": [
            "The 300-row source has no complaint-risk class; complaint-risk coverage is "
            "reported as deterministic policy conformance, not independent accuracy.",
            "Source labels are single-review simulated annotations, not a double-reviewed "
            "production test set.",
            "Emotion changes service expression and priority only; it does not alter "
            "authorization, warranty, refund, or replacement eligibility.",
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input",
        type=Path,
        default=(
            ROOT
            / "data/reference/teammate_submission/simulated_data"
            / "安克客服对话300条模拟记录.csv"
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "var/evaluation/emotion/report.json",
    )
    args = parser.parse_args()
    report = evaluate(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["quality_status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
