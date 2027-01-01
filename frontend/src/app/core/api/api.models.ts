/**
 * Strict TypeScript contracts mirroring src/ai_assistant/api/schemas.py
 * and src/ai_assistant/api/events.py verbatim.
 */

export type ApprovalStatus =
  | 'PENDING'
  | 'APPROVED'
  | 'REJECTED'
  | 'REVOKED'
  | 'EXPIRED'
  | 'CONSUMED';

export type TaskStatus =
  | 'QUEUED'
  | 'PLANNING'
  | 'READY'
  | 'RUNNING'
  | 'AWAITING_APPROVAL'
  | 'NEEDS_USER_INPUT'
  | 'WAITING_BUDGET'
  | 'VERIFYING'
  | 'CANCEL_REQUESTED'
  | 'CANCELLED'
  | 'UNKNOWN_OUTCOME'
  | 'SUCCEEDED'
  | 'BLOCKED'
  | 'FAILED'
  | 'INTERRUPTED';

export type StepStatus =
  | 'PENDING'
  | 'READY'
  | 'RUNNING'
  | 'AWAITING_APPROVAL'
  | 'VERIFYING'
  | 'SUCCEEDED'
  | 'FAILED'
  | 'SKIPPED'
  | 'CANCELLED'
  | 'UNKNOWN_OUTCOME';

