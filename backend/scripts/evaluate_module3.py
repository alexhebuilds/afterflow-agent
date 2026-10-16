"""Evaluate deterministic module-3 rules against labeled engineering regressions."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.agent.understanding import analyze_text, resolve_routes  # noqa: E402

DEFAULT_INPUT = BACKEND_ROOT / "tests/fixtures/module3_regression.jsonl"


def _ratio(correct: int, total: int) -> float | None:
    return correct / total if total else None


def _intent_key(candidate) -> str:
    return f"{candidate.intent}:{candidate.action}"


def evaluate(path: Path) -> dict:
    data = path.read_bytes()
    rows = [json.loads(line) for line in data.decode().splitlines() if line.strip()]
    product_total = product_correct = 0
    intent_rows = intent_exact = 0
    demand_total = demand_recovered = 0
    multi_total = multi_recovered = 0
    fault_total = fault_recovered = 0
    route_total = route_errors = 0
    failures = []

    for row in rows:
        prediction = analyze_text(row["text"])
        predicted_intents = {_intent_key(item) for item in prediction.intents}
        expected_intents = set(row.get("expected_intents", []))
        if expected_intents:
            intent_rows += 1
            intent_exact += predicted_intents == expected_intents
            recovered = len(predicted_intents & expected_intents)
            demand_total += len(expected_intents)
            demand_recovered += recovered
            if len(expected_intents) > 1:
                multi_total += len(expected_intents)
                multi_recovered += recovered
            if predicted_intents != expected_intents:
                failures.append(
                    {
                        "id": row["id"],
                        "field": "intents",
                        "expected": sorted(expected_intents),
                        "actual": sorted(predicted_intents),
                    }
                )

        if "expected_product_status" in row:
            product_total += 1
            expected_candidates = row.get("expected_candidates")
            resolution = prediction.product_resolution
            correct = (
                resolution.status == row["expected_product_status"]
                and resolution.product_number == row.get("expected_product_number")
                and (
                    expected_candidates is None
                    or set(resolution.candidate_product_numbers)
                    == set(expected_candidates)
                )
            )
            product_correct += correct
            if not correct:
                failures.append(
                    {
                        "id": row["id"],
                        "field": "product",
                        "expected": {
                            "status": row["expected_product_status"],
                            "product_number": row.get("expected_product_number"),
                            "candidates": expected_candidates,
                        },
                        "actual": resolution.model_dump(),
                    }
                )

        expected_faults = set(row.get("expected_faults", []))
        if expected_faults:
            predicted_faults = {item.fault_type for item in prediction.fault_candidates}
            recovered = len(predicted_faults & expected_faults)
            fault_total += len(expected_faults)
            fault_recovered += recovered
            if recovered != len(expected_faults):
                failures.append(
                    {
                        "id": row["id"],
                        "field": "faults",
                        "expected": sorted(expected_faults),
                        "actual": sorted(predicted_faults),
                    }
                )

        expected_routes = row.get("expected_routes", {})
        if expected_routes:
            context = row["route_context"]
            routed_intents = [
                item.model_copy(
                    update={
                        "request_item_id": hashlib.sha256(
                            f"{row['id']}:{_intent_key(item)}".encode()
                        ).hexdigest()
                    }
                )
                for item in prediction.intents
            ]
            action_by_request = {
                candidate.request_item_id: candidate.action
                for candidate in routed_intents
            }
            decisions = {
                f"{item.intent}:{action_by_request[item.request_item_id]}": item
                for item in resolve_routes(
                    routed_intents,
                    country=context.get("country"),
                    order_lookup_status=context["order_lookup_status"],
                    dealer_authorization=context["dealer_authorization"],
                    available_fields=set(context.get("available_fields", [])),
                )
            }
            for key, expected in expected_routes.items():
                route_total += 1
                actual = decisions.get(key)
                correct = bool(
                    actual
                    and actual.route_id == expected["route_id"]
                    and actual.status == expected["status"]
                    and actual.region_id == expected.get("region_id")
                )
                route_errors += not correct
                if not correct:
                    failures.append(
                        {
                            "id": row["id"],
                            "field": f"route:{key}",
                            "expected": expected,
                            "actual": actual.model_dump() if actual else None,
                        }
                    )

    metrics = {
        "product_disambiguation_accuracy": _ratio(product_correct, product_total),
        "intent_exact_match": _ratio(intent_exact, intent_rows),
        "demand_recall": _ratio(demand_recovered, demand_total),
        "multi_demand_completeness": _ratio(multi_recovered, multi_total),
        "fault_mapping_recall": _ratio(fault_recovered, fault_total),
        "routing_error_rate": _ratio(route_errors, route_total),
    }
    thresholds = {
        "product_disambiguation_accuracy": 0.95,
        "multi_demand_completeness": 0.98,
        "routing_error_rate_max_exclusive": 0.01,
    }
    passed = bool(
        metrics["product_disambiguation_accuracy"] is not None
        and metrics["product_disambiguation_accuracy"]
        >= thresholds["product_disambiguation_accuracy"]
        and metrics["multi_demand_completeness"] is not None
        and metrics["multi_demand_completeness"]
        >= thresholds["multi_demand_completeness"]
        and metrics["routing_error_rate"] is not None
        and metrics["routing_error_rate"]
        < thresholds["routing_error_rate_max_exclusive"]
    )
    return {
        "schema_version": "module3-evaluation.v1",
        "scope": "labeled_engineering_regression_not_production_gold",
        "input": str(path),
        "input_sha256": hashlib.sha256(data).hexdigest(),
        "samples": len(rows),
        "denominators": {
            "product_cases": product_total,
            "intent_rows": intent_rows,
            "expected_demands": demand_total,
            "multi_demands": multi_total,
            "expected_faults": fault_total,
            "route_decisions": route_total,
        },
        "metrics": metrics,
        "thresholds": thresholds,
        "passed": passed,
        "failures": failures,
        "limitations": [
            "This fixture validates deterministic engineering behavior only.",
            "Production accuracy requires an independently double-reviewed "
            "and adjudicated gold set.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = evaluate(args.input)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
