from copy import deepcopy

import pytest

from scripts.audit_grace_ab import OUT, audit, canonical_digest, deployed_comparison, read
from scripts.compare_grace_summary import FINAL_INSTRUCTION, STANDARD, requests
from scripts.run_grace_ab import TrialClient
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import StepRecord, TokenUsage, ToolCall


def test_historical_decision_is_metered_but_never_sent_to_live_model():
    decision = StepRecord(step_index=1, usage=TokenUsage(total_tokens=900),
                          tool_calls=[ToolCall(id="c1", name="run_tests")])
    provider = MockLLMClient([LLMResponse(text="Done", usage=TokenUsage(total_tokens=120))])
    client = TrialClient(provider, [decision])
    with pytest.raises(ValueError, match="before prefix end"):
        client.finish_text([], limit=384)
    reused = client.generate([], [])
    assert reused.usage.total_tokens == 900 and reused.tool_calls == decision.tool_calls
    assert provider.call_count == 0 and not client.calls
    client.finish_text([], limit=384)
    assert provider.call_count == 1 and client.calls[0]["usage"]["total_tokens"] == 120


def test_follow_up_matches_production_instruction_and_is_counterbalanced():
    data = read(OUT / "summary_ab.json")
    p = data["protocol"]
    assert p["prompts"] == {"standard": STANDARD, "short": FINAL_INSTRUCTION}
    assert p["output_limit"] == 384 and p["repeats"] == 2
    assert [k for k, _, _ in requests(p)] == [r["id"] for r in data["runs"]]
    assert all(r["protocol"] == canonical_digest(p) for r in data["runs"])
    for item in p["items"]:
        arms = [arm for _, i, arm in requests(p) if i == item]
        assert arms[:2] == arms[2:][::-1] and set(arms[:2]) == {"standard", "short"}


def test_grace_audit_rejects_incomplete_pairs_and_unbilled_tokens():
    data = read(OUT / "evidence.json")
    assert len(audit(data)) == 16
    missing = deepcopy(data)
    missing["runs"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        audit(missing)
    broken = deepcopy(data)
    broken["runs"][0]["usage"]["total_tokens"] -= 1
    with pytest.raises(ValueError, match="usage mismatch"):
        audit(broken)
    control = next(r for r in data["runs"] if not r["enabled"])
    control["grace_steps"] = [control["steps"]]
    with pytest.raises(ValueError, match="Control used grace"):
        audit(data)


def test_followup_requires_unchanged_patches_and_metered_finishes():
    data = read(OUT / "deployed.json")
    base = read(OUT / "protocol.json")
    deployed_comparison(data, base)
    data["runs"][0]["calls"].clear()
    with pytest.raises(ValueError, match="result drift"):
        deployed_comparison(data, base)
