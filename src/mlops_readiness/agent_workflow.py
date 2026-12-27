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


def _tokens(text: str) -> int:
    return len(re.findall(r"\w+|[^\w\s]", text))


def format_call(step: dict) -> str:
    args = ", ".join(f"{key}={value}" for key, value in step["arguments"].items())
    return f"{step['tool']}({args})"


def run_agent(prompt: str, candidate: str) -> dict:
    """Run a local release assistant with only the request and tool responses."""
    if candidate not in ("standard", "regressed"):
        raise ValueError(f"Unknown candidate: {candidate}")
    calls = []
    input_tokens = _tokens(prompt)
    output_tokens = 0

    def call(tool, **arguments):
        nonlocal input_tokens, output_tokens
        key, latency, records = TOOLS.get(tool, (None, 0, {}))
        value = arguments.get(key)
        result = records.get(value) if arguments.keys() == {key} and isinstance(value, str) else None
        step = {"tool": tool, "arguments": arguments, "result": result, "latency_ms": latency}
        if result is None:
            step["error"] = "unknown tool" if key is None else "invalid argument"
        calls.append(step)
        output_tokens += _tokens(format_call(step))
        input_tokens += _tokens(result or "unknown")
        return result

    request = prompt.lower()
    service = request.split()[-1].rstrip("?")
    release = call("latest_release", service=service)
    if "on call" in request:
        # The broken route confuses status with team, then retries with a default.
        route = "release_team" if candidate == "standard" else "release_status"
        team = call(route, release=release)
        answer = call("on_call", team=team)
        if answer is None:
            answer = call("on_call", team="payments")
    elif "rollback" in request:
        answer = call("rollback_target", release=release)
    else:
        answer = call("release_status", release=release)

    answer = answer or "unknown"
    output_tokens += _tokens(answer)
    return {
        "calls": calls,
        "answer": answer,
        "latency_ms": sum(step["latency_ms"] for step in calls),
        "tokens": input_tokens + output_tokens,
        "cost_microusd": input_tokens + 3 * output_tokens,
    }
