import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Device, DeviceService } from './device';
import { PhoneComponent } from './phone.component';

type Content = Record<string, unknown>;
type Sent = { operation: string; headers: Record<string, string>; params: Content; body: Content | null; signal?: AbortSignal };
type Answer = unknown | Response | ((sent: Sent) => unknown | Promise<unknown>);

const CHAT = '00000000-0000-4000-8000-000000000001';
const TASK = '00000000-0000-4000-8000-000000000002';
const APPROVAL = '00000000-0000-4000-8000-000000000003';
const FLOW = '00000000-0000-4000-8000-000000000004';
const EVIDENCE = '00000000-0000-4000-8000-000000000005';
const AT = '2026-12-28T10:00:00Z';
const STAGE5 = ['ph-task-work', 'ph-coding-work', 'ph-research-work', 'ph-workflow-work'].join(',');

let saved: Device | undefined;
let device: DeviceService;
let answers: Record<string, Answer>;
let sent: Sent[];

const refuse = (code: string, status = 409) => new Response(JSON.stringify({ error: { code } }), { status });
const calls = (operation: string) => sent.filter((item) => item.operation === operation);
const page = (items: unknown[]) => ({ items, total: items.length, limit: 20, offset: 0 });
const tick = (ms = 20) => new Promise((resolve) => setTimeout(resolve, ms));

function task(extra: Content = {}): Content {
  return {
    task_id: TASK, status: 'AWAITING_APPROVAL', version: 3, created_at: AT, updated_at: AT, error_code: null,
    steps: [{ step_id: 's', ordinal: 0, tool_id: 'lamp', status: 'PENDING', outcome: null }],
    pending_approval_ids: [APPROVAL], verifier_outcome_code: null, cancellation_status: 'NONE',
    input_question: null, usage_micro_usd: 0, ...extra,
  };
}

async function review(extra: Content = {}): Promise<Content> {
  const head = {
    task_id: TASK, approval_id: APPROVAL, status: 'PENDING', version: 1, fingerprint: 'a'.repeat(64),
    expires_at: new Date(Date.now() + 60_000).toISOString(),
  };
  const text = JSON.stringify({
    ...head, step_id: 's', action: 'lamp', risk: 'R3', tool_version: '1', workspace: 'b'.repeat(64),
    destination: 'c'.repeat(64), files: [], diff: '', spend_cap_micro_usd: 0,
    reviewed_args: { target: 'lamp', expected: 'on', scope: {
      boundary: 'indicator_fixture', root_identity: 'b'.repeat(64), target_identity: 'c'.repeat(64) } },
    ...extra,
  });
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return { ...head, review: text, review_digest: Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('') };
}

async function codeReview(): Promise<Content> {
  const names = ['max_requests', 'max_input_tokens', 'max_output_tokens', 'timeout_seconds', 'max_actual_input_tokens',
    'max_admitted_input_tokens', 'max_total_output_tokens', 'max_spend_cap_micro_usd', 'context_tokens',
    'worst_case_run_micro_usd'];
  return review({
    stage: 'isolated_execution', risk_tier: 'R3', agent_id: 'codex', workspace_id: '12345678', workspace: 'demo',
    workspace_name: 'demo', model: 'test', destination: 'test', simulated_provider: true, files: ['a.py'],
    verification_profile: 'unittest', spend_cap_micro_usd: 50_000, goal_sha256: 'a'.repeat(64),
    context_sha256: 'b'.repeat(64), allow_retries: false, allow_fallback: false, allow_auto_apply: false,
    allow_git_mutations: false, ...Object.fromEntries(names.map((name) => [name, 100])),
    context_files: [{ path: 'a.py', role: 'editable', included: true, reason: '', size_bytes: 20, sha256: 'c'.repeat(64) }],
  });
}

function coding(status: string, extra: Content = {}): Content {
  return {
    task_id: TASK, agent_id: 'codex', workspace_name: 'demo', goal: 'Fix it', status, simulated_provider: true,
    changed_file_count: 0, verification_passed: null, settled_micro_usd: 0, created_at: AT, updated_at: AT,
    display_name: 'Codex', verification_profile: 'unittest', spend_cap_micro_usd: 50_000, error_code: null, ...extra,
  };
}

