import { Injectable, computed, signal } from '@angular/core';

const CANONICAL_ORIGIN = 'http://127.0.0.1:8000';
const DEV_PROXY_ORIGINS = new Set(['http://127.0.0.1:4200', 'http://localhost:4200']);

/**
 * In-memory-only owner pairing and browser bearer session holder.
 * NEVER persists bearer tokens to localStorage, sessionStorage, IndexedDB, or cookies.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly _token = signal<string | null>(null);
  private readonly _expiresAt = signal<string | null>(null);
  private readonly _lastMessage = signal<string | null>(null);

  readonly token = this._token.asReadonly();
  readonly expiresAt = this._expiresAt.asReadonly();
  readonly lastMessage = this._lastMessage.asReadonly();
  readonly isPaired = computed(() => this._token() !== null);

  readonly isAllowedOrigin = computed(() => {
    if (typeof window === 'undefined' || !window.location) return false;
    return (
      window.location.origin === CANONICAL_ORIGIN ||
      DEV_PROXY_ORIGINS.has(window.location.origin)
    );
  });

  readonly isCanonicalOrigin = computed(() => {
    if (typeof window === 'undefined' || !window.location) return false;
    return window.location.origin === CANONICAL_ORIGIN;
  });

  setSession(token: string, expiresAt: string): void {
    this._token.set(token);
    this._expiresAt.set(expiresAt);
    this._lastMessage.set(null);
  }

  clearSession(message?: string): void {
    this._token.set(null);
    this._expiresAt.set(null);
    this._lastMessage.set(message ?? null);
  }

  clearMessage(): void {
    this._lastMessage.set(null);
  }

  getCanonicalOrigin(): string {
    return CANONICAL_ORIGIN;
  }
}
