import { Injectable, inject } from '@angular/core';
import { encode, JsonObject, signedText } from './signing';
import { DeviceService } from './device';

/** The laptop refused. ``code`` is one of its fixed codes, or OFFLINE when nothing answered. */
export class Refusal extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

const BINDING = 'studio-binding';

@Injectable({ providedIn: 'root' })
export class PhoneClient {
  private readonly device = inject(DeviceService);
  /** Signed requests go one after another, because the laptop accepts only rising counters. */
  private turn: Promise<unknown> = Promise.resolve();

  /** The second half of the session. The first half is a cookie that this page cannot read. */
  get binding(): string {
    return sessionStorage.getItem(BINDING) ?? '';
  }

  set binding(value: string) {
    if (value) sessionStorage.setItem(BINDING, value);
    else sessionStorage.removeItem(BINDING);
  }

  async connected(): Promise<void> {
    await this.send('/v1/status', { method: 'GET' });
  }

  async read<T>(operation: string, params: JsonObject = {}): Promise<T> {
    return (await (await this.post(operation, params, null, {})).json()) as T;
  }

  async open<T>(operation: string, body: JsonObject): Promise<T> {
    return (await (await this.post(operation, {}, body, {})).json()) as T;
  }

  /** ``using`` is only for pairing and sign-in, before this browser has a saved key or session. */
  signed(
    operation: string, body: JsonObject | null,
    using: { next?: () => Promise<{ key: CryptoKey; counter: number }>; signedIn?: boolean; signal?: AbortSignal } = {},
  ): Promise<Response> {
    const send = async (): Promise<Response> => {
      const { key, counter } = await (using.next?.() ?? this.device.next());
      const nonce = encode(crypto.getRandomValues(new Uint8Array(16)));
      const binding = using.signedIn === false ? '' : this.binding;
      const text = signedText(location.origin, operation, {}, body, binding, nonce, counter);
      return this.post(operation, {}, body, {
        'X-Studio-Counter': String(counter),
        'X-Studio-Nonce': nonce,
        'X-Studio-Signature': await this.device.sign(key, text),
      }, using.signal);
    };
    const result = this.turn.then(send);
    this.turn = result.catch(() => undefined);
    return result;
  }

  private post(
    operation: string, params: JsonObject, body: JsonObject | null, headers: Record<string, string>,
    signal?: AbortSignal,
  ): Promise<Response> {
    return this.send(`/v1/op/${operation}`, {
      method: 'POST',
      body: JSON.stringify({ params, body }),
      headers: {
        'Content-Type': 'application/json',
        ...(this.binding ? { 'X-Studio-Binding': this.binding } : {}),
        ...headers,
      },
      signal,
    });
  }

  private async send(path: string, options: RequestInit): Promise<Response> {
    let response: Response;
    try {
      response = await fetch(path, { ...options, cache: 'no-store', credentials: 'same-origin', redirect: 'error' });
    } catch {
      throw new Refusal('OFFLINE');
    }
    if (response.ok) return response;
    let code = 'OFFLINE'; // Tailscale's own error page when remote access is off.
    try {
      code = String(((await response.json()) as { error: { code: string } }).error.code);
    } catch { /* Not an answer from the laptop. */ }
    throw new Refusal(code);
  }
}