function flow(status: string, extra: Content = {}): Content {
  const step = (action: string, instruction: string, depends_on: number[]) => ({
    action, instruction, depends_on, purpose: '', status: 'pending', permission: 'Ask', verification: 'Check',
    settled_micro_usd: 0, limits: { max_cost_micro_usd: 700, max_requests: 1, max_credits: 1, timeout_seconds: 60 },
  });
  return {
    id: FLOW, conversation_id: CHAT, objective: 'Compare', intent: 'multi_step', status, revision: 4,
    cost_cap_micro_usd: 700, created_at: AT, updated_at: AT, deadline: AT, planning: 'available',
    steps: [step('research', 'typing', []), step('synthesize', 'What changed?', [0])], ...extra,
  };
}

const MODEL = {
  profile_key: 'cloud-one', provider: 'cloud', model: 'one', label: 'Cloud one', kind: 'cloud',
  max_reservation_micro_usd: 700, price_expired: false, price_expires_at: null,
};

async function open(stage = 5) {
  answers['remote.session'] = {
    seconds_left: 4000, idle_seconds_left: 1800, stage, chat_write: true, chat_create: true, chat_cloud: true };
  await TestBed.configureTestingModule({
    imports: [PhoneComponent], providers: [{ provide: DeviceService, useValue: device }],
  }).compileComponents();
  const fixture = TestBed.createComponent(PhoneComponent);
  const el = fixture.nativeElement as HTMLElement;
  const until = (check: () => void) => vi.waitFor(() => { fixture.detectChanges(); check(); }, { timeout: 4000 });
  const text = (wanted: string) => until(() => expect(el.textContent).toContain(wanted));
  const button = (label: string) =>
    [...el.querySelectorAll('button')].find((item) => item.textContent!.trim().startsWith(label) && !item.disabled);
  const click = async (label: string) => {
    await until(() => expect(button(label), `button "${label}"`).toBeTruthy());
    button(label)!.click();
  };
  const fill = async (selector: string, value: string) => {
    await until(() => expect(el.querySelector(selector), selector).toBeTruthy());
    const field = el.querySelector(selector) as HTMLInputElement;
    field.value = value;
    field.dispatchEvent(new Event(field.tagName === 'SELECT' ? 'change' : 'input'));
    fixture.detectChanges();
  };
  /** The page only allows an approval after the whole text was read. */
  const read = async () => {
    await until(() => expect(el.querySelector('ph-approval input:enabled')).toBeTruthy());
    (el.querySelector('ph-approval input') as HTMLElement).click();
  };
  await text('Studio phone');
  return { fixture, el, until, text, button, click, fill, read };
}

