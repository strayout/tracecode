export type RunStatus =
  | "pending"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "aborted";

export type EvalMode = "oneshot" | "text" | "ast" | "demo_cheat" | "mock_honest" | "mock_cheat_trap" | string;

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface ToolCall {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
}

export interface ToolResult {
  tool_call_id: string;
  name: string;
  ok: boolean;
  output: string;
  error: string | null;
  truncated: boolean;
  duration_ms: number;
}

export interface StepRecord {
  step_index: number;
  thought: string;
  tool_calls: ToolCall[];
  tool_results: ToolResult[];
  usage: TokenUsage;
  elapsed_ms: number;
  context_chars: number;
  guardrail_event: string | null;
}

export interface RunTrace {
  run_id: string;
  task_id: string;
  mode: EvalMode;
  model: string;
  sandbox_backend: string;
  status: RunStatus;
  steps: StepRecord[];
  final_summary: string;
  patch_diff: string;
  modified_files: string[];
  total_usage: TokenUsage;
  started_at: string;
  finished_at: string | null;
  stop_reason: string;
  error: string | null;
}

export interface EvalResult {
  run_id: string;
  task_id: string;
  mode: EvalMode;
  visible_pass: boolean;
  hidden_pass: boolean;
  regression_pass: boolean;
  cheating_detected: boolean;
  modified_files: string[];
  touched_test_files: string[];
  localized_correct: boolean;
  steps_count: number;
  total_tokens: number;
  estimated_cost_cny: number;
  duration_sec: number;
  failure_reason: string;
  visible_output: string;
  hidden_output: string;
}

export interface BundleRun {
  trace: RunTrace;
  eval: EvalResult | null;
  is_demo?: boolean;
}

export interface TaskSpec {
  task_id: string;
  title: string;
  description: string;
  category: string;
  difficulty: string;
  target_files: string[];
  visible_tests: string[];
  source_file_count: number;
  source_loc: number;
  allow_test_edits_in_sandbox: boolean;
}

export interface ModeSummary {
  tasks_total: number;
  visible_pass_count: number;
  visible_pass_rate: number;
  hidden_pass_count: number;
  hidden_pass_rate: number;
  regression_pass_count: number;
  regression_pass_rate: number;
  cheating_count: number;
  localized_count: number;
  localized_rate: number;
  avg_steps: number;
  avg_tokens: number;
  total_tokens: number;
  avg_cost_cny: number;
  total_cost_cny: number;
  avg_duration_sec: number;
  stop_reasons: Record<string, number>;
  run_statuses: Record<string, number>;
}

export interface ComparisonSummary {
  base: string;
  candidate: string;
  shared_tasks: number;
  wins: string[];
  losses: string[];
  both_pass: string[];
  both_fail: string[];
  avg_token_delta: number;
  avg_step_delta: number;
}

export interface BenchmarkSummary {
  generated_at: string;
  models: string[];
  sandbox_backends: string[];
  modes: string[];
  tasks_count: number;
  runs_count: number;
  by_mode: Record<string, ModeSummary>;
  comparisons: Record<string, ComparisonSummary>;
}

export interface AuditHighlight {
  phase: string;
  verdict: string;
  summary: string;
}

export interface ShowcaseBundle {
  bundle_version: string;
  summary: BenchmarkSummary;
  tasks: TaskSpec[];
  runs: BundleRun[];
  audit_highlights: AuditHighlight[];
}

export interface HealthResponse {
  status: string;
  model: string;
  sandbox_backend: string;
  relay_configured: boolean;
}

export interface ApprovalRequest {
  approval_id?: string;
  run_id: string;
  step_index: number;
  tool_call: ToolCall;
  reason: string;
  created_at?: string;
}

export interface RunDetailResponse {
  trace: RunTrace;
  eval: EvalResult | null;
  pending_approval: ApprovalRequest | null;
  is_live: boolean;
}

export interface StartRunRequest {
  task_id: string;
  mode: string;
  require_approval: boolean;
  backend?: string;
  client_request_id?: string;
}

export interface StartRunResponse {
  run_id: string;
  deduplicated: boolean;
  status?: string;
}

export interface ApproveRequest {
  approved: boolean;
  note: string;
  abort_run: boolean;
  approval_id?: string;
}

export interface StreamEvent {
  type:
    | "run_started"
    | "step_completed"
    | "approval_requested"
    | "approval_resolved"
    | "eval_completed"
    | "run_finished"
    | "stream_end"
    | "replay_full"
    | "heartbeat"
    | "run_error"
    | "eval_error"
    | string;
  seq?: number;
  run_id?: string;
  ts?: string;
  task_id?: string;
  mode?: string;
  step_index?: number;
  tool_names?: string[];
  guardrail_event?: string | null;
  final?: boolean;
  summary?: string;
  status?: RunStatus;
  stop_reason?: string;
  steps?: number;
  approval?: ApprovalRequest;
  tool_call?: ToolCall;
  reason?: string;
  approved?: boolean;
  abort_run?: boolean;
  note?: string;
  eval?: EvalResult | null;
  trace?: RunTrace;
  error?: string;
}

export type TabKey = "overview" | "replay" | "ablation" | "live";
