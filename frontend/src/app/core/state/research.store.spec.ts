import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../api/api-client.service';
import { SystemStatus } from '../api/api.models';
import { ConversationStore } from './conversation.store';
import { ResearchStore } from './research.store';
import { SystemStore } from './system.store';

describe('ResearchStore consent & zero auto-synthesis', () => {
  let research: ResearchStore;
  let system: SystemStore;
  let apiMock: Record<string, ReturnType<typeof vi.fn>>;

  const baseStatus: SystemStatus = {
    stop_active: false,
    stop_generation: 0,
    active_local_executions: 0,
    unresolved_local_executions: 0,
    queued_tasks: 0,
    month_utc: '2026-12',
    ceiling_micro_usd: 27_000_000,
    monthly_budget_micro_usd: 30_000_000,
    safety_reserve_micro_usd: 3_000_000,
    settled_micro_usd: 0,
    held_micro_usd: 0,
    available_micro_usd: 27_000_000,
    budget_status: 'ok',
    configured_providers: { mock: true },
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
    explicit_model_selection: false,
    local_provider_requested: false,
    cloud_provider_requested: true,
    inference_busy: false,
    provider_capabilities: [],
    workspace_retrieval_enabled: true,
    public_research_configured: true,
    tavily_account: {
      verified: true,
      plan: 'Researcher',
      plan_usage: 3,
      plan_limit: 1000,
      remaining_credits: 997,
      paygo_usage: 0,
      paygo_limit: 0,
      free_tier_eligible: true,
      checked_at: '2026-12-21T00:00:00Z',
    },
  };

  beforeEach(() => {
    apiMock = {
      getSystemStatus: vi.fn().mockResolvedValue(baseStatus),
      authorizeResearch: vi.fn().mockResolvedValue({
        approval_ref: 'apr-1',
        binding_digest: 'a'.repeat(64),
        provider_id: 'tavily',
        query: 'PEP 695',
        allowed_domains: [],
        allowed_origins: ['https://peps.python.org'],
        max_search_requests: 1,
        max_search_credits: 1,
        max_https_requests: 2,
        max_pages_to_fetch: 1,
        monetary_micro_usd: 0,
        context_selection: 'query_only',
        expires_at: '2026-12-21T01:00:00Z',
        tavily_account: baseStatus.tavily_account,
      }),
      executeResearch: vi.fn().mockResolvedValue({
        turn_id: 't-1',
        conversation_revision: 2,
        status: 'answered',
        text: 'Found 1 source',
        provider: 'tavily',
        model: null,
        citations: [
          {
            citation_id: 'src-1',
            source_id: 's1',
            origin: 'https://peps.python.org/pep-0695/',
            trust: 'verified_public_web',
            excerpt: 'PEP 695 adds compact generic syntax.',
            preview: 'PEP 695 adds compact generic syntax.',
            content_sha256: 'b'.repeat(64),
            excerpt_sha256: 'c'.repeat(64),
            source_url: 'https://peps.python.org/pep-0695/',
            retrieved_at: '2026-12-21T00:00:00Z',
            line_start: null,
            line_end: null,
          },
        ],
        fetched_pages: [],
        skipped_urls: [],
        credits_consumed: 1,
        credits_uncertain: 0,
        search_requests_used: 1,
        https_requests_used: 2,
        aggregate_bytes_used: 25438,
        monetary_micro_usd: 0,
        evidence_id: 'ev-1',
        context_digest: 'd'.repeat(64),
        injection_signals_observed: false,
        tavily_account: baseStatus.tavily_account,
      }),
      requestSynthesisConsent: vi.fn(),
      executeSynthesis: vi.fn(),
    };

    const convMock = {
      ensureActiveConversation: vi.fn().mockResolvedValue({ id: 'c-1', revision: 1 }),
      refreshActive: vi.fn().mockResolvedValue({ id: 'c-1', revision: 2 }),
    };

    TestBed.configureTestingModule({
      providers: [
        { provide: ApiClientService, useValue: apiMock },
        { provide: ConversationStore, useValue: convMock },
      ],
    });
    system = TestBed.inject(SystemStore);
    research = TestBed.inject(ResearchStore);
  });

  it('never dispatches paid synthesis automatically after research and resets consent on selection change', async () => {
    await system.refreshStatus();
    research.setQuery('PEP 695');
    research.setOriginsText('https://peps.python.org');
    expect(research.canAuthorizeResearch()).toBe(false);

    research.setResearchConsent(true);
    expect(research.canAuthorizeResearch()).toBe(true);

    const result = await research.runPublicResearch();
    expect(result?.credits_consumed).toBe(1);
    expect(apiMock['requestSynthesisConsent']).not.toHaveBeenCalled();
    expect(apiMock['executeSynthesis']).not.toHaveBeenCalled();
    expect(research.researchConsent()).toBe(false);

    // Selecting cloud synthesis requires separate fresh consent
    research.setSynthesisProfileKey('deepseek-flash');
    expect(research.synthesisRequiresCloudConsent()).toBe(true);
    expect(research.canRunSynthesis()).toBe(false);

    research.setSynthesisConsent(true);
    expect(research.canRunSynthesis()).toBe(true);

    // Toggling citation selection MUST clear synthesis consent
    research.toggleCitation('src-1');
    expect(research.synthesisConsent()).toBe(false);
    expect(research.selectedCitations().length).toBe(0);
    expect(research.canRunSynthesis()).toBe(false);
  });
});