beforeEach(async () => {
  sessionStorage.clear();
  sessionStorage.setItem('studio-binding', 'b'.repeat(43));
  sent = [];
  answers = {
    'system.status': { stop_active: false, budget_status: 'ok' },
    'remote.models': { mock: false, explicit_selection: false, models: [MODEL], expired_models: [] },
    'chats.list': page([{ id: CHAT, title: 'A chat', state: 'OPEN', revision: 7, created_at: AT, updated_at: AT }]),
    'chats.read': { id: CHAT, title: 'A chat', state: 'OPEN', revision: 7, messages: [], active_turn: null },
    'tasks.list': page([task()]), 'tasks.read': task(), 'tasks.audit': page([]),
    'approvals.list': async () => page([await review()]),
    'coding.list': { items: [coding('running')] }, 'coding.agents': {
      agents: [{ agent_id: 'codex', display_name: 'Codex', execution_permitted: true }],
      workspaces: [{ workspace_id: '12345678', name: 'demo' }] },
    'workflows.list': { items: [flow('preview')] }, 'workflows.read': flow('preview'),
    'workflows.recommendations': { items: [
      { target: 'planning', provider: 'cloud', model: 'one', profile_key: 'cloud-one', label: 'Planner', eligible: true },
      { target: 'planning', provider: 'x', model: 'x', profile_key: 'x', label: 'Not usable', eligible: false },
      { target: 'synthesize', provider: 'cloud', model: 'two', profile_key: 'cloud-two', label: 'Writer', eligible: true }] },
    'remote.confirm_start': { challenge: 'Y2g' },
    'remote.confirm': () => ({ confirmation: `token-${calls('remote.confirm').length}` }),
    'remote.sign_out': {},
  };
  vi.stubGlobal('isSecureContext', true);
  vi.stubGlobal('PublicKeyCredential', class {});
  vi.stubGlobal('indexedDB', {});
  vi.stubGlobal('fetch', vi.fn(async (path: string, options: RequestInit) => {
    if (path === '/v1/status') return new Response('{}');
    const item: Sent = {
      operation: path.replace('/v1/op/', ''), headers: options.headers as Record<string, string>,
      ...(JSON.parse(String(options.body)) as { params: Content; body: Content | null }),
      signal: options.signal ?? undefined,
    };
    sent.push(item);
    const known = answers[item.operation];
    if (known === undefined) throw new TypeError(`offline: ${item.operation}`);
    const answer = typeof known === 'function' ? await (known as (sent: Sent) => unknown)(item) : known;
    if (answer instanceof Response) return answer.clone();
    return new Response(JSON.stringify(answer));
  }));
  device = new DeviceService();
  saved = { key: (await device.newKey()).key, passkey: 'cGFzc2tleQ', counter: 1 };
  vi.spyOn(device, 'load').mockImplementation(async () => saved);
  vi.spyOn(device, 'forget').mockImplementation(async () => { saved = undefined; });
  vi.spyOn(device, 'rememberStop').mockResolvedValue();
  vi.spyOn(device, 'next').mockImplementation(async () => ({ key: saved!.key, counter: ++saved!.counter }));
  vi.spyOn(device, 'usePasskey').mockResolvedValue({
    credential: 'cGFzc2tleQ', client_data: 'Yw', authenticator_data: 'YQ', signature: 'cw' });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
  localStorage.clear();
});

