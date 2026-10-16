"""Run the frozen C01-C10 engineering demo matrix with per-scenario evidence."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = BACKEND_ROOT / "tests/fixtures/competition_demo_c01_c10.jsonl"
DEFAULT_OUTPUT = BACKEND_ROOT.parent / "var/evaluation/competition-demo"


def load_scenarios(path: Path) -> tuple[list[dict], str]:
    raw = path.read_bytes()
    scenarios = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    expected_ids = [f"C{index:02d}" for index in range(1, 11)]
    if [item.get("scenario_id") for item in scenarios] != expected_ids:
        raise ValueError("Competition demo matrix must contain ordered C01-C10 exactly once")
    for item in scenarios:
        node = item.get("pytest_node", "")
        file_name = node.split("::", 1)[0]
        if not node or not (BACKEND_ROOT / file_name).is_file():
            raise ValueError(f"{item['scenario_id']} references a missing pytest node")
        if not item.get("expected_predicates"):
            raise ValueError(f"{item['scenario_id']} has no frozen predicates")
    return scenarios, hashlib.sha256(raw).hexdigest()


def run_scenario(item: dict) -> dict:
    environment = dict(os.environ)
    command = [
        str(BACKEND_ROOT / ".venv/bin/pytest"),
        "-q",
        item["pytest_node"],
    ]
    result = subprocess.run(
        command,
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    output = "\n".join((result.stdout + "\n" + result.stderr).splitlines()[-12:])
    return {
        **item,
        "status": "passed" if result.returncode == 0 else "failed",
        "return_code": result.returncode,
        "test_output_tail": output,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--mode", choices=["prepare", "run"], default="prepare")
    args = parser.parse_args()
    scenarios, fixture_sha256 = load_scenarios(args.input)
    results = (
        [run_scenario(item) for item in scenarios]
        if args.mode == "run"
        else [{**item, "status": "not_run"} for item in scenarios]
    )
    passed = sum(item["status"] == "passed" for item in results)
    report = {
        "schema_version": "competition-demo-report.v1",
        "scope": "frozen_engineering_demo_not_production_gold",
        "mode": args.mode,
        "fixture_sha256": fixture_sha256,
        "scenarios": len(results),
        "passed": passed,
        "failed": sum(item["status"] == "failed" for item in results),
        "not_run": sum(item["status"] == "not_run" for item in results),
        "real_provider_required": [
            item["scenario_id"] for item in results if item["real_provider_required"]
        ],
        "results": results,
        "limitations": [
            "Synthetic and competition-sandbox fixtures validate engineering behavior only.",
            "C02 real visual quality still requires model mode, local evaluation images, and "
            "double-reviewed regional gold.",
            "The persistent case sandbox proves product behavior, not a production supplier SLA.",
        ],
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.mode == "run" and passed != len(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
