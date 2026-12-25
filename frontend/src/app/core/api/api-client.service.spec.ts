import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from './api-client.service';
import { ApiError } from './api.models';
import { AuthService } from '../auth/auth.service';

describe('ApiClientService', () => {
  let api: ApiClientService;
  let auth: AuthService;
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    TestBed.configureTestingModule({});
    api = TestBed.inject(ApiClientService);
    auth = TestBed.inject(AuthService);
    vi.spyOn(auth, 'isAllowedOrigin').mockReturnValue(true);
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it('sends X-Assistant-Client and Bearer Authorization headers with no-store', async () => {
    auth.setSession('tok-abc', '2026-12-22T00:00:00Z');
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: 'ok' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    globalThis.fetch = fetchSpy;

    const res = await api.health();
    expect(res).toEqual({ status: 'ok' });
    const [, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    const headers = init.headers as Headers;
    expect(headers.get('X-Assistant-Client')).toBe('local-chat');
    expect(headers.get('Authorization')).toBe('Bearer tok-abc');
    expect(init.cache).toBe('no-store');
    expect(init.credentials).toBe('omit');
  });

  it('auto-unpairs session on 401 when previously paired', async () => {
    auth.setSession('tok-expired', '2026-12-22T00:00:00Z');
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ error: { code: 'UNAUTHORIZED', message: 'Expired' } }), {
        status: 401,
      }),
    );

    await expect(api.getSystemStatus()).rejects.toBeInstanceOf(ApiError);
    expect(auth.isPaired()).toBe(false);
    expect(auth.lastMessage()).toContain('expired');
  });

  it('calls P3-UI-02 rename, coding discovery/prepare/proposals, and environment endpoints', async () => {
    auth.setSession('tok-p3', '2026-12-22T00:00:00Z');
    const fetchSpy = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    globalThis.fetch = fetchSpy;

    await api.renameConversation('chat-1', { title: 'Updated', expected_revision: 2 });
    await api.getCodingAgents();
    await api.prepareCodingTask({
      agent_id: 'codex',
      goal: 'Fix rounding',
      target_paths: ['pricing_calc.py'],
      verification_profile: 'unittest',
      requested_spend_cap_micro_usd: 50_000,
    });
    await api.getCodingProposals();
    await api.getEnvironmentInfo();

    expect(fetchSpy).toHaveBeenCalledTimes(5);
    const calls = fetchSpy.mock.calls.map(([url, init]) => ({
      path: new URL(String(url)).pathname,
      method: (init as RequestInit).method,
      body: (init as RequestInit).body,
    }));
    expect(calls[0].path).toBe('/api/v1/conversations/chat-1');
    expect(calls[0].method).toBe('PATCH');
    expect(JSON.parse(String(calls[0].body))).toEqual({ title: 'Updated', expected_revision: 2 });
    expect(calls[1].path).toBe('/api/v1/coding/agents');
    expect(calls[1].method).toBe('GET');
    expect(calls[2].path).toBe('/api/v1/coding/prepare');
    expect(calls[2].method).toBe('POST');
    expect(calls[3].path).toBe('/api/v1/coding/proposals');
    expect(calls[3].method).toBe('GET');
    expect(calls[4].path).toBe('/api/v1/system/environment');
    expect(calls[4].method).toBe('GET');
  });
});