describe('Stage 5 on the phone page', () => {
  it('shows and asks for nothing of it at Stage 4', async () => {
    answers['coding.read'] = coding('running');
    const { el, text, click } = await open(4);
    await click('A chat');
    await text('Revision 7');
    for (const [tab, item, shown] of [
      ['Tasks', 'AWAITING_APPROVAL', 'Pending approvals'], ['Coding', 'Fix it', 'Summary only.'],
      ['Flows', 'Compare', 'rev 4']]) {
      await click(tab);
      expect(el.querySelector(STAGE5)).toBeNull();
      await click(item);
      await text(shown);
      expect(el.querySelector(STAGE5)).toBeNull();
    }
    const read = ['remote.session', 'remote.models', 'system.status', 'chats.list', 'chats.read', 'tasks.list', 'tasks.read',
      'tasks.audit', 'coding.list', 'coding.read', 'workflows.list', 'workflows.read'];
    expect(sent.map((item) => item.operation).filter((name) => !read.includes(name))).toEqual([]);
  });

  it('starts a task and signs one complete approval with its own fingerprint', async () => {
    answers['tasks.create'] = task();
    answers['approvals.decide'] = await review();
    const { click, fill, read, until } = await open();
    await click('Tasks');
    await fill('#task-instruction', 'Turn the lamp on');
    await click('Start task');
    await read();
    await click('Approve');
    await until(() => expect(calls('tasks.read').length).toBe(2));
    const create = calls('tasks.create')[0];
    expect(create.body).toEqual({ instruction: 'Turn the lamp on', routing_profile: 'offline' });
    expect(create.headers['Idempotency-Key']).toBeTruthy();
    const [decide, ...more] = calls('approvals.decide');
    const shown = await review();
    expect(more).toEqual([]);
    expect(decide.params).toEqual({ approval_id: APPROVAL });
    expect(decide.body).toEqual({ task_id: TASK, decision: 'approve', expected_version: 1,
      fingerprint: shown['fingerprint'], review_digest: expect.stringMatching(/^[0-9a-f]{64}$/) });
    expect(decide.headers['X-Studio-Confirmation']).toBe('token-1');
    expect(calls('remote.confirm_start')[0].body)
      .toEqual({ operation: 'approvals.decide', params: decide.params, body: decide.body });
  });

  it('rejects without a fingerprint', async () => {
    answers['approvals.decide'] = await review();
    const { click, until } = await open();
    await click('Tasks');
    await click('AWAITING_APPROVAL');
    await click('Reject');
    await until(() => expect(calls('approvals.decide').length).toBe(1));
    expect(calls('approvals.decide')[0].body).toEqual({ task_id: TASK, decision: 'reject', expected_version: 1 });
    expect(device.usePasskey).not.toHaveBeenCalled();
  });

  it.each(['TIMEOUT', 'OFFLINE', 'UNAUTHORIZED', 'STALE_VERSION', 'INTERNAL_ERROR'])(
    'never repeats a decision by itself after %s', async (code) => {
      answers['approvals.decide'] = code === 'OFFLINE' ? () => { throw new TypeError('gone'); } : refuse(code, 401);
      const { click, read, until, el } = await open();
      await click('Tasks');
      await click('AWAITING_APPROVAL');
      await read();
      await click('Approve');
      const said = { STALE_VERSION: 'changed on the laptop', UNAUTHORIZED: 'did not take this decision' }[code]
        ?? 'It is not known whether this was done.';
      await until(() => expect(el.textContent).toContain(said));
      await tick(50);
      expect(calls('approvals.decide').length).toBe(1);
      if (code === 'OFFLINE') return;
      // The current state is loaded, and an approval has to be read again.
      await until(() => expect(calls('approvals.list').length).toBe(2));
      await until(() => expect((el.querySelector('ph-approval input') as HTMLInputElement).checked).toBe(false));
      expect(calls('approvals.decide').length).toBe(1);
    });

  it('says that the result is not known when the session ends after a decision', async () => {
    answers['approvals.decide'] = refuse('SESSION_ENDED', 401);
    const { click, read, text, el } = await open();
    await click('Tasks');
    await click('AWAITING_APPROVAL');
    await read();
    await click('Approve');
    await text('The session has ended. Sign in again. It is not known whether this was done.');
    expect(el.querySelector('ph-approval')).toBeNull();
    expect(calls('approvals.decide').length).toBe(1);
  });

  it('uses the same key for a task whose answer got lost, and a new one afterwards', async () => {
    let lost = true;
    answers['tasks.create'] = () => (lost ? refuse('TIMEOUT', 504) : task());
    const { click, fill, text, until } = await open();
    await click('Tasks');
    await fill('#task-instruction', 'Check');
    await click('Start task');
    await text('It is not known whether this was done.');
    expect(calls('tasks.create').length).toBe(1);
    lost = false;
    await click('Start task');
    await until(() => expect(calls('tasks.create').length).toBe(2));
    await click('Back to tasks');
    await fill('#task-instruction', 'Check');
    await click('Start task');
    await until(() => expect(calls('tasks.create').length).toBe(3));
    const [first, second, third] = calls('tasks.create').map((item) => item.headers['Idempotency-Key']);
    expect(second).toBe(first);
    expect(third).not.toBe(first);
  });

  it('answers a question and offers no reconciling', async () => {
    answers['tasks.read'] = task({
      status: 'NEEDS_USER_INPUT', pending_approval_ids: [], input_question: { question_id: EVIDENCE, text: 'Which lamp?' } });
    answers['tasks.resume'] = task();
    const { click, fill, until, el } = await open();
    await click('Tasks');
    await click('AWAITING_APPROVAL');
    await fill('#ph-answer', 'The left one');
    await click('Answer with fingerprint');
    await until(() => expect(calls('tasks.resume').length).toBe(1));
    expect(calls('tasks.resume')[0].body)
      .toEqual({ action: 'answer', expected_version: 3, question_id: EVIDENCE, answer: 'The left one' });
    expect(calls('tasks.resume')[0].headers['X-Studio-Confirmation']).toBe('token-1');
    expect(el.textContent!.toLowerCase()).not.toContain('reconcile');
  });

  it('offers a chat for a new plan also after a new sign-in in another tab', async () => {
    const times = { seconds_left: 4000, idle_seconds_left: 1800, stage: 5,
      chat_write: true, chat_create: true, chat_cloud: true };
    answers['remote.sign_in_start'] = { challenge: 'Y2g' };
    answers['remote.sign_in'] = { ...times, binding: 'c'.repeat(43) };
    answers['workflows.list'] = { items: [] };
    const { click, until, el } = await open();
    await click('Tasks');
    await click('Sign out');
    await click('Sign in with passkey');
    await click('Flows');
    await until(() => expect(el.querySelector('#ph-plan-chat')?.textContent).toContain('A chat'));
  });

  it.each(['sign-out', 'end of the period', 'removed phone'])(
    'sends and keeps nothing when the %s comes during the fingerprint', async (end) => {
      let finish!: (value: never) => void;
      vi.spyOn(device, 'usePasskey').mockImplementation(() => new Promise((resolve) => { finish = resolve as never; }));
      const { click, read, until, text, el, fixture } = await open();
      await click('Tasks');
      await click('AWAITING_APPROVAL');
      await read();
      await click('Approve');
      await until(() => expect(device.usePasskey).toHaveBeenCalled());
      if (end === 'sign-out') {
        await click('Sign out');
      } else if (end === 'removed phone') {
        answers['tasks.list'] = refuse('NOT_PAIRED', 401);
        answers['tasks.read'] = refuse('NOT_PAIRED', 401);
        await click('Refresh');
        await text('not paired');
      } else {
        answers['remote.session'] = refuse('REMOTE_OFF', 503);
        const now = Date.now();
        vi.spyOn(Date, 'now').mockReturnValue(now + 5_000_000);
        await tick(1100);
      }
      await until(() => expect(el.querySelector(STAGE5)).toBeNull());
      finish({ credential: 'a', client_data: 'b', authenticator_data: 'c', signature: 'd' } as never);
      await tick(50);
      fixture.detectChanges();
      expect(calls('approvals.decide')).toEqual([]);
      expect(el.textContent).not.toContain('lamp');
      vi.mocked(Date.now).mockRestore?.();
    });

  it('shows an unsafe approval as laptop only and never allows it', async () => {
    const { review: _, ...bare } = await review();
    answers['approvals.list'] = page([{ ...bare, laptop_only: true }]);
    const { click, text, button } = await open();
    await click('Tasks');
    await click('AWAITING_APPROVAL');
    await text('Review on the laptop.');
    expect(button('Approve')).toBeUndefined();
  });
});

