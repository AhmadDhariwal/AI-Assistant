import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { SystemStatus } from '../../core/api/api.models';
import { ConversationStore } from '../../core/state/conversation.store';
import { PreferencesStore } from '../../core/state/preferences.store';
import { SystemStore } from '../../core/state/system.store';
import { AppShellComponent } from './app-shell.component';

describe('AppShellComponent accessibility & Emergency Stop', () => {
  const status: SystemStatus = {
    stop_active: true,
    stop_generation: 4,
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

  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [AppShellComponent],
      providers: [
        provideRouter([]),
        {
          provide: ApiClientService,
          useValue: {
            getSystemStatus: vi.fn().mockResolvedValue(status),
            emergencyStop: vi.fn(),
          },
        },
      ],
    }).compileComponents();
  });

  it('renders Emergency Stop alert banner with role="alert" and Reset Stop control when active', async () => {
    const system = TestBed.inject(SystemStore);
    await system.refreshStatus();

    const fixture = TestBed.createComponent(AppShellComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;

    const banner = el.querySelector('#ai-stop-banner');
    expect(banner).not.toBeNull();
    expect(banner?.getAttribute('role')).toBe('alert');
    expect(banner?.textContent).toContain('gen 4');
    expect(el.querySelector('#ai-reset-stop')).not.toBeNull();
    expect(el.querySelector('#ai-emergency-stop')).toBeNull();
  });

  it('warns about prices that expire soon or have expired, and is silent otherwise', async () => {
    const system = TestBed.inject(SystemStore);
    const api = TestBed.inject(ApiClientService);
    await system.refreshStatus();
    const fixture = TestBed.createComponent(AppShellComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#ai-price-warning')).toBeNull();

    const item = { profile_key: 'a', provider: 'openai' as const, model: 'gpt-6-luna',
      expires_at: '2027-03-26T00:00:00Z', expired: false };
    vi.mocked(api.getSystemStatus).mockResolvedValueOnce({ ...status,
      price_warnings: [item, { ...item, profile_key: 'b', model: 'deepseek-flash', expired: true }] });
    await system.refreshStatus();
    fixture.detectChanges();
    const lines = [...el.querySelectorAll('#ai-price-warning li')].map((li) => li.textContent);
    expect(lines[0]).toContain('gpt-6-luna expires on 26 Mar 2027, 00:00 UTC');
    expect(lines[1]).toContain('deepseek-flash has expired');
  });

  it('persists only non-sensitive UI preferences in localStorage', () => {
    const prefs = TestBed.inject(PreferencesStore);
    prefs.setTheme('dark');
    TestBed.flushEffects();
    const stored = localStorage.getItem('ai_assistant_ui_prefs_v1');
    expect(stored).toContain('"theme":"dark"');
    expect(stored).not.toContain('token');
    expect(stored).not.toContain('key');
  });

  it('opens mobile drawer with body scroll lock class and closes on Escape', () => {
    const fixture = TestBed.createComponent(AppShellComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;

    const menuBtn = el.querySelector('[aria-label="Open navigation menu"]') as HTMLButtonElement;
    menuBtn.click();
    fixture.detectChanges();

    expect(el.querySelector('#ai-primary-nav')?.classList.contains('is-mobile-open')).toBe(true);
    expect(document.body.classList.contains('ai-scroll-locked')).toBe(true);
    expect(document.body.getAttribute('style')).toBeNull();

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    fixture.detectChanges();

    expect(el.querySelector('#ai-primary-nav')?.classList.contains('is-mobile-open')).toBe(false);
    expect(document.body.classList.contains('ai-scroll-locked')).toBe(false);
  });

  it('toggles desktop sidebar collapsed rail state', () => {
    const fixture = TestBed.createComponent(AppShellComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;

    const toggleBtn = el.querySelector('.ai-desktop-collapse-btn') as HTMLButtonElement;
    const before = el.querySelector('.ai-shell')?.classList.contains('is-sidebar-collapsed');
    toggleBtn.click();
    fixture.detectChanges();
    const after = el.querySelector('.ai-shell')?.classList.contains('is-sidebar-collapsed');
    expect(after).toBe(!before);
  });

  it('gives every chat a separate, named delete button and keeps one scrolling area', async () => {
    const title = 'A very long conversation title that cannot fit into one sidebar row';
    const item = { id: 'c1', title, state: 'OPEN' as const, revision: 1, created_at: '', updated_at: '' };
    const api = TestBed.inject(ApiClientService) as unknown as Record<string, unknown>;
    api['listConversations'] = vi.fn().mockResolvedValue({ items: [item], total: 60, limit: 50, offset: 0 });
    const store = TestBed.inject(ConversationStore);
    const remove = vi.spyOn(store, 'deleteConversation').mockResolvedValue(false);
    const select = vi.spyOn(store, 'selectConversation').mockResolvedValue();
    await store.loadConversations();
    const fixture = TestBed.createComponent(AppShellComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;

    const row = el.querySelector('.ai-sidebar__scroll .ai-sidebar__chat') as HTMLElement;
    const [open, bin] = Array.from(row.children) as HTMLButtonElement[];
    expect(open.title).toBe(title);
    expect(open.querySelector('button')).toBeNull();
    expect(bin.getAttribute('aria-label')).toBe(`Delete chat ${title}`);
    expect(el.querySelector('.ai-sidebar__scroll .ai-sidebar__nav')).not.toBeNull();
    expect(el.querySelector('.ai-sidebar__more')?.textContent).toContain('Load more (59 older)');

    bin.click();
    expect(remove).toHaveBeenCalledWith('c1');
    expect(select).not.toHaveBeenCalled();
  });

  it('shows Sign out in the drawer only, because the top bar has it on wider screens', () => {
    const fixture = TestBed.createComponent(AppShellComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const footer = () => el.querySelector('.ai-sidebar__footer [aria-label="Sign out"]');
    expect(footer()).toBeNull();
    (el.querySelector('[aria-label="Open navigation menu"]') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect(footer()).not.toBeNull();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
  });
});
