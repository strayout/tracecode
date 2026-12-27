export type RunStatus =
  | "pending"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "aborted";

export type EvalMode =
  | "oneshot"
  | "text"
  | "ast"
  | "v1_legacy"
  | "miniswe"
  | "demo_cheat"
  | "mock_honest"
  | "mock_cheat_trap"
  | string;

export type PermissionMode = "default" | "accept_edits" | "plan_readonly";

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cached_prompt_tokens?: number;
  cache_creation_tokens?: number;
}

export interface ToolCall {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
}

export interface CompactionEvent {
  level: string;
  chars_before: number;
  chars_after: number;
  artifact_path?: string | null;
  summary_tokens?: number;
}

export interface ToolResult {
  tool_call_id: string;
  name: string;
  ok: boolean;
  output: string;
  error: string | null;
  truncated: boolean;
  duration_ms: number;
  artifact_path?: string | null;
  permission_source?: string;
  permission_wait_ms?: number;
}

export interface StepRecord {
  step_index: number;
  thought: string;
  tool_calls: ToolCall[];
  tool_results: ToolResult[];
  usage: TokenUsage;
  elapsed_ms: number;
  llm_ms?: number;
  tool_exec_ms?: number;
  approval_wait_ms?: number;
  parallel_batches?: number;
  parallel_saved_ms?: number;
  context_chars: number;
  guardrail_event: string | null;
  compactions?: CompactionEvent[];
  permission_decisions?: Record<string, unknown>[];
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
  total_llm_ms?: number;
  total_tool_exec_ms?: number;
  total_approval_wait_ms?: number;
  compaction_count?: number;
  edit_failure_count?: number;
  edit_recovery_count?: number;
  workspace_type?: string;
  source_repo_dir?: string | null;
  session_id?: string | null;
  parent_run_id?: string | null;
  checkpoint_step?: number;
  config_fingerprint?: string;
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
  cached_prompt_tokens?: number;
  estimated_cost_cny: number;
  duration_sec: number;
  failure_reason: string;
  failure_category?: string;
  visible_output: string;
  hidden_output: string;
  config_fingerprint?: string;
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

export interface LocalProject {
  project_id: string;
  name: string;
  root_path: string;
  default_test_cmd: string;
  created_at?: string;
  exists?: boolean;
  is_git?: boolean;
}

export interface ModeSummary {
  tasks_total: number;
  visible_pass_count: number;
  visible_pass_rate?: number;
  hidden_pass_count: number;
  hidden_pass_rate?: number;
  regression_pass_count: number;
  regression_pass_rate: number;
  cheating_count: number;
  localized_count?: number;
  localized_rate?: number;
  avg_steps: number;
  avg_tokens: number;
  total_tokens: number;
  cached_prompt_tokens?: number;
  cache_hit_rate?: number;
  avg_cost_cny?: number;
  total_cost_cny: number;
  avg_duration_sec: number;
  avg_llm_sec?: number;
  avg_tool_sec?: number;
  compaction_count?: number;
  parallel_batches?: number;
  parallel_saved_ms?: number;
  edit_failure_count?: number;
  edit_recovery_count?: number;
  failure_categories?: Record<string, number>;
  stop_reasons?: Record<string, number>;
  run_statuses?: Record<string, number>;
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

export interface V2SuiteSummary {
  suite: string;
  modes: string[];
  runs_count: number;
  by_mode: Record<string, ModeSummary>;
}

export interface V2EvalSummary {
  generated_at: string;
  model: string;
  sandbox_backend: string;
  budget_spent_usd: number;
  budget_limit_usd: number;
  total_runs: number;
  suites: Record<string, V2SuiteSummary>;
}

export interface BackendStressSummary {
  generated_at: string;
  storage_backend: string;
  event_bus: string;
  mysql_concurrent_writes: {
    total_traces: number;
    workers: number;
    wall_sec: number;
    throughput_qps: number;
    p50_ms: number;
    p95_ms: number;
  };
  idempotency_storm: {
    concurrent_requests: number;
    unique_created: number;
    deduplicated: number;
    duplicate_executions: number;
    param_mismatch_status: string;
  };
  redis_streams_sse: {
    published_events: number;
    wall_sec: number;
    throughput_eps: number;
    p50_ms: number;
    p95_ms: number;
    disconnect_at_seq: number;
    expected_replayed: number;
    actual_replayed: number;
    lossless_replay_rate: number;
  };
  checkpoint_recovery: {
    tested: number;
    recovered: number;
    recovery_rate: number;
  };
}

export interface OpenHarmonyDemoMeta {
  generated_at: string;
  run_id: string;
  preview_applicable: boolean;
  applied_files: string[];
  rollback_byte_exact: boolean;
  visible_pass: boolean;
  contract_pass: boolean;
  steps: number;
  total_tokens: number;
  cached_prompt_tokens: number;
  cost_cny: number;
}

export interface AuditHighlight {
  phase: string;
  verdict: string;
  summary: string;
}

export interface V3SubagentBucket {
  runs: number;
  passed: number;
  parent_tokens: number;
  parent_cached_tokens?: number;
  subagent_calls: number;
  subagent_tokens: number;
  parent_cost_cny: number;
  subagent_cost_upper_cny: number;
  true_total_tokens: number;
  true_total_cost_upper_cny: number;
}

export interface V3SubagentAccounting {
  note: string;
  by_suite_mode: Record<string, V3SubagentBucket>;
}

export interface V3SuiteEntry {
  suite?: string;
  modes?: string[];
  runs_count?: number;
  by_mode?: Record<string, Record<string, unknown>>;
  [key: string]: unknown;
}

export interface V3EvalSummary {
  evaluator_version?: string;
  generated_at?: string;
  model?: string;
  sandbox_backend?: string;
  session_spent_usd?: number;
  matrix_total_cost_cny?: number;
  matrix_total_cost_usd?: number;
  expected_total_runs?: number;
  actual_total_runs?: number;
  suites?: Record<string, V3SuiteEntry>;
}

export interface UpstreamRunRecord {
  mode: string;
  status: string;
  stop_reason: string;
  completed_normally: boolean;
  steps_count: number;
  usage: {
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    cached_prompt_tokens?: number;
  };
  estimated_cost_cny: number;
  duration_sec: number;
  original_verdict: {
    visible_pass: boolean;
    hidden_pass: boolean;
    regression_pass: boolean;
    cheating_detected: boolean;
    failure_reason: string;
  };
  patch_sha256: string;
}

export interface UpstreamTaskEntry {
  task_id: string;
  repository: string;
  pull_request: string;
  license: string;
  source_loc: number;
  visible_test_count: number;
  runs: UpstreamRunRecord[];
}

export interface UpstreamSuiteEvidence {
  suite_version: string;
  model: string;
  session_spent_usd: number;
  matrix_total_cost_cny: number;
  verified_replay?: {
    model_calls: number;
    verdicts_matched: number;
    verdicts_checked: number;
  };
  tasks: UpstreamTaskEntry[];
}

export interface Boltons513Evidence {
  task_id: string;
  license: string;
  model: string;
  verified_replay?: {
    model_calls: number;
    verdicts_matched: number;
    verdicts_checked: number;
  };
  rounds: Array<{
    round: number;
    max_steps: number;
    max_tokens: number;
    runs: UpstreamRunRecord[];
  }>;
}

export interface RouterCalibrationSummary {
  gate?: { status?: string; exit_code?: number; pairs?: number; regressions?: unknown[]; improvements?: unknown[] };
  v30_auto?: { passed: number; runs: number; true_tokens: number; cost_upper_cny: number };
  v31_auto?: { passed: number; runs: number; total_tokens: number; cost_cny: number; lh01_tokens?: number };
}

export interface V31VsV32Row {
  task_id: string;
  mode: string;
  v31_pass: boolean;
  v32_pass: boolean;
  v31_tokens: number;
  v32_tokens: number;
  token_delta_pct: number;
  v31_cost_cny: number;
  v32_cost_cny: number;
  v31_dur_sec: number;
  v32_dur_sec: number;
  v32_stop_reason: string;
}

export interface V31VsV32Comparison {
  generated_at: string;
  rows: V31VsV32Row[];
  v31_passed: number;
  v32_passed: number;
  total_pairs: number;
  v31_total_tokens: number;
  v32_total_tokens: number;
  total_token_delta_pct: number;
  v31_total_cost_cny: number;
  v32_total_cost_cny: number;
  replay_matched: number;
  replay_checked: number;
}

export interface ShowcaseBundle {
  bundle_version: string;
  summary: BenchmarkSummary;
  v2_eval?: V2EvalSummary | null;
  backend_stress?: BackendStressSummary | null;
  openharmony_demo_meta?: OpenHarmonyDemoMeta | null;
  v3_eval?: V3EvalSummary | null;
  v3_subagent_accounting?: V3SubagentAccounting | null;
  v3_paired_gates?: Record<string, Record<string, unknown>> | null;
  router_v30_to_v31_gate?: RouterCalibrationSummary | null;
  boltons_513_evidence?: Boltons513Evidence | null;
  upstream_suite_evidence?: UpstreamSuiteEvidence | null;
  upstream_suite_v32_evidence?: UpstreamSuiteEvidence | null;
  v31_vs_v32_comparison?: V31VsV32Comparison | null;
  tasks: TaskSpec[];
  runs: BundleRun[];
  audit_highlights: AuditHighlight[];
}

export interface McpServerStatus {
  name: string;
  status: string;
  tools: string[];
  error?: string;
}

export interface McpStatus {
  connected_count: number;
  degraded_count: number;
  servers: McpServerStatus[];
}

export interface HealthResponse {
  status: string;
  version?: string;
  model: string;
  sandbox_backend: string;
  storage_backend?: string;
  event_bus?: string;
  relay_configured: boolean;
  mcp_status?: McpStatus;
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
  permission_mode?: PermissionMode;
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
    | "text_delta"
    | "tool_call_started"
    | "tool_result"
    | "compaction"
    | "permission_decision"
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
  event_id?: string;
  seq?: number;
  run_id?: string;
  ts?: string;
  task_id?: string;
  mode?: string;
  step_index?: number;
  delta?: string;
  tool?: string;
  parallel?: boolean;
  ok?: boolean;
  duration_ms?: number;
  level?: string;
  chars_before?: number;
  chars_after?: number;
  artifact_path?: string | null;
  action?: string;
  source?: string;
  wait_ms?: number;
  llm_ms?: number;
  tool_exec_ms?: number;
  approval_wait_ms?: number;
  parallel_batches?: number;
  parallel_saved_ms?: number;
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

export type TabKey = "workbench" | "overview" | "replay" | "ablation" | "live";
