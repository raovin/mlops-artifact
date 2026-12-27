from __future__ import annotations

import json
from pathlib import Path


def load_replay(path: Path, cases: list[dict]) -> dict[str, dict]:
    def reject_constant(value: str) -> None:
        raise ValueError(f"Invalid JSON constant: {value}")

    try:
        recording = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
    except ValueError as exc:
        raise ValueError(f"Invalid replay JSON in {path}: {exc}") from exc
    if not isinstance(recording, dict) or not isinstance(recording.get("results"), list):
        raise ValueError(f"Expected a replay object with a results list in {path}")

    expected = {case["id"]: case["input"] for case in cases}

    runs = {}
    for result in recording["results"]:
        if not isinstance(result, dict) or not isinstance(result.get("id"), str):
            raise ValueError("Invalid replay result ID")
        case_id = result["id"]
        if case_id not in expected:
            raise ValueError(f"Unexpected replay case ID: {case_id}")
        if case_id in runs:
            raise ValueError(f"Duplicate replay case ID: {case_id}")
        if result.get("input") != expected[case_id]:
            raise ValueError(f"Replay input does not match case {case_id}")
        if not isinstance(result.get("calls"), list):
            raise ValueError(f"Invalid calls for replay case {case_id}")
        if not isinstance(result.get("answer"), str):
            raise ValueError(f"Invalid answer for replay case {case_id}")
        for key in ("tokens", "cost_microusd"):
            if type(result.get(key)) is not int or result[key] < 0:
                raise ValueError(f"Invalid {key} for replay case {case_id}")

        calls = []
        for call in result["calls"]:
            if (
                not isinstance(call, dict)
                or not isinstance(call.get("tool"), str)
                or not call["tool"].strip()
                or not isinstance(call.get("arguments"), dict)
                or type(call.get("latency_ms")) is not int
                or call["latency_ms"] < 0
            ):
                raise ValueError(f"Invalid tool call for replay case {case_id}")
            value, error = call.get("result"), call.get("error")
            if error is None:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"Invalid tool result for replay case {case_id}")
            elif not isinstance(error, str) or not error.strip() or value is not None:
                raise ValueError(f"Invalid tool error for replay case {case_id}")
            normalized = {
                "tool": call["tool"], "arguments": call["arguments"],
                "result": value, "latency_ms": call["latency_ms"],
            }
            if error is not None:
                normalized["error"] = error
            calls.append(normalized)

        runs[case_id] = {
            "calls": calls,
            "answer": result["answer"],
            "latency_ms": sum(call["latency_ms"] for call in calls),
            "tokens": result["tokens"],
            "cost_microusd": result["cost_microusd"],
        }

    missing = expected.keys() - runs.keys()
    if missing:
        raise ValueError(f"Missing replay case IDs: {', '.join(sorted(missing))}")
    return {case_id: runs[case_id] for case_id in expected}
