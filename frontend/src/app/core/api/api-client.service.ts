import { Injectable, inject } from '@angular/core';
import {
  ApiError,
  ApiProblem,
  ApprovalDecision,
  ApprovalStatus,
  ApprovalView,
  AuditView,
  ChatConsentRequest,
  ChatConsentResponse,
  CodingAgentsResponse,
  CodingApprovalActionRequest,
  CodingPatchApplyRequest,
  CodingPrepareRequest,
  CodingPrepareResponse,
  CodingProposalsResponse,
  CodingTaskCreateRequest,
  CodingTaskDetail,
  CodingTaskSummary,
  ConversationDeleteRequest,
  ConversationDeletionReview,
  ConversationDetail,
  ConversationRenameRequest,
  ConversationSummary,
  EnvironmentInfoResponse,
  MessageRequest,
  Page,
  ResearchAuthorizationResponse,
  ResearchAuthorizeRequest,
  ResearchExecuteRequest,
  ResearchSelectionRequest,
  ResearchSelectionResponse,
  ResearchSynthesisConsentRequest,
  ResearchSynthesisConsentResponse,
  ResearchSynthesisExecuteRequest,
  ResearchSynthesisResponse,
  ResearchTurnResponse,
  ResumeRequest,
  RetrievalTurnResponse,
  SessionResponse,
  StopRequest,
  StopResponse,
  SystemStatus,
  TaskDetail,
  TaskRequest,
  TaskStatus,
  TaskSummary,
  TavilyUsageView,
  TurnView,
  VoiceAvailability,
  VoiceCommandAction,
  VoiceView,
  WorkspaceRetrieveRequest,
} from './api.models';
import { AuthService } from '../auth/auth.service';

import { workflowQuery } from './workflows';

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH';
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  events?: boolean;
}

function keyHeader(key?: string): Record<string, string> | undefined {
  return key ? { 'Idempotency-Key': key } : undefined;
}

@Injectable({ providedIn: 'root' })
export class ApiClientService {
  private readonly auth = inject(AuthService);

