from __future__ import annotations

import argparse
import json
import math
from fractions import Fraction
from itertools import combinations
from pathlib import Path

from mlops_readiness.agent_replay import load_replay
from mlops_readiness.agent_report import render_html
from mlops_readiness.agent_workflow import FAULTS, TOOLS, run_agent


DATA = Path(__file__).parents[2] / "data"
DEFAULT_CASES = DATA / "agent_cases.jsonl"
DEFAULT_BASELINE = DATA / "agent_baseline.json"


def load_cases(path: Path) -> list[dict]:
    cases = []
    ids = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        case = json.loads(line)
        if not isinstance(case, dict) or not all(
            isinstance(case.get(key), str) and case[key].strip() for key in ("id", "input", "answer")
        ):
            raise ValueError(f"Invalid agent case on line {line_number}")
        if case["id"] in ids:
            raise ValueError(f"Duplicate case id: {case['id']}")
        ids.add(case["id"])
        calls = case.get("calls")
        if not isinstance(calls, list) or not calls or not all(
            isinstance(step, dict)
            and isinstance(step.get("tool"), str)
            and step["tool"].strip()
            and isinstance(step.get("arguments"), dict)
            and step["arguments"]
            and ("error" not in step or step["error"] in FAULTS)
            for step in calls
        ) or (len(calls) == 1 and calls[0].get("error") != "malformed response"):
            raise ValueError(f"Expected a multi-step trace or an immediate malformed response for {case['id']}")
        faults = case.get("faults", {})
        if not isinstance(faults, dict) or not all(
            name in TOOLS and isinstance(errors, list) and errors and all(e in FAULTS for e in errors)
            for name, errors in faults.items()
        ):
            raise ValueError(f"Invalid tool faults for {case['id']}")
        for key in ("max_tokens", "max_cost_microusd"):
            if type(case.get(key)) is not int or case[key] < 0:
                raise ValueError(f"Invalid {key} for {case['id']}")
        cases.append(case)
    if not cases:
        raise ValueError(f"No agent cases found in {path}")
    return cases


def score_case(case: dict, run: dict) -> dict:
    expected, actual = case["calls"], run["calls"]
    checks = {
        "tools": (
            [c["tool"] for c in actual] == [c["tool"] for c in expected]
            and all(c.get("error") != "unknown tool" for c in actual)
        ),
        "arguments": (
            [c["arguments"] for c in actual] == [c["arguments"] for c in expected]
            and all(c.get("error") != "invalid argument" for c in actual)
        ),
        "outcomes": [c.get("error") for c in actual] == [c.get("error") for c in expected],
        "answer": run["answer"] == case["answer"],
        "tokens": run["tokens"] <= case["max_tokens"],
        "cost": run["cost_microusd"] <= case["max_cost_microusd"],
    }
    return {
        "id": case["id"],
        "input": case["input"],
        "expected_calls": expected,
        "expected_answer": case["answer"],
        "max_tokens": case["max_tokens"],
        "max_cost_microusd": case["max_cost_microusd"],
        **run,
        "checks": checks,
        "passed": all(checks.values()),
    }


def summarize(results: list[dict]) -> dict:
    total = len(results)
    latencies = sorted(r["latency_ms"] for r in results)
    correct = sum(all(r["checks"][k] for k in ("tools", "arguments", "outcomes", "answer")) for r in results)
    return {
        "case_ids": sorted(r["id"] for r in results),
        "accuracy": correct / total,
        "answer_accuracy": sum(r["checks"]["answer"] for r in results) / total,
        "p95_latency_ms": latencies[math.ceil(0.95 * total) - 1],
        "tokens": sum(r["tokens"] for r in results),
        "cost_microusd": sum(r["cost_microusd"] for r in results),
        "over_budget": [r["id"] for r in results if not (r["checks"]["tokens"] and r["checks"]["cost"])],
    }


