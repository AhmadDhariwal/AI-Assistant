import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthService } from '../auth/auth.service';
import { CodingTaskCreateRequest, CodingTaskDetail } from '../api/api.models';
import { CodingStore } from './coding.store';
import { ConversationStore } from './conversation.store';
import { ResearchStore } from './research.store';

/** Real stores and the real API client. Only the network is replaced. */
type Reply = () => Promise<Response>;
interface Sent {
  path: string;
  method: string;
  key: string | null;
  lastEventId: string | null;
  body: unknown;
}

const json = (value: unknown, status = 200): Response =>
  new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
const lost: Reply = () => Promise.reject(new TypeError('Failed to fetch'));
const chat = {
  id: 'chat-1',
  title: '',
  state: 'OPEN',
  revision: 1,
  created_at: '2026-12-26T00:00:00Z',
  updated_at: '2026-12-26T00:00:00Z',
};
const task = {
  task_id: 'task-1',
  status: 'awaiting_execution_approval',
  proposed_changes: [],
  events: [],
  execution_approval: { approval_id: 'a', fingerprint: 'f' },
} as unknown as CodingTaskDetail;

describe('Repeated requests', () => {
  const originalFetch = globalThis.fetch;
  let sent: Sent[];
  let replies: Record<string, Reply[]>;

  beforeEach(() => {
    sent = [];
    replies = {};
    globalThis.fetch = vi.fn((url: string, init: RequestInit) => {
      const path = new URL(url).pathname;
      const headers = init.headers as Headers;
      const method = init.method ?? 'GET';
      sent.push({
        path,
        method,
        key: headers.get('Idempotency-Key'),
        lastEventId: headers.get('Last-Event-ID'),
        body: init.body ? JSON.parse(init.body as string) : undefined,
      });
      const next = replies[`${method} ${path}`]?.shift();
      if (next) return next();
      if (path === '/api/v1/conversations/chat-1') {
        return Promise.resolve(json({ ...chat, messages: [], active_turn: null }));
      }
      return Promise.resolve(json({ items: [], total: 0 }));
    }) as unknown as typeof fetch;
    TestBed.configureTestingModule({});
    vi.spyOn(TestBed.inject(AuthService), 'isAllowedOrigin').mockReturnValue(true);
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  const posts = (path: string) => sent.filter((s) => s.method === 'POST' && s.path === path);

  it('sends a lost new-chat request again with the same key', async () => {
    replies['POST /api/v1/conversations'] = [lost, async () => json(chat, 201)];
    const created = await TestBed.inject(ConversationStore).createConversation('Trip');
    expect(created?.id).toBe('chat-1');
    const [first, second, ...more] = posts('/api/v1/conversations');
    expect(first.key).toMatch(/^[A-Za-z0-9._-]{1,128}$/);
    expect(second.key).toBe(first.key);
    expect(second.body).toEqual(first.body);
    expect(more).toEqual([]);
  });

  it('gives every new chat its own key and tries a lost request only twice', async () => {
    replies['POST /api/v1/conversations'] = [
      async () => json(chat, 201),
      async () => json(chat, 201),
      lost,
      lost,
    ];
    const store = TestBed.inject(ConversationStore);
    await store.createConversation('Trip');
    await store.createConversation('Trip');
    expect(await store.createConversation('Trip')).toBeNull();
    const keys = posts('/api/v1/conversations').map((s) => s.key);
    expect(keys).toHaveLength(4);
    expect(new Set(keys).size).toBe(3);
    expect(keys[3]).toBe(keys[2]);
  });

  it('does not repeat a request that the laptop answered', async () => {
    replies['POST /api/v1/conversations'] = [
      async () => json({ error: { code: 'INTERNAL_ERROR', message: 'Failed' } }, 500),
    ];
    expect(await TestBed.inject(ConversationStore).createConversation('Trip')).toBeNull();
    expect(posts('/api/v1/conversations')).toHaveLength(1);
  });

  it('repeats a lost coding proposal and account check with their keys', async () => {
    replies['POST /api/v1/coding/tasks'] = [lost, async () => json(task, 201)];
    const request = { goal: 'Fix it' } as unknown as CodingTaskCreateRequest;
    expect((await TestBed.inject(CodingStore).createTask(request))?.task_id).toBe('task-1');
    replies['POST /api/v1/research/verify-account'] = [
      lost,
      async () => json({ free_tier_eligible: true, remaining_credits: 9 }),
    ];
    expect(await TestBed.inject(ResearchStore).verifyTavily()).toBe(true);
    for (const path of ['/api/v1/coding/tasks', '/api/v1/research/verify-account']) {
      const [first, second] = posts(path);
      expect(first.key).toBeTruthy();
      expect(second.key).toBe(first.key);
    }
  });

  it('repeats a lost workspace search with its key, but not a cancelled one', async () => {
    const path = '/api/v1/conversations/chat-1/retrieve';
    const research = TestBed.inject(ResearchStore);
    await TestBed.inject(ConversationStore).selectConversation('chat-1');
    research.setWorkspaceQuery('pricing');
    replies[`POST ${path}`] = [
      lost,
      async () => json({ status: 'answered', text: 'ok', citations: [], turn_id: 't' }),
    ];
    expect((await research.runWorkspaceRetrieval())?.text).toBe('ok');
    const [first, second] = posts(path);
    expect(first.key).toBeTruthy();
    expect(second.key).toBe(first.key);

    replies[`POST ${path}`] = [() => Promise.reject(new DOMException('Stopped', 'AbortError'))];
    expect(await research.runWorkspaceRetrieval()).toBeNull();
    expect(posts(path)).toHaveLength(3);
  });
});

describe('Coding event stream', () => {
  const originalFetch = globalThis.fetch;
  const path = '/api/v1/coding/tasks/task-1';
  let details: CodingTaskDetail[];
  let streams: (() => Response)[];
  let positions: (string | null)[];

  const event = (n: number) => ({ timestamp: `t${n}`, stage: 'agent_event', message: `step ${n}` });
  const frame = (n: number) =>
    `id: ${n}\nevent: coding_progress\ndata: ${JSON.stringify(event(n))}\n\n`;
  const body = (...parts: string[]) => () => new Response(parts.join(''), { status: 200 });
  const at = (status: string, ...events: number[]) =>
    ({ ...task, status, events: events.map(event) }) as unknown as CodingTaskDetail;

  beforeEach(() => {
    positions = [];
    globalThis.fetch = vi.fn((url: string, init: RequestInit) => {
      const called = new URL(url).pathname;
      if (called === `${path}/events`) {
        positions.push((init.headers as Headers).get('Last-Event-ID'));
        return Promise.resolve(streams.shift()!());
      }
      if (called === path) {
        return Promise.resolve(json(details.length > 1 ? details.shift() : details[0]));
      }
      return Promise.resolve(json([]));
    }) as unknown as typeof fetch;
    TestBed.configureTestingModule({});
    vi.spyOn(TestBed.inject(AuthService), 'isAllowedOrigin').mockReturnValue(true);
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  async function follow(): Promise<CodingStore> {
    const store = TestBed.inject(CodingStore);
    await store.selectTask('task-1');
    await vi.waitFor(() => expect(store.streaming()).toBe(false), { timeout: 4000 });
    return store;
  }

  it('continues after the last event when the laptop ends a stream of a running task', async () => {
    details = [at('running'), at('running', 1, 2), at('ready_for_review', 1, 2, 3)];
    streams = [body(frame(1), ':\n\n', frame(2)), body(frame(3))];
    const store = await follow();
    expect(positions).toEqual([null, '2']);
    expect(store.activeTask()?.status).toBe('ready_for_review');
    expect(store.activeTask()?.events.map((e) => e.message)).toEqual(['step 1', 'step 2', 'step 3']);
    expect(store.error()).toBeNull();
  });

  it('reloads the task when events are gone and never shows the error frame as progress', async () => {
    const gap = 'event: error\ndata: {"status":"unavailable"}\n\n';
    const gone = () => json({ error: { code: 'STREAM_RESYNC_REQUIRED', message: 'Reload' } }, 409);
    details = [at('running'), at('running', 1), at('running', 1), at('failed', 1, 9)];
    streams = [body(frame(1), gap), gone, body(frame(9))];
    const store = await follow();
    expect(positions).toEqual([null, null, null]);
    expect(store.activeTask()?.events.map((e) => e.message)).toEqual(['step 1', 'step 9']);
    expect(store.error()).toBeNull();
  });

  it('says so when the task cannot be reloaded after a stream ended', async () => {
    details = [at('running')];
    let ended = false;
    streams = [
      () => {
        ended = true;
        return body(frame(1))();
      },
    ];
    const normal = globalThis.fetch;
    globalThis.fetch = vi.fn((url: string, init: RequestInit) =>
      ended && new URL(url).pathname === path
        ? Promise.reject(new TypeError('Failed to fetch'))
        : normal(url, init),
    ) as unknown as typeof fetch;
    const store = await follow();
    expect(store.error()).toBe('Live execution stream disconnected.');
  });

  it('does not switch back from a task that the owner opened meanwhile', async () => {
    details = [at('running'), at('ready_for_review', 1)];
    let finish!: () => void;
    streams = [
      () =>
        new Response(
          new ReadableStream({
            start(controller) {
              finish = () => controller.close();
            },
          }),
        ),
    ];
    const other = { ...task, task_id: 'task-2' };
    const normal = globalThis.fetch;
    globalThis.fetch = vi.fn((url: string, init: RequestInit) =>
      init.method === 'POST' ? Promise.resolve(json(other, 201)) : normal(url, init),
    ) as unknown as typeof fetch;
    const store = TestBed.inject(CodingStore);
    await store.selectTask('task-1');
    await vi.waitFor(() => expect(finish).toBeTypeOf('function'));
    await store.createTask({ goal: 'Other' } as unknown as CodingTaskCreateRequest);
    finish();
    await vi.waitFor(() => expect(store.streaming()).toBe(false));
    expect(store.activeTask()?.task_id).toBe('task-2');
  });
});
