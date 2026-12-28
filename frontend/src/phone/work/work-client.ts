import { Injectable, inject, signal } from '@angular/core';
import { PhoneClient, RESULT_UNKNOWN, Refusal } from '../client';
import { JsonObject, encode } from '../signing';

/** The laptop asks for a key, so that the same action never counts twice. */
const KEYED = new Set(['tasks.create', 'coding.create', 'chats.retrieve', 'research.verify_account']);
/** An unclear answer to a decision is never followed by a second request. */
const DECISIONS = new Set(['approvals.decide', 'coding.approve']);

/** The steps of one action. After the end of the session, none of them starts. */
export interface Steps {
  read<T>(operation: string, params: JsonObject): Promise<T>;
  send<T>(operation: string, params: JsonObject, body: JsonObject, confirmation?: string): Promise<T>;
  /** The fingerprint for exactly this request. */
  scan(operation: string, params: JsonObject, body: JsonObject): Promise<string>;
}

export interface WorkListener {
  /** ``lost``: the laptop may have done it, but its answer did not arrive. */
  failed(error: unknown, lost: boolean): void;
  say(text: string): void;
}

/** Everything that the Stage 5 screens send. It belongs to one session of the phone page. */
@Injectable()
export class WorkClient {
  private readonly client = inject(PhoneClient);
  readonly busy = signal(false);
  listener: WorkListener = { failed: () => undefined, say: () => undefined };
  /** Raised at the end of the session. */
  private session = 0;
  /** The keys of actions whose answer got lost. The same action uses the same key again. */
  private readonly keys = new Map<string, string>();

  reset(): void {
    this.session += 1;
    this.keys.clear();
    this.busy.set(false);
  }

  say(text: string): void {
    this.listener.say(text);
  }

  async read<T>(operation: string, params: JsonObject = {}): Promise<T | null> {
    const session = this.session;
    try {
      const value = await this.client.read<T>(operation, params);
      return session === this.session ? value : null;
    } catch (error) {
      if (session === this.session) this.listener.failed(error, false);
      return null;
    }
  }

  open(operation: string, params: JsonObject, signal: AbortSignal): Promise<Response> {
    return this.client.signed(operation, null, { params, signal });
  }

  /** One action that the owner has tapped, and only one at a time. Returns whether it worked. */
  async act(work: (steps: Steps) => Promise<void>): Promise<boolean> {
    if (this.busy()) return false;
    const session = this.session;
    let lost = false;
    const current = <T>(value: T): T => {
      if (session !== this.session) throw new Refusal('SESSION_ENDED');
      return value;
    };
    this.busy.set(true);
    try {
      await work({
        read: async <T>(operation: string, params: JsonObject) => current(await this.client.read<T>(operation, params)),
        scan: async (operation, params, body) => current(await this.client.confirm(operation, params, body)),
        send: async <T>(operation: string, params: JsonObject, body: JsonObject, confirmation?: string) => {
          current(null);
          try {
            return current(await this.send<T>(operation, params, body, confirmation));
          } catch (error) {
            lost = !(error instanceof Refusal) || RESULT_UNKNOWN.has(error.code);
            throw error;
          }
        },
      });
      return true;
    } catch (error) {
      if (session === this.session) this.listener.failed(error, lost);
      return false;
    } finally {
      if (session === this.session) this.busy.set(false);
    }
  }

  private async send<T>(
    operation: string, params: JsonObject, body: JsonObject, confirmation?: string,
  ): Promise<T> {
    const action = JSON.stringify([operation, params, body]);
    const plan = operation === 'workflows.create';
    const known = this.keys.get(action);
    const key = known ?? (plan ? crypto.randomUUID() : encode(crypto.getRandomValues(new Uint8Array(16))));
    const remember = plan || KEYED.has(operation);
    if (remember) this.keys.set(action, key);
    try {
      const response = await this.client.signed(operation, plan ? { ...body, request_id: key } : body, {
        params,
        confirmation,
        once: DECISIONS.has(operation),
        idempotencyKey: KEYED.has(operation) ? key : undefined,
      });
      const value = (await response.json()) as T;
      this.forget(action, key);
      return value;
    } catch (error) {
      if (error instanceof Refusal && !RESULT_UNKNOWN.has(error.code)) this.forget(action, key);
      throw error;
    }
  }

  private forget(action: string, key: string): void {
    if (this.keys.get(action) === key) this.keys.delete(action);
  }
}