describe('Coding from the phone page', () => {
  it('proposes, approves with the ids in the right places and only shows the changes', async () => {
    let state: Content = coding('awaiting_execution_approval', { approval: await codeReview() });
    answers['coding.list'] = { items: [] };
    answers['coding.read'] = () => state;
    answers['coding.create'] = state;
    answers['coding.approve'] = () => {
      state = coding('ready_for_review', { laptop_only: true, changes: [
        { path: 'a.py', kind: 'modify', unified_diff: '-a // 100\n+b // 100' }] });
      return state;
    };
    const { click, fill, read, text, button, el } = await open();
    await click('Coding');
    await fill('#ph-files', 'a.py\n\n  b/c.py ');
    await fill('ph-coding-proposal textarea', 'Fix it');
    await click('Create proposal');
    await read();
    await click('Approve');
    await text('Review only. Apply or roll back on the laptop.');
    expect(calls('coding.create')[0].body).toEqual({
      agent_id: 'codex', workspace_id: '12345678', goal: 'Fix it', target_paths: ['a.py', 'b/c.py'],
      verification_profile: 'unittest', requested_spend_cap_micro_usd: 50_000 });
    expect(calls('coding.create')[0].headers['Idempotency-Key']).toBeTruthy();
    const [approve] = calls('coding.approve');
    expect(approve.params).toEqual({ task_id: TASK });
    expect(approve.body).toMatchObject({ approval_id: APPROVAL, decision: 'approve', expected_version: 1 });
    expect(approve.body).not.toHaveProperty('task_id');
    expect(el.querySelector('pre')!.textContent).toContain('+b // 100');
    expect(button('Approve') ?? button('Apply') ?? button('Cancel task')).toBeUndefined();
  });

  function streams(...parts: (string | Response)[]) {
    answers['coding.events'] = () => {
      const next = parts.shift() ?? refuse('TOO_MANY_STREAMS', 429);
      return typeof next === 'string' ? new Response(next) : next;
    };
  }
  const event = (id: number, stage: string) => `id: ${id}\nevent: coding_progress\ndata: {"stage":"${stage}"}\n\n`;

  it('goes on after the last number, starts again after 409 and gives up after three failures', async () => {
    answers['coding.read'] = coding('running');
    streams(event(4, 'broker_started') + event(5, 'codex_started'), refuse('STREAM_RESYNC_REQUIRED'), event(9, 'running_tests'));
    const { click, el, fixture } = await open();
    await click('Coding');
    await click('Fix it');
    // The page waits for one second before each new stream.
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(el.textContent).toContain('Another stream is already open.');
    }, { timeout: 9000 });
    const cursors = calls('coding.events').map((item) => item.params['cursor']);
    expect(cursors).toEqual([undefined, 5, undefined, 9, 9, 9]);
    expect(el.textContent).toContain('running_tests');
    expect(el.textContent).not.toContain('codex_started');
    await tick(50);
    expect(calls('coding.events').length).toBe(6);
    await click('Follow progress again');
    await vi.waitFor(() => expect(calls('coding.events').length).toBeGreaterThan(6));
  }, 15_000);

  it('closes the stream when the task has ended, the tab changes or the session ends', async () => {
    for (const end of ['ended', 'tab', 'session']) {
      answers['coding.read'] = coding('running');
      answers['coding.events'] = () => new Response(new ReadableStream());
      TestBed.resetTestingModule();
      sent = [];
      sessionStorage.setItem('studio-binding', 'b'.repeat(43));
      const { click, until } = await open();
      await click('Coding');
      await click('Fix it');
      await until(() => expect(calls('coding.events').length).toBe(1));
      expect(calls('coding.events')[0].signal!.aborted).toBe(false);
      if (end === 'ended') answers['coding.read'] = coding('timed_out');
      await click({ ended: 'Refresh', tab: 'Status', session: 'Sign out' }[end]!);
      await until(() => expect(calls('coding.events')[0].signal!.aborted).toBe(true));
      await tick(30);
      expect(calls('coding.events').length).toBe(1);
    }
  });
});

