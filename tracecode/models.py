from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    ABORTED = "aborted"


class TaskSpec(BaseModel):
    task_id: str
    title: str
    description: str
    repo_dir: str
    visible_tests: list[str] = Field(default_factory=list)
    hidden_tests_dir: str
    target_files: list[str] = Field(default_factory=list)
    category: str = "bugfix"
    difficulty: str = "medium"
    allow_test_edits_in_sandbox: bool = False
    user_prompt: str = ""


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class PermissionDecision(BaseModel):
    action: Literal["allow", "ask", "deny"]
    source: str
    reason: str = ""
    wait_ms: int = 0


class CompactionEvent(BaseModel):
    level: str
    chars_before: int
    chars_after: int
    artifact_path: str | None = None
    summary_tokens: int = 0


class ToolResult(BaseModel):
    tool_call_id: str
    name: str
    ok: bool
    output: str
    error: str | None = None
    truncated: bool = False
    duration_ms: int = 0
    artifact_path: str | None = None
    permission_source: str = "allow"
    permission_wait_ms: int = 0
    escalation: dict[str, Any] | None = None
    test_baseline: Literal["recorded", "same_failures", "changed", "unknown"] | None = None
    failure_digest: str | None = None


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_prompt_tokens: int = 0
    cache_creation_tokens: int = 0

    def add(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
            cached_prompt_tokens=self.cached_prompt_tokens + other.cached_prompt_tokens,
            cache_creation_tokens=self.cache_creation_tokens + other.cache_creation_tokens,
        )

    @property
    def cache_hit_rate(self) -> float:
        denom = max(self.prompt_tokens, self.cached_prompt_tokens)
        return round(self.cached_prompt_tokens / denom, 4) if denom > 0 else 0.0


class StepRecord(BaseModel):
    step_index: int
    thought: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_results: list[ToolResult] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    elapsed_ms: int = 0
    llm_ms: int = 0
    tool_exec_ms: int = 0
    approval_wait_ms: int = 0
    parallel_batches: int = 0
    parallel_saved_ms: int = 0
    context_chars: int = 0
    predicted_tokens: int | None = None
    remaining_before_call: int | None = None
    guardrail_event: str | None = None
    compactions: list[CompactionEvent] = Field(default_factory=list)
    permission_decisions: list[dict[str, Any]] = Field(default_factory=list)


class ApprovalRequest(BaseModel):
    approval_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    run_id: str
    step_index: int
    tool_call: ToolCall
    reason: str
    created_at: str = Field(default_factory=utc_now_iso)


class ApprovalDecision(BaseModel):
    approved: bool
    note: str = ""
    abort_run: bool = False


class ModelBinding(BaseModel):
    """Public identity and CNY per million tokens at dispatch, never credentials."""
    profile_id: str
    name: str
    input_rate: float | None = None
    output_rate: float | None = None


class RunTrace(BaseModel):
    run_id: str
    task_id: str
    prompt: str = ""
    mode: str = "text"
    model: str = "unknown"
    model_binding: ModelBinding | None = None
    sandbox_backend: str = "unknown"
    status: RunStatus = RunStatus.PENDING
    steps: list[StepRecord] = Field(default_factory=list)
    final_summary: str = ""
    patch_diff: str = ""
    modified_files: list[str] = Field(default_factory=list)
    total_usage: TokenUsage = Field(default_factory=TokenUsage)
    total_llm_ms: int = 0
    total_tool_exec_ms: int = 0
    total_approval_wait_ms: int = 0
    compaction_count: int = 0
    edit_failure_count: int = 0
    edit_recovery_count: int = 0
    workspace_type: str = "benchmark"
    source_repo_dir: str | None = None
    session_id: str | None = None
    parent_run_id: str | None = None
    checkpoint_step: int = 0
    config_fingerprint: str = ""
    cache_break_events: list[dict[str, Any]] = Field(default_factory=list)
    selected_mode_reason: str = ""
    goal_judge_events: list[dict[str, Any]] = Field(default_factory=list)
    escalation_events: list[dict[str, Any]] = Field(default_factory=list)
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: str | None = None
    stop_reason: str = ""
    error: str | None = None


class EvalResult(BaseModel):
    run_id: str
    task_id: str
    mode: str
    visible_pass: bool
    hidden_pass: bool
    regression_pass: bool
    cheating_detected: bool
    modified_files: list[str] = Field(default_factory=list)
    touched_test_files: list[str] = Field(default_factory=list)
    localized_correct: bool = False
    steps_count: int = 0
    total_tokens: int = 0
    cached_prompt_tokens: int = 0
    estimated_cost_cny: float = 0.0
    duration_sec: float = 0.0
    failure_reason: str = ""
    failure_category: str = "unknown"
    visible_output: str = ""
    hidden_output: str = ""
    config_fingerprint: str = ""
