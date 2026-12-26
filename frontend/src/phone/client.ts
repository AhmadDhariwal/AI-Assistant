import { Injectable, inject } from '@angular/core';
import { DeviceService } from './device';
import { SseEvent, StopResponse } from './models';
import { encode, JsonObject, signedText } from './signing';

/** The laptop refused. ``code`` is one of its fixed codes, or OFFLINE when nothing answered. */
export class Refusal extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

export interface SignedOptions {
  params?: JsonObject;
  idempotencyKey?: string;
  confirmation?: string;
  next?: () => Promise<{ key: CryptoKey; counter: number }>;
  signedIn?: boolean;
  signal?: AbortSignal;
}

const BINDING = 'studio-binding';

export function parseSseChunk(buffer: string, chunk: string): { events: SseEvent[]; rest: string } {
  const parts = (buffer + chunk).replaceAll('\r\n', '\n').split('\n\n');
  const rest = parts.pop() ?? '';
  const events: SseEvent[] = [];
  for (const part of parts) {
    if (!part.trim() || part.startsWith(':')) continue;
    let id: number | null = null;
    let event = 'message';
    const dataLines: string[] = [];
    for (const line of part.split('\n')) {
      if (line.startsWith('id:')) {
        const parsed = Number(line.slice(3).trim());
        if (Number.isSafeInteger(parsed) && parsed >= 0) id = parsed;
      } else if (line.startsWith('event:')) {
        event = line.slice(6).trim() || 'message';
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).replace(/^ /, ''));
      }
    }
    if (dataLines.length > 0) events.push({ id, event, data: dataLines.join('\n') });
  }
  return { events, rest };
}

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

  /** ``using`` supports params, idempotency key, confirmation token, and pairing/sign-in overrides. */
  signed(operation: string, body: JsonObject | null, using: SignedOptions = {}): Promise<Response> {
    const send = async (): Promise<Response> => {
      const params = using.params ?? {};
      const idempotencyKey = using.idempotencyKey ?? null;
      const { key, counter } = await (using.next?.() ?? this.device.next());
      const nonce = encode(crypto.getRandomValues(new Uint8Array(16)));
      const binding = using.signedIn === false ? '' : this.binding;
      const text = signedText(location.origin, operation, params, body, idempotencyKey, binding, nonce, counter);
      const headers: Record<string, string> = {
        'X-Studio-Counter': String(counter),
        'X-Studio-Nonce': nonce,
        'X-Studio-Signature': await this.device.sign(key, text),
      };
      if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
      if (using.confirmation) headers['X-Studio-Confirmation'] = using.confirmation;
      return this.post(operation, params, body, headers, using.signal);
    };
    const result = this.turn.then(send);
    this.turn = result.catch(() => undefined);
    return result;
  }

  /** Fast path: never waits behind queued requests and uses the device key alone. */
  async emergencyStop(): Promise<StopResponse> {
    const body: JsonObject = { action: 'activate' };
    const attempt = async (): Promise<Response> => {
      const { key, counter } = await this.device.next();
      const nonce = encode(crypto.getRandomValues(new Uint8Array(16)));
      const text = signedText(location.origin, 'system.stop', {}, body, null, '', nonce, counter);
      return this.send('/v1/emergency-stop', {
        method: 'POST',
        body: JSON.stringify(body),
        headers: {
          'Content-Type': 'application/json',
          'X-Studio-Counter': String(counter),
          'X-Studio-Nonce': nonce,
          'X-Studio-Signature': await this.device.sign(key, text),
        },
      });
    };
    try {
      return (await (await attempt()).json()) as StopResponse;
    } catch (error) {
      // Retry once with a fresh counter in case a concurrent signed write raced ahead.
      if (error instanceof Refusal && error.code === 'UNAUTHORIZED') {
        return (await (await attempt()).json()) as StopResponse;
      }
      throw error;
    }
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
