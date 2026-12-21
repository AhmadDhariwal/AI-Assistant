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
});
