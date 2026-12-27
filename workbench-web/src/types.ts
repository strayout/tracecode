export type RunStatus =
  | "pending"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "aborted";

export type WorkbenchMode = "auto" | "dynamic" | "text" | "explore" | "ast" | "mock_honest";

export interface EscalationEvent {
  step_index: number;
  from_tier: string;
  to_tier: string;
  trigger: string;
  unlocked_tools: string[];
  reason: string;
}

export type PermissionMode = "default" | "accept_edits" | "plan_readonly";

export type InspectorTab = "changes" | "files" | "checks";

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
  model_profiles?: boolean;
  dynamic_escalation?: boolean;
  service: "tracecode";
  status: string;
  version?: string;
  model: string;
  sandbox_backend: string;
  storage_backend?: string;
  event_bus?: string;
  relay_configured: boolean;
  estimated_cny_per_million?: { input: number; output: number };
  mcp_status?: McpStatus;
}

export interface LocalProject {
  project_id: string;
  name: string;
  root_path: string;
  default_test_cmd: string;
  exists?: boolean;
  is_git?: boolean;
  created_at?: string;
}

export interface ProjectTreeEntry {
  path: string;
  type: "file" | "dir";
  size_bytes?: number;
}

export interface ProjectTreeResponse {
  project_id: string;
  name: string;
  root_path: string;
  is_git: boolean;
  git_branch?: string | null;
  entries: ProjectTreeEntry[];
}

export interface ProjectFileResponse {
  path: string;
  start_line: number;
  end_line: number;
  total_lines: number;
  content: string;
}

export interface SessionSummary {
  session_id: string;
  project_id: string;
  title: string;
  latest_run_id: string;
  latest_status: RunStatus | string;
  turn_count: number;
  total_tokens: number;
  updated_at: string;
}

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
  model_binding?: { profile_id: string; name: string; input_rate: number | null; output_rate: number | null } | null;
  run_id: string;
  task_id: string;
  mode: string;
  permission_mode?: PermissionMode;
  prompt?: string;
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
  selected_mode_reason?: string;
  escalation_events?: EscalationEvent[];
  cache_break_events?: Array<Record<string, unknown>>;
  goal_judge_events?: Array<Record<string, unknown>>;
  started_at: string;
  finished_at: string | null;
  stop_reason: string;
  error: string | null;
}

export interface EvalResult {
  run_id: string;
  task_id: string;
  mode: string;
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
}

export interface RunTurn {
  trace: RunTrace;
  eval: EvalResult | null;
  /** Client-captured prompt fallback when backend trace omits it. */
  user_prompt?: string;
  /** Client-captured permission mode fallback when backend trace omits it. */
  requested_permission_mode?: PermissionMode;
}

export interface RunDetailResponse {
  trace: RunTrace;
  eval: EvalResult | null;
  pending_approval?: ApprovalRequest | null;
  is_live?: boolean;
}

export interface ApprovalRequest {
  approval_id?: string;
  run_id: string;
  step_index: number;
  tool_call: ToolCall;
  reason: string;
  created_at?: string;
}

export interface StartWorkspaceRunResponse {
  run_id: string;
  deduplicated: boolean;
  status?: string;
  session_id?: string;
}

export interface CompactResponse {
  run_id: string;
  chars_before: number;
  chars_after: number;
  level: string;
}

export interface ArtifactSummary {
  artifact_id: string;
  size_bytes?: number;
  name?: string;
}

export interface ArtifactContentResponse {
  artifact_id?: string;
  content: string;
  start_line?: number;
  end_line?: number;
  total_lines?: number;
}

export interface ApplyPreviewResponse {
  run_id: string;
  target_root: string;
  applicable: boolean;
  error?: string;
  modified_files: string[];
  created_files: string[];
  deleted_files: string[];
  applied?: boolean;
  rolled_back?: boolean;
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
  from_tier?: string;
  to_tier?: string;
  trigger?: string;
  unlocked_tools?: string[];
  tool?: string;
  tool_call_id?: string;
  arguments?: Record<string, unknown>;
  parallel?: boolean;
  ok?: boolean;
  output?: string;
  error?: string;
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
  approval_id?: string;
  reason?: string;
  approved?: boolean;
  abort_run?: boolean;
  note?: string;
  eval?: EvalResult | null;
  trace?: RunTrace;
}

export interface LiveToolActivity {
  id: string;
  step_index: number;
  name: string;
  arguments?: Record<string, unknown>;
  parallel?: boolean;
  status: "running" | "done" | "error";
  ok?: boolean;
  output?: string;
  error?: string | null;
  duration_ms?: number;
}

export interface SlashCommandDef {
  command: string;
  label: string;
  description: string;
  requiresRun?: boolean;
}