describe('Research from the phone page', () => {
  const GRANT = {
    approval_ref: APPROVAL, binding_digest: 'd'.repeat(64), provider_id: 'tavily', max_search_requests: 1,
    max_search_credits: 1, monetary_micro_usd: 0, context_selection: 'Query only',
  };

  async function search() {
    answers['research.authorize'] = ({ body }: Sent) => ({
      ...GRANT, ...body, confirmed: undefined, expires_at: new Date(Date.now() + 60_000).toISOString() });
    answers['research.run'] = { status: 'answered', evidence_id: EVIDENCE,
      citations: [{ citation_id: 'src-1', trust: 'UNTRUSTED' }, { citation_id: 'src-2', trust: 'UNTRUSTED' }] };
    const view = await open();
    await view.click('A chat');
    await view.fill('#ph-query', 'typing');
    await view.click('Review search');
    const agree = async () => {
      await view.until(() => expect(view.el.querySelector('ph-research-approval input')).toBeTruthy());
      (view.el.querySelector('ph-research-approval input') as HTMLElement).click();
    };
    await agree();
    await view.click('Approve research');
    await view.text('Authorized search');
    expect(calls('research.run')).toEqual([]);
    await agree();
    return view;
  }

  it('uses the first fingerprint for the approved search, once', async () => {
    const { click, until } = await search();
    await click('Run reviewed search');
    await until(() => expect(calls('research.run').length).toBe(1));
    const [ask] = calls('research.authorize');
    const [run] = calls('research.run');
    expect(ask.body).toEqual({ query: 'typing', expected_revision: 7, allowed_domains: [],
      allowed_origins: ['https://docs.python.org', 'https://peps.python.org'], max_search_results: 3,
      max_pages_to_fetch: 1, max_https_requests: 2, confirmed: true });
    const { confirmed, max_https_requests, ...rest } = ask.body!;
    expect([confirmed, max_https_requests]).toEqual([true, 2]);
    expect(run.body).toEqual({ ...rest, approval_ref: APPROVAL, binding_digest: GRANT.binding_digest });
    expect(run.headers['X-Studio-Confirmation']).toBe(ask.headers['X-Studio-Confirmation']);
    expect(device.usePasskey).toHaveBeenCalledTimes(1);
  });

  it('asks for a new fingerprint when the first one is too old, and keeps nothing after a failure', async () => {
    const { click, until, text, el } = await search();
    answers['research.run'] = refuse('TIMEOUT', 504);
    const now = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(now + 51_000);
    await click('Run reviewed search');
    await until(() => expect(calls('research.run').length).toBe(1));
    vi.mocked(Date.now).mockRestore();
    expect(device.usePasskey).toHaveBeenCalledTimes(2);
    expect(calls('remote.confirm_start')[1].body!['operation']).toBe('research.run');
    expect(calls('research.run')[0].headers['X-Studio-Confirmation']).toBe('token-2');
    await text('It is not known whether this was done.');
    expect(el.querySelector('ph-research-approval')).toBeNull();
  });

  it.each(['same', 'price', 'sources'])('summarises only what was reviewed: %s', async (kind) => {
    answers['research.select'] = { citation_ids: ['src-2'] };
    answers['research.consent'] = {
      consent_id: APPROVAL, synthesis_digest: 'e'.repeat(64), provider: 'cloud', model: 'one',
      max_reservation_micro_usd: kind === 'price' ? 701 : 700, citation_ids: kind === 'sources' ? ['src-1'] : ['src-2'] };
    answers['research.synthesize'] = { status: 'answered', citations: [] };
    const { click, fill, text, until } = await search();
    await click('Run reviewed search');
    await fill('#ph-question', 'What is new?');
    await fill('#ph-summary-model', 'cloud-one');
    await click('Review summary');
    await text('Send the text of these sources to cloud · one');
    await text('700 micro-USD');
    await text(`Sources src-2 of evidence ${EVIDENCE}`);
    await click('Confirm with fingerprint');
    const sources = { evidence_id: EVIDENCE, citation_ids: ['src-2'], question: 'What is new?', expected_revision: 7 };
    await until(() => expect(calls('research.consent').length).toBe(1));
    expect(calls('research.consent')[0].body).toEqual({
      ...sources, profile_key: 'cloud-one', max_reservation_micro_usd: 700, confirmed: true });
    if (kind !== 'same') {
      await text('Review the message and confirm again.');
      expect(calls('research.synthesize')).toEqual([]);
      return;
    }
    await until(() => expect(calls('research.synthesize').length).toBe(1));
    expect(calls('research.synthesize')[0].body).toEqual({
      ...sources, provider_profile: 'cloud-one', consent_id: APPROVAL, synthesis_digest: 'e'.repeat(64) });
    expect(calls('research.synthesize')[0].headers['X-Studio-Confirmation']).toBe('token-2');
  });
});

