import pytest

from scripts.audit_v341 import OUT, SUITE_DIR, check_axes, paired, read, validate_calls


def test_control_rejects_runtime_or_pricing_changes():
    old = {"protocol": read(SUITE_DIR / "protocol.json")}
    high = {"protocol": read(OUT / "budget" / "protocol.json"),
            "ground_truth": read(SUITE_DIR / "ground_truth.json")}
    prompt = read(OUT / "prompt" / "evidence.json")
    check_axes(old, high, prompt)
    prompt["protocol"]["pricing_basis"] = "discounted"
    with pytest.raises(ValueError, match="Prompt controls"):
        check_axes(old, high, prompt)
    high["protocol"]["runtime_sha256"] = "drift"
    with pytest.raises(ValueError, match="Budget comparison"):
        check_axes(old, high, prompt)


def test_each_repository_votes_once():
    def rows(a, b):
        return [{"task_id": task, "pass": i < hits} for task, hits in (("a", a), ("b", b)) for i in range(6)]
    result = paired(rows(0, 3), rows(6, 2), lambda r: r["pass"])
    assert result == {"wins": 1, "losses": 1, "ties": 0, "two_sided_p": 1.0}


def test_reference_requests_must_have_matching_excerpts():
    rows = {"a": {"tools": [["repo_map"], ["find_references"]]}}
    calls = {"a": [{"step": 1, "name": "repo_map", "ok": True}]}
    with pytest.raises(ValueError, match="excerpt"):
        validate_calls(rows, calls)
    calls["a"].append({"step": 2, "name": "find_references", "ok": False, "symbol": "f", "visible_hits": 1})
    with pytest.raises(ValueError, match="reference result"):
        validate_calls(rows, calls)
    calls["a"][-1]["visible_hits"] = 0
    validate_calls(rows, calls)
