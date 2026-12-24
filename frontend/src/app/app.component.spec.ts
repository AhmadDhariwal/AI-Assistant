import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from './core/api/api-client.service';
import { AuthService } from './core/auth/auth.service';
import { AppComponent } from './app.component';

describe('AppComponent', () => {
  it('renders the pairing gate when unauthenticated and the shell when authenticated', async () => {
    const isPaired = signal(false);
    await TestBed.configureTestingModule({
      imports: [AppComponent],
      providers: [
        provideRouter([]),
        {
          provide: AuthService,
          useValue: {
            isPaired,
            csrf: signal<string | null>(null),
            token: signal<string | null>(null),
            expiresAt: signal<string | null>(null),
            isAllowedOrigin: signal(true),
            isCanonicalOrigin: signal(true),
            lastMessage: signal(null),
            getCanonicalOrigin: () => 'http://127.0.0.1:8000',
            activate: vi.fn(),
            clearSession: vi.fn(),
          },
        },
        {
          provide: ApiClientService,
          useValue: {
            request: vi.fn().mockResolvedValue([]),
            getSystemStatus: vi.fn().mockResolvedValue({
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
            }),
            getVoiceStatus: vi.fn().mockResolvedValue({ enabled: false, state: 'disabled' }),
            listTasks: vi.fn().mockResolvedValue([]),
            listApprovals: vi.fn().mockResolvedValue([]),
            listConversations: vi.fn().mockResolvedValue([]),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(AppComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('ai-pairing-gate')).not.toBeNull();
    expect(el.querySelector('ai-app-shell')).toBeNull();

    isPaired.set(true);
    fixture.detectChanges();
    expect(el.querySelector('ai-app-shell')).not.toBeNull();
  });
});