  async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const response = await this.rawRequest(path, options);
    if (response.status === 204) {
      return undefined as T;
    }
    return (await response.json()) as T;
  }

  async rawRequest(path: string, options: RequestOptions = {}): Promise<Response> {
    if (!this.auth.isAllowedOrigin()) {
      throw new ApiError(
        `Open ${this.auth.getCanonicalOrigin()}/ to use the authenticated workstation.`,
        403,
        'ORIGIN_DENIED',
      );
    }

    const origin = window.location.origin;
    const url = new URL(path, origin);
    if (url.origin !== origin) {
      throw new ApiError('Cross-origin API requests are forbidden.', 403, 'ORIGIN_DENIED');
    }

    const headers = new Headers(options.headers);
    headers.set('X-Assistant-Client', 'local-chat');

    const token = this.auth.token();
    const csrf = this.auth.csrf();
    if (csrf) headers.set('X-Studio-CSRF', csrf);
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    if (options.body !== undefined) {
      headers.set('Content-Type', 'application/json');
    }

    const response = await fetch(url.toString(), {
      method: options.method ?? 'GET',
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      mode: 'same-origin',
      credentials: csrf || path.startsWith('/api/v1/account/') ? 'same-origin' : 'omit',
      cache: 'no-store',
      redirect: 'error',
      signal: options.signal,
    });

    if (!response.ok) {
      const wasPaired = token !== null;
      const problem = (await response.json().catch(() => null)) as ApiProblem | null;
      const code = problem?.error?.code ?? 'HTTP_ERROR';
      const fallbackMessage = problem?.error?.message ?? 'The request could not be completed.';
      if (response.status === 401 && (wasPaired || (csrf && csrf === this.auth.csrf()))) {
        this.auth.clearSession('Your session expired. Sign in again.');
        throw new ApiError('Your session expired. Sign in again.', 401, 'UNAUTHORIZED');
      }
      throw new ApiError(fallbackMessage, response.status, code);
    }

    return response;
  }

  // === Auth & Health ===
  health(): Promise<{ status: string }> {
    return this.request('/health');
  }

  exchangePairing(code: string): Promise<SessionResponse> {
    return this.request('/api/v1/auth/session', { method: 'POST', body: { code } });
  }

  revokeSession(): Promise<void> {
    return this.request('/api/v1/auth/session/revoke', { method: 'POST', body: {} });
  }

  // === System & Emergency Stop ===
  getSystemStatus(signal?: AbortSignal): Promise<SystemStatus> {
    return this.request('/api/v1/system/status', { signal });
  }

  emergencyStop(payload: StopRequest): Promise<StopResponse> {
    return this.request('/api/v1/system/emergency-stop', { method: 'POST', body: payload });
  }

  // === Conversations & Streaming ===
  listConversations(limit = 50, offset = 0): Promise<Page<ConversationSummary>> {
    return this.request(`/api/v1/conversations?limit=${limit}&offset=${offset}`);
  }

  createConversation(title = '', idempotencyKey?: string): Promise<ConversationSummary> {
    return this.request('/api/v1/conversations', {
      method: 'POST',
      body: { title },
      headers: keyHeader(idempotencyKey),
    });
  }

  /** Returns a short-lived, single-use approval. Nothing is deleted yet. */
  reviewConversationDeletion(id: string): Promise<ConversationDeletionReview> {
    return this.request(`/api/v1/conversations/${encodeURIComponent(id)}/deletion/review`, {
      method: 'POST',
      body: {},
    });
  }

  deleteConversation(id: string, body: ConversationDeleteRequest): Promise<void> {
    return this.request(`/api/v1/conversations/${encodeURIComponent(id)}/deletion`, {
      method: 'POST',
      body,
    });
  }

  renameConversation(id: string, body: ConversationRenameRequest): Promise<ConversationSummary> {
    return this.request(`/api/v1/conversations/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body,
    });
  }

  getEnvironmentInfo(signal?: AbortSignal): Promise<EnvironmentInfoResponse> {
    return this.request('/api/v1/system/environment', { signal });
  }

  getCodingAgents(signal?: AbortSignal): Promise<CodingAgentsResponse> {
    return this.request('/api/v1/coding/agents', { signal });
  }

  prepareCodingTask(body: CodingPrepareRequest): Promise<CodingPrepareResponse> {
    return this.request('/api/v1/coding/prepare', { method: 'POST', body });
  }

  getCodingProposals(signal?: AbortSignal): Promise<CodingProposalsResponse> {
    return this.request('/api/v1/coding/proposals', { signal });
  }

  createCodingTask(
    body: CodingTaskCreateRequest,
    workflow?: string,
    idempotencyKey?: string,
  ): Promise<CodingTaskDetail> {
    return this.request('/api/v1/coding/tasks' + workflowQuery(workflow), {
      method: 'POST',
      body,
      headers: keyHeader(idempotencyKey),
    });
  }

  listCodingTasks(signal?: AbortSignal): Promise<CodingTaskSummary[]> {
    return this.request('/api/v1/coding/tasks', { signal });
  }

  getCodingTask(taskId: string, signal?: AbortSignal): Promise<CodingTaskDetail> {
    return this.request(`/api/v1/coding/tasks/${encodeURIComponent(taskId)}`, { signal });
  }

  decideCodingExecution(
    taskId: string,
    body: CodingApprovalActionRequest,
  ): Promise<CodingTaskDetail> {
    return this.request(`/api/v1/coding/tasks/${encodeURIComponent(taskId)}/approve`, {
      method: 'POST',
      body,
    });
  }

  cancelCodingTask(taskId: string): Promise<CodingTaskDetail> {
    return this.request(`/api/v1/coding/tasks/${encodeURIComponent(taskId)}/cancel`, {
      method: 'POST',
      body: {},
    });
  }

  applyCodingPatch(taskId: string, body: CodingPatchApplyRequest): Promise<CodingTaskDetail> {
    return this.request(`/api/v1/coding/tasks/${encodeURIComponent(taskId)}/apply`, {
      method: 'POST',
      body,
    });
  }

  rollbackCodingPatch(taskId: string): Promise<CodingTaskDetail> {
    return this.request(`/api/v1/coding/tasks/${encodeURIComponent(taskId)}/rollback`, {
      method: 'POST',
      body: {},
    });
  }

  openCodingTaskStream(
    taskId: string,
    signal: AbortSignal,
    lastEventId: string | null = null,
  ): Promise<Response> {
    return this.rawRequest(`/api/v1/coding/tasks/${encodeURIComponent(taskId)}/events`, {
      headers: lastEventId === null ? undefined : { 'Last-Event-ID': lastEventId },
      signal,
      events: true,
    });
  }

  getConversation(id: string, after = 0, limit = 100): Promise<ConversationDetail> {
    const qs = after > 0 ? `?after=${encodeURIComponent(after)}&limit=${limit}` : `?limit=${limit}`;
    return this.request(`/api/v1/conversations/${encodeURIComponent(id)}${qs}`);
  }

  requestChatConsent(id: string, body: ChatConsentRequest): Promise<ChatConsentResponse> {
    return this.request(`/api/v1/conversations/${encodeURIComponent(id)}/consent`, {
      method: 'POST',
      body,
    });
  }

  sendMessage(
    id: string,
    body: MessageRequest,
    idempotencyKey: string,
    voiceLeaseId?: string | null,
  ): Promise<TurnView> {
    const headers: Record<string, string> = { 'Idempotency-Key': idempotencyKey };
    if (voiceLeaseId) {
      headers['X-Voice-Lease'] = voiceLeaseId;
    }
    return this.request(`/api/v1/conversations/${encodeURIComponent(id)}/messages`, {
      method: 'POST',
      body,
      headers,
    });
  }

  stopTurn(id: string, turnId: string): Promise<TurnView> {
    return this.request(`/api/v1/conversations/${encodeURIComponent(id)}/stop`, {
      method: 'POST',
      body: { turn_id: turnId },
    });
  }

  openTurnStream(
    eventsPath: string,
    lastEventId: string | null,
    signal: AbortSignal,
  ): Promise<Response> {
    const headers: Record<string, string> = {};
    if (lastEventId !== null) {
      headers['Last-Event-ID'] = lastEventId;
    }
    return this.rawRequest(eventsPath, { headers, signal, events: true });
  }

  // === Workspace Retrieval ===
  retrieveWorkspace(
    conversationId: string,
    body: WorkspaceRetrieveRequest,
    signal?: AbortSignal,
    idempotencyKey?: string,
  ): Promise<RetrievalTurnResponse> {
    return this.request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/retrieve`, {
      method: 'POST',
      body,
      headers: keyHeader(idempotencyKey),
      signal,
    });
  }

  // === Research & Grounded Synthesis ===
  verifyTavilyAccount(idempotencyKey?: string): Promise<TavilyUsageView> {
    return this.request('/api/v1/research/verify-account', {
      method: 'POST',
      body: {},
      headers: keyHeader(idempotencyKey),
    });
  }

  authorizeResearch(
    conversationId: string,
    body: ResearchAuthorizeRequest,
    signal?: AbortSignal,
  ): Promise<ResearchAuthorizationResponse> {
    return this.request(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/research/authorize`,
      { method: 'POST', body, signal },
    );
  }

  executeResearch(
    conversationId: string,
    body: ResearchExecuteRequest,
    signal?: AbortSignal,
    workflow?: string,
  ): Promise<ResearchTurnResponse> {
    return this.request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/research${workflowQuery(workflow)}`, {
      method: 'POST',
      body,
      signal,
    });
  }

  /** Sources the workflow would also send for this question and model. Sends nothing. */
  selectSynthesisSources(
    conversationId: string,
    body: ResearchSelectionRequest,
  ): Promise<ResearchSelectionResponse> {
    return this.request(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/research/synthesize/selection`,
      { method: 'POST', body },
    );
  }

  requestSynthesisConsent(
    conversationId: string,
    body: ResearchSynthesisConsentRequest,
    signal?: AbortSignal,
  ): Promise<ResearchSynthesisConsentResponse> {
    return this.request(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/research/synthesize/consent`,
      { method: 'POST', body, signal },
    );
  }

  executeSynthesis(
    conversationId: string,
    body: ResearchSynthesisExecuteRequest,
    signal?: AbortSignal,
    workflow?: string,
  ): Promise<ResearchSynthesisResponse> {
    return this.request(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/research/synthesize${workflowQuery(workflow)}`,
      { method: 'POST', body, signal },
    );
  }

  // === Tasks & Audit ===
  createTask(body: TaskRequest, idempotencyKey?: string): Promise<TaskSummary> {
    const headers: Record<string, string> = {};
    if (idempotencyKey) {
      headers['Idempotency-Key'] = idempotencyKey;
    }
    return this.request('/api/v1/tasks', { method: 'POST', body, headers });
  }

  listTasks(status?: TaskStatus | null, limit = 50, offset = 0): Promise<Page<TaskSummary>> {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (status) params.set('status', status);
    return this.request(`/api/v1/tasks?${params.toString()}`);
  }

  getTask(taskId: string): Promise<TaskDetail> {
    return this.request(`/api/v1/tasks/${encodeURIComponent(taskId)}`);
  }

  cancelTask(taskId: string, reason?: string): Promise<TaskDetail> {
    return this.request(`/api/v1/tasks/${encodeURIComponent(taskId)}/cancel`, {
      method: 'POST',
      body: reason ? { reason } : {},
    });
  }

  resumeTask(taskId: string, body: ResumeRequest): Promise<TaskDetail> {
    return this.request(`/api/v1/tasks/${encodeURIComponent(taskId)}/resume`, {
      method: 'POST',
      body,
    });
  }

  getTaskAudit(taskId: string, limit = 100, offset = 0): Promise<Page<AuditView>> {
    return this.request(
      `/api/v1/tasks/${encodeURIComponent(taskId)}/audit?limit=${limit}&offset=${offset}`,
    );
  }

  // === Approvals ===
  listApprovals(
    status?: ApprovalStatus | null,
    taskId?: string | null,
    limit = 50,
    offset = 0,
  ): Promise<Page<ApprovalView>> {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (status) params.set('status', status);
    if (taskId) params.set('task_id', taskId);
    return this.request(`/api/v1/approvals?${params.toString()}`);
  }

  decideApproval(approvalId: string, body: ApprovalDecision): Promise<ApprovalView> {
    return this.request(`/api/v1/approvals/${encodeURIComponent(approvalId)}/decision`, {
      method: 'POST',
      body,
    });
  }

  // === Voice ===
  getVoiceAvailability(): Promise<VoiceAvailability> {
    return this.request('/api/v1/voice');
  }

  startVoiceCapture(conversationId: string): Promise<VoiceView> {
    return this.request(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/voice/capture`,
      { method: 'POST', body: { gesture: true } },
    );
  }

  getVoiceStatus(conversationId: string, leaseId: string): Promise<VoiceView> {
    return this.request(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/voice/${encodeURIComponent(leaseId)}`,
    );
  }

  sendVoiceCommand(
    conversationId: string,
    leaseId: string,
    action: VoiceCommandAction,
  ): Promise<VoiceView> {
    return this.request(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/voice/${encodeURIComponent(leaseId)}/command`,
      { method: 'POST', body: { action } },
    );
  }

  speakTurn(conversationId: string, turnId: string): Promise<VoiceView> {
    return this.request(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/voice/speak`,
      { method: 'POST', body: { turn_id: turnId } },
    );
  }
}