export type TurnMode = 'auto' | 'conversation' | 'action';
export type TurnState = 'PENDING' | 'RUNNING' | 'STOP_REQUESTED' | 'COMPLETED' | 'FAILED' | 'INTERRUPTED';
export type CloudProviderId = 'openai' | 'gemini' | 'deepseek';
export type LocalProviderId = 'ollama' | 'direct';
export type BudgetStatus = 'ok' | 'advisory' | 'warning' | 'exhausted' | 'disabled';

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiProblem {
  error?: {
    code?: string;
    message?: string;
    request_id?: string;
  };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(message: string, status: number, code = 'API_ERROR') {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

export interface SessionResponse {
  token: string;
  expires_at: string;
}

export interface LiveChatProfileView {
  profile_key: string;
  provider: CloudProviderId;
  model: string;
  label: string;
  input_tokens: number;
  output_tokens: number;
  max_reservation_micro_usd: number;
}

/** The last reviewed price of a model ends within 14 days, or has ended. */
export interface PriceWarning {
  profile_key: string;
  provider: CloudProviderId;
  model: string;
  expires_at: string;
  expired: boolean;
}

export interface LocalChatProfileView {
  profile_key: string;
  provider: LocalProviderId;
  model: string;
  label: string;
  quantization: string;
  input_tokens: number;
  output_tokens: number;
  context_tokens: number;
  evaluation_only?: boolean;
}

export interface LocalModelStatus {
  model: string;
  provider: LocalProviderId;
  candidate: boolean;
  state:
    | 'not_observed'
    | 'installed_unqualified'
    | 'unavailable'
    | 'ready'
    | 'fixture'
    | 'evaluation_ready';
}

export interface ProviderCapability {
  provider: string;
  model: string;
  profile_key: string;
  state: 'detected' | 'configured' | 'evaluation_only' | 'blocked' | 'commissioned';
  eligible: boolean;
  reason?: string | null;
}

export interface TavilyUsageView {
  verified: boolean;
  plan: string;
  plan_usage: number;
  plan_limit: number;
  remaining_credits: number;
  paygo_usage: number;
  paygo_limit: number;
  free_tier_eligible: boolean;
  ineligible_reason?: string | null;
  checked_at: string;
}

export interface SystemStatus {
  stop_active: boolean;
  stop_generation: number;
  active_local_executions: number;
  unresolved_local_executions: number;
  queued_tasks: number;
  month_utc: string;
  ceiling_micro_usd: number;
  monthly_budget_micro_usd: number;
  safety_reserve_micro_usd: number;
  settled_micro_usd: number;
  held_micro_usd: number;
  available_micro_usd: number;
  budget_status: BudgetStatus;
  configured_providers: Record<string, boolean>;
  live_chat_enabled: boolean;
  live_chat_profiles: LiveChatProfileView[];
  price_warnings?: PriceWarning[];
  local_chat_enabled: boolean;
  local_chat_profiles: LocalChatProfileView[];
  local_models: LocalModelStatus[];
  local_service: 'not_checked' | 'reachable' | 'unavailable';
  explicit_model_selection: boolean;
  local_provider_requested: boolean;
  cloud_provider_requested: boolean;
  inference_busy: boolean;
  provider_capabilities: ProviderCapability[];
  workspace_retrieval_enabled: boolean;
  public_research_configured: boolean;
  tavily_account: TavilyUsageView | null;
}

export interface StopResponse {
  stop_active: boolean;
  stop_generation: number;
  cancellation_requested_count: number;
  active_local_executions: number;
  unresolved_local_executions: number;
}

export type StopRequest =
  | { action: 'activate'; reason?: string | null }
  | { action: 'reset'; expected_generation: number; reason?: string | null };

export interface ConversationSummary {
  id: string;
  title: string;
  state: 'OPEN' | 'ARCHIVED';
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationDeletionReview {
  approval_id: string;
  conversation_id: string;
  title: string;
  revision: number;
  expires_at: string;
}

export interface ConversationDeleteRequest {
  approval_id: string;
  expected_revision: number;
}

export interface MessageView {
  id: string;
  sequence: number;
  role: 'user' | 'assistant' | 'status';
  content: string;
  disposition: string;
  provider: string | null;
  model: string | null;
  linked_task_id: string | null;
}

export interface TurnView {
  turn_id: string;
  user_message_id: string | null;
  state: TurnState;
  conversation_revision: number;
  linked_task_id: string | null;
  events_path: string;
}

export interface ConversationDetail extends ConversationSummary {
  messages: MessageView[];
  active_turn: TurnView | null;
}

export interface ChatConsentRequest {
  review_digest?: string;
  profile_key: string;
  text: string;
  expected_revision: number;
  confirmed: true;
  include_history: boolean;
}

export interface ChatConsentResponse {
  consent_id: string;
  profile_key: string;
  provider: CloudProviderId;
  model: string;
  conversation_revision: number;
  included_message_count: number;
  context_digest: string;
  expires_at: string;
}

export interface MessageRequest {
  text: string;
  expected_revision: number;
  mode: TurnMode;
  provider_profile?: string | null;
  consent_id?: string | null;
  consent_digest?: string | null;
  include_history?: boolean;
}

export interface CitationView {
  citation_id: string;
  source_id: string;
  origin: string;
  trust: string;
  excerpt: string;
  preview: string;
  content_sha256: string;
  excerpt_sha256: string;
  source_url: string | null;
  retrieved_at: string | null;
  line_start: number | null;
  line_end: number | null;
}

export interface FetchedPageView {
  url: string;
  final_url: string;
  origin: string;
  title: string;
  content_type: string;
  content_sha256: string;
  transferred_bytes: number;
  fetched_at: string;
}

export interface WorkspaceRetrieveRequest {
  query: string;
  expected_revision: number;
  subpath?: string | null;
  max_results: number;
}

export interface RetrievalTurnResponse {
  turn_id: string;
  conversation_revision: number;
  status: 'answered' | 'insufficient' | 'unavailable';
  text: string;
  provider: string | null;
  model: string | null;
  citations: CitationView[];
  evidence_id: string | null;
  context_digest: string | null;
  injection_signals_observed: boolean;
}

export interface ResearchAuthorizeRequest {
  query: string;
  expected_revision: number;
  allowed_domains: string[];
  allowed_origins: string[];
  max_search_results: number;
  max_pages_to_fetch: number;
  max_https_requests: number;
  confirmed: true;
}

export interface ResearchAuthorizationResponse {
  approval_ref: string;
  binding_digest: string;
  provider_id: 'tavily';
  query: string;
  allowed_domains: string[];
  allowed_origins: string[];
  max_search_requests: number;
  max_search_credits: number;
  max_https_requests: number;
  max_pages_to_fetch: number;
  monetary_micro_usd: 0;
  context_selection: string;
  expires_at: string;
  tavily_account: TavilyUsageView;
}

export interface ResearchExecuteRequest {
  approval_ref: string;
  binding_digest: string;
  query: string;
  expected_revision: number;
  allowed_domains: string[];
  allowed_origins: string[];
  max_search_results: number;
  max_pages_to_fetch: number;
}

export interface ResearchTurnResponse {
  turn_id: string;
  conversation_revision: number;
  status: 'answered' | 'insufficient' | 'unavailable' | 'cancelled';
  text: string;
  provider: string | null;
  model: string | null;
  citations: CitationView[];
  fetched_pages: FetchedPageView[];
  skipped_urls: string[];
  credits_consumed: number;
  credits_uncertain: number;
  search_requests_used: number;
  https_requests_used: number;
  aggregate_bytes_used: number;
  monetary_micro_usd: 0;
  evidence_id: string | null;
  context_digest: string | null;
  injection_signals_observed: boolean;
  tavily_account: TavilyUsageView | null;
}

export interface ResearchSelectionRequest {
  evidence_id: string;
  profile_key: string;
  question: string;
}

export interface ResearchSelectionResponse {
  citation_ids: string[];
}

export interface ResearchSynthesisConsentRequest {
  evidence_id: string;
  citation_ids: string[];
  profile_key: string;
  question: string;
  expected_revision: number;
  confirmed: true;
}

export interface ResearchSynthesisConsentResponse {
  consent_id: string;
  evidence_id: string;
  profile_key: string;
  provider: CloudProviderId;
  model: string;
  conversation_revision: number;
  citation_ids: string[];
  context_digest: string;
  synthesis_digest: string;
  estimated_wire_bytes: number;
  max_wire_bytes: number;
  max_reservation_micro_usd: number;
  expires_at: string;
}

export interface ResearchSynthesisExecuteRequest {
  evidence_id: string;
  citation_ids: string[];
  question: string;
  expected_revision: number;
  provider_profile: string;
  consent_id?: string | null;
  synthesis_digest?: string | null;
}

export interface ResearchSynthesisResponse {
  turn_id: string;
  conversation_revision: number;
  status: 'answered' | 'insufficient' | 'unavailable';
  text: string;
  provider: string | null;
  model: string | null;
  citations: CitationView[];
  context_digest: string | null;
  injection_signals_observed: boolean;
  request_id: string | null;
}

export interface TaskRequest {
  instruction: string;
  routing_profile?: string | null;
  metadata?: Record<string, string | number | boolean | null>;
}

export interface TaskSummary {
  task_id: string;
  status: TaskStatus;
  version: number;
  created_at: string;
  updated_at: string;
  error_code: string | null;
}

export interface StepSummary {
  step_id: string;
  ordinal: number;
  tool_id: string;
  status: StepStatus;
  outcome: string | null;
}

export interface InputQuestion {
  question_id: string;
  text: string;
}

export interface TaskDetail extends TaskSummary {
  steps: StepSummary[];
  pending_approval_ids: string[];
  verifier_outcome_code: string | null;
  cancellation_status: 'none' | 'requested' | 'quiesced' | 'uncertain';
  input_question: InputQuestion | null;
  usage_micro_usd: number;
}

export type ResumeRequest =
  | { action: 'answer'; expected_version: number; question_id: string; answer: string }
  | { action: 'retry'; expected_version: number }
  | {
      action: 'reconcile';
      expected_version: number;
      evidence_ref: string;
      asserted_outcome: 'effect_present' | 'effect_absent';
    };

export interface ApprovalView {
  approval_id: string;
  task_id: string;
  step_id: string;
  version: number;
  tool_id: string;
  tool_version: string;
  risk: string;
  reviewed_args: Record<string, unknown>;
  fingerprint: string;
  status: ApprovalStatus;
  expires_at: string;
}

export interface ApprovalDecision {
  decision: 'approve' | 'reject';
  fingerprint: string;
  expected_version: number;
  reason?: string | null;
}

export interface AuditView {
  sequence: number;
  timestamp: string;
  actor: string;
  event_code: string;
  step_id: string | null;
  outcome_code: string | null;
}

export type VoiceCapabilityState =
  | 'disabled_by_config'
  | 'missing_dependency'
  | 'artifacts_not_enrolled'
  | 'pending_hardware_qualification'
  | 'agent_unavailable'
  | 'ready_synthetic'
  | 'ready_qualified';

export interface VoiceAvailability {
  input_enabled: boolean;
  playback_enabled: boolean;
  input_state: VoiceCapabilityState | null;
  playback_state: VoiceCapabilityState | null;
  mode: 'disabled' | 'synthetic' | 'local';
  state: VoiceCapabilityState;
  reason: string;
  missing_dependencies: string[];
  unenrolled_artifacts: string[];
}

export interface VoiceView {
  lease_id: string;
  phase: string;
  quiesced: boolean;
  preview: string | null;
}

export type VoiceCommandAction =
  | 'finish'
  | 'cancel_capture'
  | 'cancel_transcription'
  | 'discard'
  | 'stop_speaking';

export type TurnEventType = 'text_delta' | 'progress' | 'approval_required' | 'done' | 'error';

export interface TurnEventPayload {
  text?: string;
  status?: string;
  task_id?: string;
  approval_id?: string;
}

export interface TurnEventFrame {
  id: string | null;
  event: TurnEventType;
  data: TurnEventPayload;
}

export const EVENT_STATUS_TEXT: Record<string, string> = {
  accepted: 'Message accepted.',
  started: 'Generating…',
  unavailable: 'Offline · waiting for a generator.',
  planning_complete: 'Planning complete.',
  waiting_approval: 'Approval required.',
  waiting_input: 'Task needs your input.',
  waiting_agent: 'Task is waiting.',
  verified: 'Task verified.',
  failed: 'The operation failed.',
  completed: 'Response complete.',
  stop_requested: 'Stopping generation…',
  interrupted: 'Generation stopped.',
  verifying: 'Verifying the task result.',
  cancelling: 'Task cancellation requested.',
  cancelled: 'Task cancelled.',
  uncertain: 'The task outcome is uncertain.',
  budget_exhausted: 'Monthly operational budget ceiling reached.',
  egress_denied: 'Message blocked by privacy and egress policy.',
  provider_auth_failed: 'Provider authentication failed. Check local .env credentials.',
  provider_error: 'Provider request failed. No automatic retry or fallback occurred.',
  billing_uncertain: 'Provider billing is uncertain; reservation hold retained.',
  timeout: 'Provider request timed out before completion.',
  response_redacted: 'Provider response was withheld by safety and secret checks.',
  incomplete_response: 'Provider response reached the configured safety or output limit.',
  local_unavailable: 'Local Ollama service is unavailable. No cloud fallback occurred.',
  inference_busy: 'Another model is generating. Wait or stop it before retrying.',
  local_busy: 'Local Ollama runtime is busy with another turn.',
  local_quarantined: 'Local Ollama runtime was quarantined by isolation checks.',
  local_error: 'Local Ollama inference failed. No cloud fallback occurred.',
  direct_failed: 'Direct llama.cpp worker failed. No cloud fallback occurred.',
  direct_missing: 'The selected local model is missing or has changed.',
  direct_unqualified: 'The direct worker or model is not qualified for this session.',
  direct_context_limit: 'Local context limit exceeded. Shorten the message or start a new chat.',
  direct_recovery_failed: 'Local session recovery failed. Start a new conversation.',
  direct_revoked: 'Local generation authorization expired or was revoked.',
  direct_busy: 'Local generation is busy. Wait for the active turn to finish.',
  direct_timeout: 'The direct worker timed out. No cloud fallback occurred.',
  direct_quarantined: 'Direct worker cleanup could not be verified; local runtime quarantined.',
};

export interface ModelOption {
  profile_key: string;
  provider: string;
  model: string;
  label: string;
  isCloud: boolean;
  evaluationOnly: boolean;
  maxReservationMicroUsd: number;
}

export interface ConversationRenameRequest {
  title: string;
  expected_revision: number;
}

export interface CodingAttestationView {
  eligible: boolean;
  executable_sha256: string | null;
  enforcer_sha256: string | null;
  appcontainer_profile: string;
  appcontainer_sid: string | null;
  broker_endpoint: string;
  wfp_verified: boolean;
  wfp_sublayer_weight: number | null;
  expected_sublayer_weight: number | null;
  wfp_filter_count: number;
  wfp_policy_digest: string | null;
  clear_action_right: boolean;
  external_preempting_permits: number;
  attested_at: string;
  blockers: string[];
}

export interface CodingWorkspaceView {
  workspace_id: string;
  name: string;
  file_count: number;
  has_git: boolean;
  sample_files: string[];
}

export interface CodingAgentView {
  agent_id: string;
  display_name: string;
  capability_state: 'not_installed' | 'detected_untrusted' | 'blocked' | 'available';
  detected: boolean;
  executable_name: string | null;
  executable_sha256: string | null;
  trust_verified: boolean;
  os_isolation_verified: boolean;
  execution_permitted: boolean;
  blocked_reason: string;
  install_hint: string;
  official_docs_url: string;
  estimated_download_mb: number;
  estimated_disk_mb: number;
  requires_admin: boolean;
}

export type CodingWorkflowStageStatus =
  | 'ready'
  | 'active'
  | 'completed'
  | 'blocked'
  | 'failed'
  | 'pending_commissioning';

export interface CodingWorkflowStageView {
  stage_id:
    | 'user_request'
    | 'task_proposal'
    | 'owner_approval'
    | 'isolated_execution'
    | 'independent_verification'
    | 'diff_review'
    | 'explicit_application';
  label: string;
  status: CodingWorkflowStageStatus;
  detail: string;
}

export interface CodingAgentsResponse {
  agents: CodingAgentView[];
  real_execution_permitted: boolean;
  isolation_summary: string;
  workflow_stages?: CodingWorkflowStageView[];
  attestation?: CodingAttestationView | null;
  workspaces?: CodingWorkspaceView[];
}

export interface CodingPrepareRequest {
  agent_id: string;
  goal: string;
  target_paths: string[];
  verification_profile: 'none' | 'pytest' | 'unittest';
  requested_spend_cap_micro_usd: number;
  workspace_id?: string | null;
}

/** One file read for the coding instruction. Only included files are sent. */
export interface CodingContextFileView {
  path: string;
  role: 'editable' | 'read_only';
  size_bytes: number;
  sha256: string | null;
  included: boolean;
  reason: string;
}

export interface CodingPrepareResponse {
  agent_id: string;
  display_name: string;
  execution_permitted: boolean;
  status: 'ready' | 'blocked';
  blocked_code: string | null;
  blocked_reason: string;
  normalized_target_paths: string[];
  context_files?: CodingContextFileView[];
  context_tokens?: number;
  policy_summary: Record<string, boolean | string | number>;
  budget_preview: Record<string, number>;
  approval_requirements: string[];
  proposed_changes: Record<string, unknown>[];
  verification_results: Record<string, unknown>[];
  workflow_stages?: CodingWorkflowStageView[];
}

export interface CodingProposalsResponse {
  real_execution_permitted: boolean;
  blocked_reason: string;
  proposals: Record<string, unknown>[];
  verification_results: Record<string, unknown>[];
}

export type CodingRunStatus =
  | 'awaiting_execution_approval'
  | 'running'
  | 'ready_for_review'
  | 'applied'
  | 'rolled_back'
  | 'rejected'
  | 'cancelled'
  | 'timed_out'
  | 'failed';

export interface CodingApprovalView {
  approval_id: string;
  stage: 'isolated_execution' | 'explicit_application';
  status: ApprovalStatus;
  fingerprint: string;
  expires_at: string;
  summary: Record<string, unknown>;
}

export interface CodingProgressEventView {
  timestamp: string;
  stage: string;
  message: string;
}

export interface CodingFileChangeView {
  path: string;
  kind: 'add' | 'modify' | 'delete';
  before_sha256: string | null;
  after_sha256: string | null;
  unified_diff: string;
  added_lines: number;
  removed_lines: number;
}

export interface CodingVerificationCheckView {
  label: string;
  passed: boolean;
  detail: string;
}

export interface CodingVerificationView {
  passed: boolean;
  checks: CodingVerificationCheckView[];
  failure_reasons: string[];
  unexpected_paths: string[];
  escape_detected: boolean;
  git_config_unchanged: boolean;
  test_profile: 'none' | 'pytest' | 'unittest';
  test_passed: boolean | null;
  test_exit_code: number | null;
  test_output_excerpt: string;
}

export interface CodingTelemetryView {
  duration_ms: number;
  exit_code: number | null;
  timed_out: boolean;
  cancelled: boolean;
  process_tree_quiesced: boolean;
  thread_id: string | null;
  event_count: number;
  requests_forwarded: number;
  requests_denied: number;
  incomplete_responses: number;
  input_tokens: number;
  cached_input_tokens: number;
  output_tokens: number;
  reserved_micro_usd: number;
  settled_micro_usd: number;
  uncertain_holds: number;
  simulated_provider: boolean;
}

export interface CodingTaskCreateRequest {
  agent_id: string;
  workspace_id: string;
  goal: string;
  target_paths: string[];
  verification_profile: 'none' | 'pytest' | 'unittest';
  requested_spend_cap_micro_usd: number;
}

export interface CodingApprovalActionRequest {
  approval_id: string;
  fingerprint: string;
  decision: 'approve' | 'reject';
}

export interface CodingPatchApplyRequest {
  approval_id: string;
  fingerprint: string;
  decision: 'apply' | 'reject';
}

export interface CodingTaskSummary {
  task_id: string;
  agent_id: string;
  workspace_id: string;
  workspace_name: string;
  goal: string;
  status: CodingRunStatus;
  simulated_provider: boolean;
  changed_file_count: number;
  verification_passed: boolean | null;
  settled_micro_usd: number;
  created_at: string;
  updated_at: string;
}

export interface CodingTaskDetail {
  task_id: string;
  agent_id: string;
  display_name: string;
  workspace_id: string;
  workspace_name: string;
  goal: string;
  target_paths: string[];
  context_files?: CodingContextFileView[];
  context_tokens?: number;
  verification_profile: 'none' | 'pytest' | 'unittest';
  spend_cap_micro_usd: number;
  simulated_provider: boolean;
  status: CodingRunStatus;
  created_at: string;
  updated_at: string;
  execution_approval: CodingApprovalView;
  apply_approval: CodingApprovalView | null;
  patch_digest: string | null;
  proposed_changes: CodingFileChangeView[];
  verification: CodingVerificationView | null;
  telemetry: CodingTelemetryView | null;
  summary: string;
  error_code: string | null;
  error_message: string | null;
  can_rollback: boolean;
  backup_id: string | null;
  events: CodingProgressEventView[];
  workflow_stages: CodingWorkflowStageView[];
}

export interface EnvironmentGpuView {
  name: string;
  vendor: string;
  acceleration: string;
  vram_mib: number | null;
}

export interface EnvironmentHardwareView {
  os_name: string;
  os_version: string;
  windows_build: number | null;
  supported_os: boolean;
  architecture: string;
  supported_arch: boolean;
  cpu_logical_cores: number;
  total_ram_mib: number;
  available_ram_mib: number;
  disk_drive: string;
  disk_free_mib: number;
  disk_total_mib: number;
  is_admin: boolean;
  has_discrete_gpu: boolean;
  gpus: EnvironmentGpuView[];
  installed_local_models: string[];
  optional_runtimes: Record<string, boolean>;
}

export interface EnvironmentRecommendationView {
  tier: string;
  recommended_mode: string;
  recommended_cpu_threads: number;
  recommended_memory_mib: number;
  eligible_model_classes: string[];
  notes: string[];
  commissioning_required: true;
}

export interface EnvironmentStepView {
  step_id: string;
  capability: string;
  action: string;
  description: string;
  estimated_download_mb: number;
  estimated_disk_mb: number;
  requires_admin: boolean;
}

export interface EnvironmentProvisioningView {
  selected_capabilities: string[];
  changes_required: number;
  total_download_mb: number;
  total_disk_mb: number;
  requires_admin: boolean;
  blocked_reasons: string[];
  steps: EnvironmentStepView[];
}

export interface EnvironmentInfoResponse {
  ui_frontend_configured: 'legacy' | 'angular';
  ui_frontend_active: 'legacy' | 'angular';
  angular_build_available: boolean;
  angular_fallback_active: boolean;
  hardware: EnvironmentHardwareView;
  recommendation: EnvironmentRecommendationView;
  provisioning: EnvironmentProvisioningView;
}