describe('Workflows from the phone page', () => {
  it('prepares a plan with one request id and starts the reviewed revision', async () => {
    let lost = true;
    answers['workflows.create'] = () => (lost ? refuse('TIMEOUT', 504) : flow('preview'));
    answers['workflows.advance'] = flow('waiting');
    const { click, fill, text, until } = await open();
    await click('Flows');
    await fill('#ph-plan-chat', CHAT);
    await fill('#ph-goal', 'Compare');
    await click('Prepare plan');
    await text('It is not known whether this was done.');
    lost = false;
    await click('Prepare plan');
    await text('What changed?');
    const [first, second] = calls('workflows.create').map((item) => item.body!);
    expect(first).toEqual({ request_id: expect.any(String), conversation_id: CHAT, objective: 'Compare', mode: 'action' });
    expect(second).toEqual(first);
    await click('Start reviewed plan');
    await until(() => expect(calls('workflows.advance').length).toBe(1));
    expect(calls('workflows.advance')[0]).toMatchObject({ params: { identifier: FLOW }, body: { revision: 4 } });
  });

  it('changes the text of a step and keeps the order of the plan', async () => {
    answers['workflows.edit'] = flow('preview', { revision: 5 });
    const { click, fill, until } = await open();
    await click('Flows');
    await click('Compare');
    await click('Change the plan');
    await fill('#ph-step-1', 'Only the new syntax');
    await fill('#ph-writer', '0');
    await click('Save changes');
    await until(() => expect(calls('workflows.edit').length).toBe(1));
    expect(calls('workflows.edit')[0].body).toEqual({ revision: 4, provider: 'cloud', model: 'two', steps: [
      { action: 'research', instruction: 'typing', depends_on: [] },
      { action: 'synthesize', instruction: 'Only the new syntax', depends_on: [0] }] });
  });

  it('shows the whole planning request before the fingerprint', async () => {
    answers['workflows.plan_review'] = { provider: 'cloud', model: 'one', conversation_revision: 7,
      context_digest: 'f'.repeat(64), max_reservation_micro_usd: 700, messages: [{ role: 'user', text: 'The exact request' }] };
    answers['workflows.plan'] = flow('preview');
    const { click, fill, text, until, el } = await open();
    await click('Flows');
    await click('Compare');
    await fill('#ph-planner', 'cloud-one');
    expect(el.textContent).not.toContain('Not usable');
    await click('Review request');
    await text('The exact request');
    await text('700 micro-USD');
    expect(device.usePasskey).not.toHaveBeenCalled();
    await click('Confirm with fingerprint');
    await until(() => expect(calls('workflows.plan').length).toBe(1));
    expect(calls('workflows.plan')[0].body).toEqual({ revision: 4, conversation_revision: 7, profile_key: 'cloud-one',
      confirmed: true, review_digest: 'f'.repeat(64) });
    expect(calls('workflows.plan')[0].headers['X-Studio-Confirmation']).toBe('token-1');
  });

  it('cannot start a plan that the phone may not show completely', async () => {
    answers['workflows.read'] = { ...flow('preview'), laptop_only: true };
    const { click, text, button } = await open();
    await click('Flows');
    await click('Compare');
    await text('Review on the laptop.');
    expect(button('Start reviewed plan') ?? button('Change the plan')).toBeUndefined();
  });

  it('gives the waiting step its workflow, and opens a linked coding task', async () => {
    answers['workflows.read'] = flow('waiting');
    const step = { workflow_id: FLOW, revision: 4, action: 'code', ready: true, query: '', origins: [], evidence_id: null,
      question: '', profile_key: null, workspace_id: '12345678', workspace_name: 'demo', goal: 'Use the new syntax',
      agent_id: 'codex', verification_profile: 'unittest', max_cost_micro_usd: 40_000, files: ['a.py'],
      selected_citation_ids: [], citations: [], task: null };
    answers['workflows.handoff'] = step;
    answers['coding.create'] = coding('awaiting_execution_approval');
    answers['coding.read'] = coding('awaiting_execution_approval', { approval: await codeReview() });
    const { click, text } = await open();
    await click('Flows');
    await click('Compare');
    await click('Review next step');
    await click('Create proposal');
    await text('Review the action');
    expect(calls('coding.create')[0]).toMatchObject({ params: { workflow_id: FLOW }, body: {
      goal: 'Use the new syntax', target_paths: ['a.py'], requested_spend_cap_micro_usd: 40_000 } });
    expect(calls('coding.read')[0].params).toEqual({ task_id: TASK });
  });
});
