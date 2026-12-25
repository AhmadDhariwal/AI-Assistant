import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { ChatComponent } from './chat.component';

describe('ChatComponent', () => {
  it('renders the chat composer input and send button', async () => {
    await TestBed.configureTestingModule({
      imports: [ChatComponent],
      providers: [
        provideRouter([]),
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
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ChatComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#ai-composer-input')).not.toBeNull();
    expect(el.querySelector('#ai-send-btn')).not.toBeNull();
  });
});
