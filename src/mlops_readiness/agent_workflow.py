from __future__ import annotations

import re


# Each local tool has one required argument, a fixed duration in ms and a lookup table.
TOOLS = {
    "latest_release": ("service", 30, {"checkout": "r42", "search": "r17", "catalog": "r83"}),
    "release_status": ("release", 45, {"r42": "healthy", "r17": "degraded", "r83": "pending"}),
    "rollback_target": ("release", 60, {"r42": "r39", "r17": "r16", "r83": "r81"}),
    "release_team": ("release", 25, {"r42": "payments", "r17": "discovery", "r83": "inventory"}),
    "on_call": ("team", 55, {"payments": "Mira", "discovery": "Leo", "inventory": "Nia"}),
}
FAULTS = ("timeout", "malformed response")
TIMEOUT_MS = 120


def _tokens(text: str) -> int:
    return len(re.findall(r"\w+|[^\w\s]", text))


def format_call(step: dict) -> str:
    args = ", ".join(f"{key}={value}" for key, value in step["arguments"].items())
    return f"{step['tool']}({args})"


def run_agent(prompt: str, candidate: str, faults: dict | None = None) -> dict:
    """Run a local release assistant with only the request and tool responses."""
    if candidate not in ("standard", "regressed"):
        raise ValueError(f"Unknown candidate: {candidate}")
    calls = []
    input_tokens = _tokens(prompt)
    output_tokens = 0
    failures = {name: iter(errors) for name, errors in (faults or {}).items()}

    def attempt(tool, arguments):
        nonlocal input_tokens, output_tokens
        key, latency, records = TOOLS.get(tool, (None, 0, {}))
        value = arguments.get(key)
        step = {"tool": tool, "arguments": arguments, "result": None, "latency_ms": latency}
        if arguments.keys() != {key} or not isinstance(value, str) or value not in records:
            step["error"] = "unknown tool" if key is None else "invalid argument"
        else:
            fault = next(failures[tool], None) if tool in failures else None
            response = {} if fault == "malformed response" else records[value]
            if fault == "timeout":
                step.update(error="timeout", latency_ms=TIMEOUT_MS)
            elif not isinstance(response, str) or not response.strip():
                step["error"] = "malformed response"
            else:
                step["result"] = response
        calls.append(step)
        output_tokens += _tokens(format_call(step))
        input_tokens += _tokens(step["result"] or "unknown")
        return step

    def call(tool, **arguments):
        step = attempt(tool, arguments)
        if step.get("error") == "timeout":
            step = attempt(tool, arguments)
        return step["result"]

    request = prompt.lower()
    service = request.split()[-1].rstrip("?")
    release = call("latest_release", service=service)
    if release is None:
        answer = None
    elif "on call" in request:
        # The broken route confuses status with team, then retries with a default.
        route = "release_team" if candidate == "standard" else "release_status"
        team = call(route, release=release)
        answer = call("on_call", team=team) if team else None
        if candidate == "regressed" and calls[-1].get("error") == "invalid argument":
            answer = call("on_call", team="payments")
    elif "rollback" in request:
        answer = call("rollback_target", release=release)
    else:
        answer = call("release_status", release=release)

    answer = answer or "unavailable"
    output_tokens += _tokens(answer)
    return {
        "calls": calls,
        "answer": answer,
        "latency_ms": sum(step["latency_ms"] for step in calls),
        "tokens": input_tokens + output_tokens,
        "cost_microusd": input_tokens + 3 * output_tokens,
    }
