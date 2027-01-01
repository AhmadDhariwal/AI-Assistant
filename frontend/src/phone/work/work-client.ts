import { Injectable, computed, inject, signal } from '@angular/core';
import { PhoneClient, RESULT_UNKNOWN, Refusal } from '../client';
import { JsonObject, encode } from '../signing';

/** The laptop asks for a key, so that the same action never counts twice. */
const KEYED = new Set(['tasks.create', 'coding.create', 'chats.retrieve', 'research.verify_account']);
/** An unclear answer to a decision is never followed by a second request. */
const DECISIONS = new Set(['approvals.decide', 'coding.approve']);
/** Not an answer of the laptop: the owner closed the item before the request was sent. */
const ABANDONED = 'ABANDONED';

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
  /** Raised when the owner closes something. What was not sent yet is then not sent. */
  private closed = 0;
  private readonly layers = signal<readonly (() => void)[]>([]);
  /** Closes the innermost review inside the open item. The Android back button uses it first. */
  readonly inner = computed(() => this.layers().at(-1) ?? null);

  /** Registers a review that is on the screen. Returns what takes it out again. */
  layer(close: () => void): () => void {
    this.layers.update((all) => [...all, close]);
    return () => this.layers.update((all) => all.filter((item) => item !== close));
  }

  /** The owner has closed what was open. A request that is already on its way cannot be called back,
   * but no fingerprint is asked for and nothing more is sent. */
  abandon(): void {
    this.closed += 1;
  }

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
    const closed = this.closed;
    let lost = false;
    const current = <T>(value: T): T => {
      if (session !== this.session) throw new Refusal('SESSION_ENDED');
      return value;
    };
    const wanted = <T>(value: T): T => {
      if (closed !== this.closed) throw new Refusal(ABANDONED);
      return current(value);
    };
    this.busy.set(true);
    try {
      await work({
        read: async <T>(operation: string, params: JsonObject) => wanted(await this.client.read<T>(operation, params)),
        scan: async (operation, params, body) => {
          wanted(null);
          return wanted(await this.client.confirm(operation, params, body, () => wanted(null)));
        },
        send: async <T>(operation: string, params: JsonObject, body: JsonObject, confirmation?: string) => {
          wanted(null);
          try {
            return current(await this.send<T>(operation, params, body, confirmation, () => wanted(null)));
          } catch (error) {
            lost = !(error instanceof Refusal) || RESULT_UNKNOWN.has(error.code);
            throw error;
          }
        },
      });
      return true;
    } catch (error) {
      if (session !== this.session) return false;
      if (error instanceof Refusal && error.code === ABANDONED) this.say('Closed. Nothing more was sent.');
      else this.listener.failed(error, lost);
      return false;
    } finally {
      if (session === this.session) this.busy.set(false);
    }
  }

  private async send<T>(
    operation: string, params: JsonObject, body: JsonObject, confirmation: string | undefined, wanted: () => void,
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
        wanted,
      });
      const value = (await response.json()) as T;
      this.forget(action, key);
      return value;
    } catch (error) {
      // An earlier try with this key can still be open. Closing the page says nothing about it.
      const open = known !== undefined && error instanceof Refusal && error.code === ABANDONED;
      if (error instanceof Refusal && !RESULT_UNKNOWN.has(error.code) && !open) this.forget(action, key);
      throw error;
    }
  }

  private forget(action: string, key: string): void {
    if (this.keys.get(action) === key) this.keys.delete(action);
  }
}
