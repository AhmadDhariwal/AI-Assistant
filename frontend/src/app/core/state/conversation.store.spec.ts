import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../api/api-client.service';
import { SystemStatus } from '../api/api.models';
import { ConversationStore } from './conversation.store';
import { SystemStore } from './system.store';

function makeLiveStatus(overrides: Partial<SystemStatus> = {}): SystemStatus {
  return {
    stop_active: false,
    stop_generation: 0,
    active_local_executions: 0,
    unresolved_local_executions: 0,
    queued_tasks: 0,
    month_utc: '2026-12',
    ceiling_micro_usd: 27_000_000,
    monthly_budget_micro_usd: 30_000_000,
    safety_reserve_micro_usd: 3_000_000,
    settled_micro_usd: 1570,
    held_micro_usd: 0,
    available_micro_usd: 26_998_430,
    budget_status: 'ok',
    configured_providers: { mock: false, deepseek: true },
    live_chat_enabled: true,
    live_chat_profiles: [
      {
        profile_key: 'deepseek-flash',
        provider: 'deepseek',
        model: 'deepseek-chat',
        label: 'DeepSeek Flash',
        input_tokens: 8000,
        output_tokens: 2048,
        max_reservation_micro_usd: 250_000,
      },
    ],
    local_chat_enabled: false,
    local_chat_profiles: [],
    local_models: [],
    local_service: 'not_checked',
    explicit_model_selection: true,
    local_provider_requested: false,
    cloud_provider_requested: true,
    inference_busy: false,
    provider_capabilities: [],
    workspace_retrieval_enabled: true,
    public_research_configured: true,
    tavily_account: null,
    ...overrides,
  };
}

describe('ConversationStore consent & stop gating', () => {
  let store: ConversationStore;
  let system: SystemStore;
  let apiMock: Partial<ApiClientService>;

  beforeEach(() => {
    apiMock = {
      getSystemStatus: vi.fn().mockResolvedValue(makeLiveStatus()),
      emergencyStop: vi.fn().mockResolvedValue({
        stop_active: true,
        stop_generation: 1,
        cancellation_requested_count: 0,
        active_local_executions: 0,
        unresolved_local_executions: 0,
      }),
    };
    TestBed.configureTestingModule({
      providers: [{ provide: ApiClientService, useValue: apiMock }],
    });
    system = TestBed.inject(SystemStore);
    store = TestBed.inject(ConversationStore);
  });

  it('requires explicit cloud consent and resets consent when draft, history, or provider changes', async () => {
    await system.refreshStatus();
    store.setSelectedProfileKey('deepseek-flash');
    store.setDraft('Hello synthetic world');

    expect(store.requiresCloudConsent()).toBe(true);
    expect(store.canSend()).toBe(false);

    store.setCloudConsent(true);
    expect(store.canSend()).toBe(true);

    // Editing draft MUST reset consent
    store.setDraft('Hello edited world');
    expect(store.cloudConsent()).toBe(false);
    expect(store.canSend()).toBe(false);

    store.setCloudConsent(true);
    store.setIncludeHistory(false);
    expect(store.cloudConsent()).toBe(false);
  });

  it('blocks send when Emergency Stop is active', async () => {
    await system.refreshStatus();
    store.setSelectedProfileKey('deepseek-flash');
    store.setDraft('Test');
    store.setCloudConsent(true);
    expect(store.canSend()).toBe(true);

    (apiMock.getSystemStatus as ReturnType<typeof vi.fn>).mockResolvedValueOnce(
      makeLiveStatus({ stop_active: true, stop_generation: 1 }),
    );
    await system.activateEmergencyStop();
    expect(system.stopActive()).toBe(true);
    expect(store.canSend()).toBe(false);
  });

  it('awaits an in-flight createConversation inside ensureActiveConversation', async () => {
    const summary = {
      id: 'c-inflight-1',
      title: '',
      state: 'OPEN' as const,
      revision: 1,
      created_at: '2026-12-23T09:00:00Z',
      updated_at: '2026-12-23T09:00:00Z',
    };
    const detail = {
      ...summary,
      messages: [],
      active_turn: null,
    };
    let resolveCreate!: (value: typeof summary) => void;
    const createPromise = new Promise<typeof summary>((resolve) => {
      resolveCreate = resolve;
    });
    apiMock.createConversation = vi.fn().mockReturnValue(createPromise);
    apiMock.getConversation = vi.fn().mockResolvedValue(detail);
    apiMock.listConversations = vi.fn().mockResolvedValue({
      items: [summary],
      total: 1,
      limit: 50,
      offset: 0,
    });

    const firstCreate = store.createConversation('');
    const ensured = store.ensureActiveConversation();
    resolveCreate(summary);

    const [createdResult, ensuredResult] = await Promise.all([firstCreate, ensured]);
    expect(createdResult?.id).toBe('c-inflight-1');
    expect(ensuredResult?.id).toBe('c-inflight-1');
    expect(apiMock.createConversation).toHaveBeenCalledTimes(1);
  });
});
