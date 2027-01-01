import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { SystemStatus } from '../../core/api/api.models';
import { ConversationStore } from '../../core/state/conversation.store';
import { ResearchStore } from '../../core/state/research.store';
import { SystemStore } from '../../core/state/system.store';
import { WorkspaceComponent } from './workspace.component';

describe('WorkspaceComponent', () => {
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
    live_chat_enabled: false,
    live_chat_profiles: [],
    local_chat_enabled: false,
    local_chat_profiles: [],
    local_models: [],
    local_service: 'not_checked',
    explicit_model_selection: false,
    local_provider_requested: false,
    cloud_provider_requested: false,
    inference_busy: false,
    provider_capabilities: [],
    workspace_retrieval_enabled: true,
    public_research_configured: false,
    tavily_account: null,
  };

  beforeEach(() => {
    apiMock = {
      getSystemStatus: vi.fn().mockResolvedValue(baseStatus),
      retrieveWorkspace: vi.fn().mockResolvedValue({
        turn_id: 't-ws-1',
        conversation_revision: 2,
        status: 'answered',
        text: 'Found 1 excerpt',
        citations: [
          {
            citation_id: 'src-1',
            source_id: 's1',
            origin: 'demo-project/README.md',
            trust: 'approved_workspace',
            excerpt: 'Authentication uses owner sessions.',
            preview: 'Authentication uses owner sessions.',
            content_sha256: 'a'.repeat(64),
            excerpt_sha256: 'b'.repeat(64),
            source_url: null,
            retrieved_at: '2026-12-23T09:00:00Z',
            line_start: 1,
            line_end: 3,
          },
        ],
        evidence_id: 'ev-ws-1',
        context_digest: 'c'.repeat(64),
        injection_signals_observed: false,
      }),
    };

    const convMock = {
      ensureActiveConversation: vi.fn().mockResolvedValue({ id: 'c-1', revision: 1 }),
      refreshActive: vi.fn().mockResolvedValue({ id: 'c-1', revision: 2 }),
    };

    TestBed.configureTestingModule({
      imports: [WorkspaceComponent],
      providers: [
        provideRouter([]),
        { provide: ApiClientService, useValue: apiMock },
        { provide: ConversationStore, useValue: convMock },
      ],
    });
  });

  it('updates ResearchStore from inputs, triggers retrieval, and renders verified citations', async () => {
    const system = TestBed.inject(SystemStore);
    const research = TestBed.inject(ResearchStore);
    await system.refreshStatus();

    const fixture = TestBed.createComponent(WorkspaceComponent);
    fixture.detectChanges();
    await fixture.whenStable();
    const el: HTMLElement = fixture.nativeElement;

    const queryInput = el.querySelector('#ai-workspace-query') as HTMLInputElement;
    const subpathInput = el.querySelector('#ai-workspace-subpath') as HTMLInputElement;
    expect(queryInput.disabled).toBe(false);
    expect(subpathInput.disabled).toBe(false);

    queryInput.value = 'owner sessions';
    queryInput.dispatchEvent(new Event('input', { bubbles: true }));
    subpathInput.value = 'demo-project';
    subpathInput.dispatchEvent(new Event('input', { bubbles: true }));
    research.setWorkspaceMaxResults(2);
    fixture.detectChanges();
    await fixture.whenStable();

    expect(research.workspaceQuery()).toBe('owner sessions');
    expect(research.workspaceSubpath()).toBe('demo-project');
    expect(research.workspaceMaxResults()).toBe(2);

    const submitBtn = el.querySelector('#ai-run-workspace-btn') as HTMLButtonElement;
    expect(submitBtn.disabled).toBe(false);
    submitBtn.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    await fixture.whenStable();
    fixture.detectChanges();

    expect(apiMock['retrieveWorkspace']).toHaveBeenCalledTimes(1);
    const text = el.textContent ?? '';
    expect(text).toContain('demo-project/README.md');
    expect(text).toContain('Authentication uses owner sessions.');
    expect(text).toContain('aaaaaaaaaaaa');
    expect(text).toContain('lines 1–3');
    expect(text).toContain('$0.00');
  });
});
