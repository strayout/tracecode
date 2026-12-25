from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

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


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    tool_call_id: str
    name: str
    ok: bool
    output: str
    error: str | None = None
    truncated: bool = False
    duration_ms: int = 0


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def add(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


class StepRecord(BaseModel):
    step_index: int
    thought: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_results: list[ToolResult] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    elapsed_ms: int = 0
    context_chars: int = 0
    guardrail_event: str | None = None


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


class RunTrace(BaseModel):
    run_id: str
    task_id: str
    mode: str = "text"
    model: str = "unknown"
    sandbox_backend: str = "unknown"
    status: RunStatus = RunStatus.PENDING
    steps: list[StepRecord] = Field(default_factory=list)
    final_summary: str = ""
    patch_diff: str = ""
    modified_files: list[str] = Field(default_factory=list)
    total_usage: TokenUsage = Field(default_factory=TokenUsage)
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
    estimated_cost_cny: float = 0.0
    duration_sec: float = 0.0
    failure_reason: str = ""
    visible_output: str = ""
    hidden_output: str = ""
