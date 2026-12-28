"""Closed request bodies and safe response projections."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ai_assistant.domain.lifecycle import Key, MetadataValue, Text
from ai_assistant.llm.profiles import DirectChatProfileKey, LiveChatProfileKey, LocalChatProfileKey
from ai_assistant.storage.records import StepStatus, TaskStatus, TurnMode, TurnState

WireUUID = Annotated[UUID, Field(strict=False)]
Positive = Annotated[int, Field(gt=0)]
Reason = Annotated[str, StringConstraints(max_length=512)]
ApprovalStatus = Literal["PENDING", "APPROVED", "REJECTED", "REVOKED", "EXPIRED", "CONSUMED"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Empty(Body):
    pass


class VoiceStart(Body):
    gesture: bool


class VoiceCommand(Body):
    action: Literal["finish", "cancel_capture", "cancel_transcription", "discard", "stop_speaking"]


class SpeakTurn(Body):
    turn_id: WireUUID


class VoiceView(BaseModel):
    lease_id: UUID
    phase: str
    quiesced: bool
    preview: str | None = Field(default=None, repr=False)


VoiceCapabilityState = Literal[
    "disabled_by_config",
    "missing_dependency",
    "artifacts_not_enrolled",
    "pending_hardware_qualification",
    "agent_unavailable",
    "ready_synthetic",
    "ready_qualified",
]


class VoiceAvailability(BaseModel):
    input_enabled: bool = False
    playback_enabled: bool = False
    input_state: VoiceCapabilityState | None = None
    playback_state: VoiceCapabilityState | None = None
    mode: Literal["disabled", "synthetic", "local"]
    state: VoiceCapabilityState
    reason: str
    missing_dependencies: list[str] = Field(default_factory=list)
    unenrolled_artifacts: list[str] = Field(default_factory=list)


class PairingRequest(Body):
    code: str = Field(max_length=128, repr=False)


class PairingResponse(BaseModel):
    code: str = Field(repr=False)
    expires_at: datetime


class SessionResponse(BaseModel):
    token: str = Field(repr=False)
    expires_at: datetime


class TaskRequest(Body):
    instruction: Text = Field(repr=False)
    routing_profile: Key | None = None
    metadata: dict[Key, MetadataValue] = Field(default_factory=dict, max_length=16, repr=False)


class CancelRequest(Body):
    reason: Reason | None = Field(default=None, repr=False)


class Answer(Body):
    action: Literal["answer"]
    expected_version: Positive
    question_id: WireUUID
    answer: Text = Field(repr=False)


class Retry(Body):
    action: Literal["retry"]
    expected_version: Positive


class Reconcile(Body):
    action: Literal["reconcile"]
    expected_version: Positive
    evidence_ref: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:/-]{1,200}$")]
    asserted_outcome: Literal["effect_present", "effect_absent"]


ResumeRequest = Annotated[Answer | Retry | Reconcile, Field(discriminator="action")]


class ApprovalDecision(Body):
    decision: Literal["approve", "reject"]
    fingerprint: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    expected_version: Positive
    reason: Reason | None = Field(default=None, repr=False)


class ActivateStop(Body):
    action: Literal["activate"]
    reason: Reason | None = Field(default=None, repr=False)


class ResetStop(Body):
    action: Literal["reset"]
    expected_generation: Annotated[int, Field(ge=0)]
    reason: Reason | None = Field(default=None, repr=False)


StopRequest = Annotated[ActivateStop | ResetStop, Field(discriminator="action")]


class ConversationRequest(Body):
    title: str = Field(default="", max_length=200)


class ChatReviewRequest(Body):
    profile_key: LiveChatProfileKey
    text: Text = Field(repr=False)
    expected_revision: Positive
    include_history: bool = True


class ChatConsentRequest(ChatReviewRequest):
    confirmed: Literal[True]
    review_digest: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")] | None = None


class ChatConsentReview(BaseModel):
    provider: str
    model: str
    conversation_revision: int
    context_digest: str
    max_reservation_micro_usd: int
    messages: list[dict[str, str]]


class ChatConsentResponse(BaseModel):
    consent_id: UUID
    profile_key: LiveChatProfileKey
    provider: Literal["openai", "gemini", "deepseek"]
    model: str
    conversation_revision: int
    included_message_count: int
    context_digest: str
    expires_at: datetime


class MessageRequest(Body):
    text: Text = Field(repr=False)
    expected_revision: Positive
    mode: TurnMode = "auto"
    provider_profile: LiveChatProfileKey | LocalChatProfileKey | DirectChatProfileKey | None = None
    consent_id: WireUUID | None = None
    consent_digest: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")] | None = None
    include_history: bool = True


class StopTurnRequest(Body):
    turn_id: WireUUID


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class TaskSummary(BaseModel):
    task_id: UUID
    status: TaskStatus
    version: int
    created_at: datetime
    updated_at: datetime
    error_code: str | None


class StepSummary(BaseModel):
    step_id: UUID
    ordinal: int
    tool_id: str
    status: StepStatus
    outcome: str | None


class InputQuestion(BaseModel):
    question_id: UUID
    text: str


class TaskDetail(TaskSummary):
    steps: list[StepSummary]
    pending_approval_ids: list[UUID]
    verifier_outcome_code: str | None
    cancellation_status: Literal["none", "requested", "quiesced", "uncertain"]
    input_question: InputQuestion | None
    usage_micro_usd: int


class ApprovalView(BaseModel):
    approval_id: UUID
    task_id: UUID
    step_id: UUID
    version: int
    tool_id: str
    tool_version: str
    risk: str
    reviewed_args: dict[str, object]
    fingerprint: str
    status: ApprovalStatus
    expires_at: datetime


class AuditView(BaseModel):
    sequence: int
    timestamp: datetime
    actor: str
    event_code: str
    step_id: UUID | None
    outcome_code: str | None


class LiveChatProfileView(BaseModel):
    profile_key: LiveChatProfileKey
    provider: Literal["openai", "gemini", "deepseek"]
    model: str
    label: str
    input_tokens: int
    output_tokens: int
    max_reservation_micro_usd: int


class LocalChatProfileView(BaseModel):
    profile_key: LocalChatProfileKey | DirectChatProfileKey
    provider: Literal["ollama", "direct"]
    model: str
    label: str
    quantization: str
    input_tokens: int
    output_tokens: int
    context_tokens: int
    evaluation_only: bool = False


class LocalModelStatus(BaseModel):
    model: str
    provider: Literal["direct", "ollama"] = "ollama"
    candidate: bool
    state: Literal[
        "not_observed",
        "installed_unqualified",
        "unavailable",
        "ready",
        "fixture",
        "evaluation_ready",
    ]


class ProviderCapability(BaseModel):
    provider: str
    model: str
    profile_key: str
    state: Literal["detected", "configured", "evaluation_only", "blocked", "commissioned"]
    eligible: bool
    reason: str | None = None


class TavilyUsageView(BaseModel):
    verified: bool
    plan: str
    plan_usage: int
    plan_limit: int
    remaining_credits: int
    paygo_usage: int
    paygo_limit: int
    free_tier_eligible: bool
    ineligible_reason: str | None = None
    checked_at: datetime


class CitationView(BaseModel):
    citation_id: str
    source_id: str
    origin: str
    trust: str
    excerpt: str
    preview: str = ""
    content_sha256: str
    excerpt_sha256: str = ""
    source_url: str | None = None
    retrieved_at: datetime | None = None
    line_start: int | None = None
    line_end: int | None = None


class FetchedPageView(BaseModel):
    url: str
    final_url: str
    origin: str
    title: str
    content_type: str
    content_sha256: str
    transferred_bytes: int
    fetched_at: datetime


class WorkspaceRetrieveRequest(Body):
    query: str = Field(min_length=1, max_length=512)
    expected_revision: int = Field(strict=True, ge=0)
    subpath: str | None = Field(default=None, max_length=256)
    max_results: int = Field(default=4, strict=True, ge=1, le=6)


class RetrievalTurnResponse(BaseModel):
    turn_id: UUID
    conversation_revision: int
    status: Literal["answered", "insufficient", "unavailable"]
    text: str
    provider: str | None = None
    model: str | None = None
    citations: list[CitationView] = Field(default_factory=list)
    evidence_id: UUID | None = None
    context_digest: str | None = None
    injection_signals_observed: bool = False


class ResearchAuthorizeRequest(Body):
    query: str = Field(min_length=1, max_length=256)
    expected_revision: int = Field(strict=True, ge=0)
    allowed_domains: list[str] = Field(default_factory=list, max_length=8)
    allowed_origins: list[str] = Field(min_length=1, max_length=8)
    max_search_results: int = Field(default=3, strict=True, ge=1, le=5)
    max_pages_to_fetch: int = Field(default=1, strict=True, ge=0, le=2)
    max_https_requests: int = Field(default=2, strict=True, ge=0, le=3)
    confirmed: Literal[True]


class ResearchAuthorizationResponse(BaseModel):
    approval_ref: UUID
    binding_digest: str
    provider_id: Literal["tavily"] = "tavily"
    query: str
    allowed_domains: list[str]
    allowed_origins: list[str]
    max_search_requests: int
    max_search_credits: int
    max_https_requests: int
    max_pages_to_fetch: int
    monetary_micro_usd: Literal[0] = 0
    context_selection: str
    expires_at: datetime
    tavily_account: TavilyUsageView


class ResearchExecuteRequest(Body):
    approval_ref: WireUUID
    binding_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    query: str = Field(min_length=1, max_length=256)
    expected_revision: int = Field(strict=True, ge=0)
    allowed_domains: list[str] = Field(default_factory=list, max_length=8)
    allowed_origins: list[str] = Field(min_length=1, max_length=8)
    max_search_results: int = Field(default=3, strict=True, ge=1, le=5)
    max_pages_to_fetch: int = Field(default=1, strict=True, ge=0, le=2)


class ResearchTurnResponse(BaseModel):
    turn_id: UUID
    conversation_revision: int
    status: Literal["answered", "insufficient", "unavailable", "cancelled"]
    text: str
    provider: str | None = None
    model: str | None = None
    citations: list[CitationView] = Field(default_factory=list)
    fetched_pages: list[FetchedPageView] = Field(default_factory=list)
    skipped_urls: list[str] = Field(default_factory=list)
    credits_consumed: int
    credits_uncertain: int
    search_requests_used: int
    https_requests_used: int
    aggregate_bytes_used: int
    monetary_micro_usd: Literal[0] = 0
    evidence_id: UUID | None = None
    context_digest: str | None = None
    injection_signals_observed: bool = False
    tavily_account: TavilyUsageView | None = None


class ResearchSelectionRequest(Body):
    evidence_id: WireUUID
    profile_key: LiveChatProfileKey | LocalChatProfileKey | DirectChatProfileKey | Literal["mock"]
    question: str = Field(min_length=1, max_length=512, repr=False)


class ResearchSelectionResponse(BaseModel):
    citation_ids: list[str]  # Empty when no source fits this model.


class ResearchSynthesisConsentRequest(Body):
    evidence_id: WireUUID
    citation_ids: list[str] = Field(min_length=1, max_length=12)
    profile_key: LiveChatProfileKey
    question: str = Field(min_length=1, max_length=512, repr=False)
    expected_revision: Positive
    confirmed: Literal[True]


class ResearchSynthesisConsentResponse(BaseModel):
    consent_id: UUID
    evidence_id: UUID
    profile_key: LiveChatProfileKey
    provider: Literal["openai", "gemini", "deepseek"]
    model: str
    conversation_revision: int
    citation_ids: list[str]
    context_digest: str
    synthesis_digest: str
    estimated_wire_bytes: int
    max_wire_bytes: int
    max_reservation_micro_usd: int
    expires_at: datetime


class ResearchSynthesisExecuteRequest(Body):
    evidence_id: WireUUID
    citation_ids: list[str] = Field(min_length=1, max_length=12)
    question: str = Field(min_length=1, max_length=512, repr=False)
    expected_revision: Positive
    provider_profile: (
        LiveChatProfileKey | LocalChatProfileKey | DirectChatProfileKey | Literal["mock"]
    )
    consent_id: WireUUID | None = None
    synthesis_digest: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")] | None = None


class ResearchSynthesisResponse(BaseModel):
    turn_id: UUID
    conversation_revision: int
    status: Literal["answered", "insufficient", "unavailable"]
    text: str
    provider: str | None = None
    model: str | None = None
    citations: list[CitationView] = Field(default_factory=list)
    context_digest: str | None = None
    injection_signals_observed: bool = False
    request_id: str | None = None


class PriceWarning(BaseModel):
    """The last reviewed price of a model ends within 14 days, or has ended."""

    profile_key: LiveChatProfileKey
    provider: Literal["openai", "gemini", "deepseek"]
    model: str
    expires_at: datetime
    expired: bool


class SystemStatus(BaseModel):
    stop_active: bool
    stop_generation: int
    active_local_executions: int
    unresolved_local_executions: int
    queued_tasks: int
    month_utc: str
    ceiling_micro_usd: int = 27_000_000
    monthly_budget_micro_usd: int = 30_000_000
    safety_reserve_micro_usd: int = 3_000_000
    settled_micro_usd: int
    held_micro_usd: int
    available_micro_usd: int
    budget_status: Literal["ok", "advisory", "warning", "exhausted", "disabled"]
    configured_providers: dict[str, bool]
    live_chat_enabled: bool = False
    live_chat_profiles: list[LiveChatProfileView] = Field(default_factory=list)
    price_warnings: list[PriceWarning] = Field(default_factory=list)
    local_chat_enabled: bool = False
    local_chat_profiles: list[LocalChatProfileView] = Field(default_factory=list)
    local_models: list[LocalModelStatus] = Field(default_factory=list)
    local_service: Literal["not_checked", "reachable", "unavailable"] = "not_checked"
    explicit_model_selection: bool = False
    local_provider_requested: bool = False
    cloud_provider_requested: bool = False
    inference_busy: bool = False
    provider_capabilities: list[ProviderCapability] = Field(default_factory=list)
    workspace_retrieval_enabled: bool = True
    public_research_configured: bool = False
    tavily_account: TavilyUsageView | None = None


class StopResponse(BaseModel):
    stop_active: bool
    stop_generation: int
    cancellation_requested_count: int
    active_local_executions: int
    unresolved_local_executions: int


class ConversationSummary(BaseModel):
    id: UUID
    title: str
    state: Literal["OPEN", "ARCHIVED"]
    revision: int
    created_at: datetime
    updated_at: datetime


class MessageView(BaseModel):
    id: UUID
    sequence: int
    role: Literal["user", "assistant", "status"]
    content: str
    disposition: str
    provider: str | None
    model: str | None
    linked_task_id: UUID | None


class TurnView(BaseModel):
    turn_id: UUID
    user_message_id: UUID | None
    state: TurnState
    conversation_revision: int
    linked_task_id: UUID | None
    events_path: str


class ConversationDetail(ConversationSummary):
    messages: list[MessageView]
    active_turn: TurnView | None


class ConversationRenameRequest(Body):
    title: str = Field(min_length=1, max_length=120, repr=False)
    expected_revision: Positive


class ConversationDeletionReview(BaseModel):
    """A short-lived, single-use approval for one chat at one revision."""

    approval_id: UUID
    conversation_id: UUID
    title: str
    revision: int
    expires_at: datetime


class ConversationDeleteRequest(Body):
    approval_id: WireUUID
    expected_revision: Positive


class CodingAttestationView(BaseModel):
    eligible: bool = False
    executable_sha256: str | None = None
    enforcer_sha256: str | None = None
    appcontainer_profile: str
    appcontainer_sid: str | None = None
    broker_endpoint: str
    wfp_verified: bool = False
    wfp_sublayer_weight: int | None = None
    expected_sublayer_weight: int | None = None
    wfp_filter_count: int = 0
    wfp_policy_digest: str | None = None
    clear_action_right: bool = False
    external_preempting_permits: int = 0
    attested_at: str
    blockers: list[str] = Field(default_factory=list)


class CodingWorkspaceView(BaseModel):
    workspace_id: str
    name: str
    file_count: int
    has_git: bool = False
    sample_files: list[str] = Field(default_factory=list)


class CodingAgentView(BaseModel):
    agent_id: str
    display_name: str
    capability_state: Literal["not_installed", "detected_untrusted", "blocked", "available"]
    detected: bool
    executable_name: str | None = None
    executable_sha256: str | None = None
    trust_verified: bool = False
    os_isolation_verified: bool = False
    execution_permitted: bool = False
    blocked_reason: str
    install_hint: str
    official_docs_url: str
    estimated_download_mb: int
    estimated_disk_mb: int
    requires_admin: bool = False


class CodingWorkflowStageView(BaseModel):
    stage_id: Literal[
        "user_request",
        "task_proposal",
        "owner_approval",
        "isolated_execution",
        "independent_verification",
        "diff_review",
        "explicit_application",
    ]
    label: str
    status: Literal["ready", "active", "completed", "blocked", "failed", "pending_commissioning"]
    detail: str


class CodingAgentsResponse(BaseModel):
    agents: list[CodingAgentView]
    real_execution_permitted: bool = False
    isolation_summary: str
    workflow_stages: list[CodingWorkflowStageView] = Field(default_factory=list)
    attestation: CodingAttestationView | None = None
    workspaces: list[CodingWorkspaceView] = Field(default_factory=list)


class CodingPrepareRequest(Body):
    agent_id: str = Field(min_length=1, max_length=64)
    goal: str = Field(min_length=1, max_length=2000, repr=False)
    target_paths: list[str] = Field(min_length=1, max_length=16)
    verification_profile: Literal["none", "pytest", "unittest"] = "unittest"
    requested_spend_cap_micro_usd: int = Field(default=50_000, strict=True, ge=1, le=50_000)
    workspace_id: str | None = Field(default=None, min_length=8, max_length=64)


class CodingContextFileView(BaseModel):
    """One file read for the coding instruction. Only included files are sent."""

    path: str
    role: Literal["editable", "read_only"]
    size_bytes: int
    sha256: str | None = None
    included: bool = True
    reason: str = ""


class CodingPrepareResponse(BaseModel):
    agent_id: str
    display_name: str
    execution_permitted: bool = False
    status: Literal["ready", "blocked"] = "blocked"
    blocked_code: str | None = None
    blocked_reason: str
    normalized_target_paths: list[str]
    context_files: list[CodingContextFileView] = Field(default_factory=list)
    context_tokens: int = 0
    policy_summary: dict[str, bool | str | int]
    budget_preview: dict[str, int]
    approval_requirements: list[str]
    proposed_changes: list[dict[str, object]] = Field(default_factory=list)
    verification_results: list[dict[str, object]] = Field(default_factory=list)
    workflow_stages: list[CodingWorkflowStageView] = Field(default_factory=list)


class CodingProposalsResponse(BaseModel):
    real_execution_permitted: bool = False
    blocked_reason: str
    proposals: list[dict[str, object]] = Field(default_factory=list)
    verification_results: list[dict[str, object]] = Field(default_factory=list)


class CodingApprovalView(BaseModel):
    approval_id: str
    stage: Literal["isolated_execution", "explicit_application"]
    status: Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED", "REVOKED", "CONSUMED"]
    fingerprint: str
    expires_at: str
    summary: dict[str, object] = Field(default_factory=dict)


class CodingProgressEventView(BaseModel):
    timestamp: str
    stage: str
    message: str


class CodingFileChangeView(BaseModel):
    path: str
    kind: Literal["add", "modify", "delete"]
    before_sha256: str | None = None
    after_sha256: str | None = None
    unified_diff: str
    added_lines: int
    removed_lines: int


class CodingVerificationCheckView(BaseModel):
    label: str
    passed: bool
    detail: str


class CodingVerificationView(BaseModel):
    passed: bool
    checks: list[CodingVerificationCheckView] = Field(default_factory=list)
    failure_reasons: list[str] = Field(default_factory=list)
    unexpected_paths: list[str] = Field(default_factory=list)
    escape_detected: bool = False
    git_config_unchanged: bool = False
    test_profile: Literal["none", "pytest", "unittest"] = "unittest"
    test_passed: bool | None = None
    test_exit_code: int | None = None
    test_output_excerpt: str = ""


class CodingTelemetryView(BaseModel):
    duration_ms: int = 0
    exit_code: int | None = None
    timed_out: bool = False
    cancelled: bool = False
    process_tree_quiesced: bool = False
    thread_id: str | None = None
    event_count: int = 0
    requests_forwarded: int = 0
    requests_denied: int = 0
    incomplete_responses: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reserved_micro_usd: int = 0
    settled_micro_usd: int = 0
    uncertain_holds: int = 0
    simulated_provider: bool = False


class CodingTaskCreateRequest(Body):
    agent_id: str = Field(min_length=1, max_length=64)
    workspace_id: str = Field(min_length=8, max_length=64)
    goal: str = Field(min_length=1, max_length=2000, repr=False)
    target_paths: list[str] = Field(min_length=1, max_length=16)
    verification_profile: Literal["none", "pytest", "unittest"] = "unittest"
    requested_spend_cap_micro_usd: int = Field(default=50_000, strict=True, ge=1, le=50_000)


class CodingApprovalActionRequest(Body):
    approval_id: WireUUID
    fingerprint: str = Field(min_length=64, max_length=64)
    decision: Literal["approve", "reject"]


class CodingPatchApplyRequest(Body):
    approval_id: WireUUID
    fingerprint: str = Field(min_length=64, max_length=64)
    decision: Literal["apply", "reject"]


class CodingTaskSummary(BaseModel):
    task_id: str
    agent_id: str
    workspace_id: str
    workspace_name: str
    goal: str
    status: Literal[
        "awaiting_execution_approval",
        "running",
        "ready_for_review",
        "interrupted",
        "applied",
        "rolled_back",
        "rejected",
        "cancelled",
        "timed_out",
        "failed",
    ]
    simulated_provider: bool = False
    changed_file_count: int = 0
    verification_passed: bool | None = None
    settled_micro_usd: int = 0
    created_at: str
    updated_at: str


class CodingTaskDetail(BaseModel):
    task_id: str
    agent_id: str
    display_name: str
    workspace_id: str
    workspace_name: str
    goal: str
    target_paths: list[str] = Field(default_factory=list)
    context_files: list[CodingContextFileView] = Field(default_factory=list)
    context_tokens: int = 0
    verification_profile: Literal["none", "pytest", "unittest"] = "unittest"
    spend_cap_micro_usd: int = 50_000
    simulated_provider: bool = False
    status: Literal[
        "awaiting_execution_approval",
        "running",
        "ready_for_review",
        "interrupted",
        "applied",
        "rolled_back",
        "rejected",
        "cancelled",
        "timed_out",
        "failed",
    ]
    created_at: str
    updated_at: str
    execution_approval: CodingApprovalView
    apply_approval: CodingApprovalView | None = None
    patch_digest: str | None = None
    proposed_changes: list[CodingFileChangeView] = Field(default_factory=list)
    verification: CodingVerificationView | None = None
    telemetry: CodingTelemetryView | None = None
    summary: str = ""
    error_code: str | None = None
    error_message: str | None = None
    can_rollback: bool = False
    backup_id: str | None = None
    events: list[CodingProgressEventView] = Field(default_factory=list)
    workflow_stages: list[CodingWorkflowStageView] = Field(default_factory=list)


class EnvironmentGpuView(BaseModel):
    name: str
    vendor: str
    acceleration: str
    vram_mib: int | None = None


class EnvironmentHardwareView(BaseModel):
    os_name: str
    os_version: str
    windows_build: int | None = None
    supported_os: bool
    architecture: str
    supported_arch: bool
    cpu_logical_cores: int
    total_ram_mib: int
    available_ram_mib: int
    disk_drive: str
    disk_free_mib: int
    disk_total_mib: int
    is_admin: bool
    has_discrete_gpu: bool
    gpus: list[EnvironmentGpuView] = Field(default_factory=list)
    installed_local_models: list[str] = Field(default_factory=list)
    optional_runtimes: dict[str, bool] = Field(default_factory=dict)


class EnvironmentRecommendationView(BaseModel):
    tier: str
    recommended_mode: str
    recommended_cpu_threads: int
    recommended_memory_mib: int
    eligible_model_classes: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    commissioning_required: Literal[True] = True


class EnvironmentStepView(BaseModel):
    step_id: str
    capability: str
    action: str
    description: str
    estimated_download_mb: int
    estimated_disk_mb: int
    requires_admin: bool = False


class EnvironmentProvisioningView(BaseModel):
    selected_capabilities: list[str]
    changes_required: int
    total_download_mb: int
    total_disk_mb: int
    requires_admin: bool
    blocked_reasons: list[str] = Field(default_factory=list)
    steps: list[EnvironmentStepView] = Field(default_factory=list)


class EnvironmentInfoResponse(BaseModel):
    ui_frontend_configured: Literal["legacy", "angular"]
    ui_frontend_active: Literal["legacy", "angular"]
    angular_build_available: bool
    angular_fallback_active: bool
    hardware: EnvironmentHardwareView
    recommendation: EnvironmentRecommendationView
    provisioning: EnvironmentProvisioningView
