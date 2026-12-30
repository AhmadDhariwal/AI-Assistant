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

/** After these answers, the laptop may still have done the work. The session can also end after the
 * work is done, before the answer leaves. */
export const RESULT_UNKNOWN: ReadonlySet<string> = new Set([
  'OFFLINE', 'REMOTE_OFF', 'TIMEOUT', 'CANCELLED', 'SLOW_READER', 'INVALID_REPLY', 'INTERNAL_ERROR', 'STORAGE_UNAVAILABLE',
  'SESSION_ENDED',
]);

export interface SignedOptions {
  params?: JsonObject;
  idempotencyKey?: string;
  confirmation?: string;
  next?: () => Promise<{ key: CryptoKey; counter: number }>;
  signedIn?: boolean;
  signal?: AbortSignal;
  /** Send at most one request. The owner repeats it, never this page. */
  once?: boolean;
  /** Throws when the owner has closed it. Asked directly before each request leaves, because it
   * can wait behind others. */
  wanted?: () => void;
}

const BINDING = 'studio-binding';

/** Windows drops packets without an answer when remote access is off, so every wait needs an end. */
const STATUS_MS = 10_000;
const READ_MS = 15_000;
/** Longer than the 30 seconds that the laptop works on a request. After that, the result is open. */
const WRITE_MS = 40_000;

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
    await this.send('/v1/status', { method: 'GET' }, STATUS_MS);
  }

  async read<T>(operation: string, params: JsonObject = {}): Promise<T> {
    return (await (await this.post(operation, params, null, {}, READ_MS)).json()) as T;
  }

  async open<T>(operation: string, body: JsonObject): Promise<T> {
    return (await (await this.post(operation, {}, body, {}, WRITE_MS)).json()) as T;
  }

  /** ``using`` supports params, idempotency key, confirmation token, and pairing/sign-in overrides.
   * With a ``signal`` it is a stream: only the wait for its start is limited. */
  signed(operation: string, body: JsonObject | null, using: SignedOptions = {}): Promise<Response> {
    const send = async (again = false): Promise<Response> => {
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
      using.wanted?.();
      if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
      if (using.confirmation) headers['X-Studio-Confirmation'] = using.confirmation;
      try {
        return await this.post(operation, params, body, headers, using.signal ? READ_MS : WRITE_MS, using.signal);
      } catch (error) {
        const refused = error instanceof Refusal && error.code === 'UNAUTHORIZED';
        if (!refused || again || !binding) throw error;
        // Emergency Stop does not wait in the queue. If it was faster, this counter is too old,
        // and the laptop did nothing. The session is over only if the laptop says so again.
        await this.read('remote.session');
        if (using.once) throw new Refusal('NOT_DONE');
        return send(true);
      }
    };
    const result = this.turn.then(() => send());
    this.turn = result.catch(() => undefined);
    return result;
  }

  /** The fingerprint for exactly this request. The laptop accepts the result once.
   * ``wanted`` throws when the owner has closed the request meanwhile. */
  async confirm(
    operation: string, params: JsonObject, body: JsonObject, wanted: () => void = () => undefined,
  ): Promise<string> {
    const saved = await this.device.load();
    if (!saved) throw new Refusal('NOT_PAIRED');
    const start = await this.signed('remote.confirm_start', { operation, params, body }, { wanted });
    const { challenge } = (await start.json()) as { challenge: string };
    wanted();
    const proof = await this.device.usePasskey(challenge, saved.passkey);
    wanted();
    const done = await this.signed('remote.confirm', proof, { wanted });
    return ((await done.json()) as { confirmation: string }).confirmation;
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
      }, STATUS_MS);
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
    limit: number, signal?: AbortSignal,
  ): Promise<Response> {
    return this.send(`/v1/op/${operation}`, {
      method: 'POST',
      body: JSON.stringify({ params, body }),
      headers: {
        'Content-Type': 'application/json',
        ...(this.binding ? { 'X-Studio-Binding': this.binding } : {}),
        ...headers,
      },
    }, limit, signal);
  }

  private async send(path: string, options: RequestInit, limit: number, stream?: AbortSignal): Promise<Response> {
    const control = new AbortController();
    const end = () => control.abort();
    if (stream?.aborted) end();
    stream?.addEventListener('abort', end, { once: true });
    const timer = setTimeout(end, limit);
    let ok: boolean;
    let content: string;
    try {
      const response = await fetch(path, {
        ...options, cache: 'no-store', credentials: 'same-origin', redirect: 'error', signal: control.signal,
      });
      ok = response.ok;
      if (ok && stream) return response;
      content = await response.text();
    } catch {
      throw new Refusal('OFFLINE');
    } finally {
      clearTimeout(timer);
    }
    if (ok) return new Response(content);
    let code = 'OFFLINE'; // Tailscale's own error page when remote access is off.
    try {
      code = String((JSON.parse(content) as { error: { code: string } }).error.code);
    } catch { /* Not an answer from the laptop. */ }
    throw new Refusal(code);
  }
}
