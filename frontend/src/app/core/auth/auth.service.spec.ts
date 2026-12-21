import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it } from 'vitest';
import { AuthService } from './auth.service';

describe('AuthService', () => {
  let service: AuthService;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    TestBed.configureTestingModule({});
    service = TestBed.inject(AuthService);
  });

  it('keeps bearer token strictly in memory and never writes to browser storage', () => {
    expect(service.isPaired()).toBe(false);
    service.setSession('secret-bearer-token-123', '2026-12-22T00:00:00Z');
    expect(service.isPaired()).toBe(true);
    expect(service.token()).toBe('secret-bearer-token-123');
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    service.clearSession('Signed out.');
    expect(service.isPaired()).toBe(false);
    expect(service.token()).toBeNull();
    expect(service.lastMessage()).toBe('Signed out.');
  });
});