def regression_gate(
    summary: dict,
    baseline: dict,
    *,
    max_accuracy_drop_pp: int = 0,
    max_latency_increase_pct: int = 0,
    max_cost_increase_pct: int = 0,
) -> dict:
    if not 0 <= max_accuracy_drop_pp <= 100 or min(max_latency_increase_pct, max_cost_increase_pct) < 0:
        raise ValueError("Accuracy tolerance must be 0 to 100 points and increases must be nonnegative")
    if not isinstance(baseline, dict) or not summary["case_ids"] or baseline.get("case_ids") != summary["case_ids"]:
        raise ValueError("Baseline and candidate must cover the same cases")
    accuracy = baseline.get("accuracy")
    if type(accuracy) not in (int, float) or not 0 <= accuracy <= 1:
        raise ValueError("Invalid baseline accuracy")
    for key in ("p95_latency_ms", "cost_microusd"):
        if type(baseline.get(key)) is not int or baseline[key] < 0:
            raise ValueError(f"Invalid baseline {key}")

    # Recover the measured fraction before subtracting points, e.g. 5/6 - 50 pp = 2/6.
    total = len(summary["case_ids"])
    correct = round(accuracy * total)
    rate = Fraction(correct, total) if correct / total == accuracy else Fraction(str(accuracy))
    limits = {
        "accuracy": max(0, float(rate - Fraction(max_accuracy_drop_pp, 100))),
        "p95_latency_ms": baseline["p95_latency_ms"] * (100 + max_latency_increase_pct) // 100,
        "cost_microusd": baseline["cost_microusd"] * (100 + max_cost_increase_pct) // 100,
    }
    failed = []
    if summary["accuracy"] < limits["accuracy"]:
        failed.append("accuracy")
    for key in ("p95_latency_ms", "cost_microusd"):
        if summary[key] > limits[key]:
            failed.append(key)
    return {
        "passed": not failed and not summary["over_budget"],
        "limits": limits,
        "deltas": {key: summary[key] - baseline[key] for key in limits},
        "failed_metrics": failed,
    }


def run_benchmark(cases_path: Path, candidate: str, replay_path: Path | None = None) -> dict:
    cases = load_cases(cases_path)
    if replay_path:
        recorded = load_replay(replay_path, cases)
        candidate = "replay"
        results = [score_case(case, recorded[case["id"]]) for case in cases]
    else:
        results = [score_case(case, run_agent(case["input"], candidate, case.get("faults"))) for case in cases]
    return {"candidate": candidate, "summary": summarize(results), "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the offline release assistant against a saved baseline.")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--candidate", choices=["standard", "regressed"], default="standard")
    source.add_argument("--replay", type=Path, help="Score recorded calls and answers without running the assistant")
    parser.add_argument("--max-accuracy-drop-pp", type=int, default=0, help="Allowed accuracy drop in percentage points")
    parser.add_argument("--max-latency-increase-pct", type=int, default=0, help="Allowed p95 latency increase in percent")
    parser.add_argument("--max-cost-increase-pct", type=int, default=0, help="Allowed total cost increase in percent")
    parser.add_argument("--output", type=Path, help="JSON path, with HTML alongside")
    args = parser.parse_args()
    if args.output is None:
        args.output = Path("reports/agent-replay.json" if args.replay else "reports/agent-eval.json")
    try:
        if args.output.suffix != ".json":
            raise ValueError("--output must end in .json")
        html_path = args.output.with_suffix(".html")
        paths = [args.baseline, args.cases, args.output, html_path]
        if args.replay:
            paths.append(args.replay)
        for a, b in combinations(paths, 2):
            if a.resolve() == b.resolve() or (a.exists() and b.exists() and a.samefile(b)):
                raise ValueError("Input and output files must be separate")
        saved = json.loads(args.baseline.read_text(encoding="utf-8"))
        if not isinstance(saved, dict) or "summary" not in saved:
            raise ValueError("Expected a baseline report with a summary")
        report = run_benchmark(args.cases, args.candidate, args.replay)
        report["baseline"] = saved["summary"]
        report["gate"] = regression_gate(
            report["summary"], report["baseline"],
            max_accuracy_drop_pp=args.max_accuracy_drop_pp,
            max_latency_increase_pct=args.max_latency_increase_pct,
            max_cost_increase_pct=args.max_cost_increase_pct,
        )
        html = render_html(report)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        html_path.write_text(html, encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(json.dumps({key: report[key] for key in ("candidate", "summary", "gate")}, indent=2))
    return 0 if report["gate"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
