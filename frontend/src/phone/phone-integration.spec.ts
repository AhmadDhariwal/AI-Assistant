import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Device, DeviceService } from './device';
import { MessageView, TurnView } from './models';
import { PhoneComponent } from './phone.component';

const TIMES = { seconds_left: 40_000, idle_seconds_left: 1800 };
const STAGE3 = { ...TIMES, stage: 3, chat_write: false, chat_create: false, chat_cloud: false };
const STAGE4 = { ...TIMES, stage: 4, chat_write: true, chat_create: true, chat_cloud: true };
const STATUS = {
  stop_active: false, stop_generation: 1, active_local_executions: 0, unresolved_local_executions: 0,
  queued_tasks: 0, month_utc: '2026-12', ceiling_micro_usd: 1, monthly_budget_micro_usd: 1,
  safety_reserve_micro_usd: 1, settled_micro_usd: 0, held_micro_usd: 0, available_micro_usd: 1, budget_status: 'ok',
};
const CHAT = '00000000-0000-4000-8000-000000000001';
const OTHER = '00000000-0000-4000-8000-000000000002';
const CLOUD = {
  profile_key: 'cloud-1', provider: 'openai', model: 'm-1', label: 'Cloud', kind: 'cloud',
  max_reservation_micro_usd: 50_000, price_expired: false, price_expires_at: null,
};
type Call = { path: string; headers: Record<string, string>; params: Record<string, unknown>; body: Record<string, unknown> | null };
type Reply = [number, unknown] | Response | 'no answer';

let saved: Device | undefined;
let device: DeviceService;
let sent: Call[];
let answers: Record<string, (call: Call) => Reply>;
/** The laptop's chat. Tests change it as another program or the laptop's page would. */
let chat: { revision: number; messages: MessageView[]; active: TurnView | null };

const refusal = (status: number, code: string): Reply => [status, { error: { code } }];
const calls = (name: string) => sent.filter((item) => item.path === `/v1/op/${name}`);
const message = (sequence: number, role: 'user' | 'assistant', content: string): MessageView => ({
  id: `m-${sequence}`, sequence, role, content, disposition: 'complete', provider: null, model: null, linked_task_id: null,
});
const turn = (state = 'GENERATING'): TurnView => ({
  turn_id: 't-1', user_message_id: 'u-1', state, conversation_revision: chat.revision, linked_task_id: null,
});

function events(...parts: string[]): Response {
  return new Response(parts.join(''), { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}
const text = (id: number, value: string) => `id: ${id}\nevent: text_delta\ndata: {"text": "${value}"}\n\n`;
const done = (id: number) => `id: ${id}\nevent: done\ndata: {"status": "completed"}\n\n`;

async function serve(target: RequestInfo | URL, options?: RequestInit): Promise<Response> {
  const path = String(target);
  const { params, body } = JSON.parse(String(options?.body ?? '{}'));
  const call = { path, headers: (options?.headers ?? {}) as Record<string, string>, params, body };
  sent.push(call);
  const answer = answers[path]?.(call) ?? 'no answer';
  if (answer === 'no answer') throw new TypeError('offline');
  return answer instanceof Response ? answer : new Response(JSON.stringify(answer[1]), { status: answer[0] });
}

async function render() {
  await TestBed.configureTestingModule({
    imports: [PhoneComponent], providers: [{ provide: DeviceService, useValue: device }],
  }).compileComponents();
  const fixture = TestBed.createComponent(PhoneComponent);
  const el = fixture.nativeElement as HTMLElement;
  const page = fixture.componentInstance;
  const until = (wanted: string) => vi.waitFor(() => {
    fixture.detectChanges();
    expect(el.textContent).toContain(wanted);
  }, { timeout: 4000 });
  const button = (wanted: string) => {
    fixture.detectChanges();
    return [...el.querySelectorAll('button')].find((item) => item.textContent?.trim() === wanted);
  };
  const click = (wanted: string) => {
    const found = button(wanted);
    expect(found, `button "${wanted}"`).toBeTruthy();
    found!.click();
  };
  return { fixture, el, page, until, button, click };
}

async function openedChat() {
  const run = await render();
  await run.until('New chat');
  await run.page.openChat(CHAT);
  await run.until('Revision');
  return run;
}

beforeEach(async () => {
  sent = [];
  chat = { revision: 1, messages: [], active: null };
  sessionStorage.clear();
  sessionStorage.setItem('studio-binding', 'b'.repeat(43));
  history.replaceState(null, '', '/');
  vi.stubGlobal('isSecureContext', true);
  vi.stubGlobal('PublicKeyCredential', class {});
  vi.stubGlobal('indexedDB', {});
  answers = {
    '/v1/status': () => [200, { connected: true }],
    '/v1/op/remote.session': () => [200, STAGE4],
    '/v1/op/system.status': () => [200, STATUS],
    '/v1/op/remote.models': () => [200, { mock: true, explicit_selection: false, models: [], expired_models: [] }],
    '/v1/op/chats.list': () => [200, { items: [], total: 0, limit: 20, offset: 0 }],
    '/v1/op/chats.read': ({ params }) => {
      const limit = params['limit'] as number;
      const after = params['after'] as number | undefined;
      const found = after === undefined
        ? chat.messages.slice(-limit)
        : chat.messages.filter((item) => item.sequence > after).slice(0, limit);
      return [200, {
        id: params['conversation_id'], title: 'Chat', state: 'OPEN', revision: chat.revision,
        created_at: '', updated_at: '', messages: found, active_turn: chat.active,
      }];
    },
  };
  vi.stubGlobal('fetch', vi.fn<typeof fetch>(serve));
  device = new DeviceService();
  saved = { key: (await device.newKey()).key, passkey: 'cGFzc2tleQ', counter: 1 };
  vi.spyOn(device, 'load').mockImplementation(async () => saved);
  vi.spyOn(device, 'save').mockImplementation(async (value) => { saved = value; });
  vi.spyOn(device, 'forget').mockImplementation(async () => { saved = undefined; });
  vi.spyOn(device, 'next').mockImplementation(async () => ({ key: saved!.key, counter: ++saved!.counter }));
  vi.spyOn(device, 'rememberStop').mockImplementation(async (ready) => {
    if (saved) saved = { ...saved, stop: ready };
  });
  vi.spyOn(device, 'usePasskey').mockResolvedValue({ credential: 'cGFzc2tleQ', client_data: 'Yw', authenticator_data: 'YQ', signature: 'cw' });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
  localStorage.clear();
});

describe('Emergency Stop button', () => {
  it('is not shown before the laptop has said that it works', async () => {
    sessionStorage.clear();
    const { until, button } = await render();
    await until('Sign in with passkey');
    expect(button('Emergency Stop')).toBeUndefined();
    TestBed.resetTestingModule();
    delete answers['/v1/status'];
    const offline = await render();
    await offline.until('Laptop offline');
    expect(offline.button('Emergency Stop')).toBeUndefined();
  });

  it('stays hidden in Stage 2', async () => {
    answers['/v1/op/remote.session'] = () => [200, TIMES];
    const { until, button } = await render();
    await until('Test stream');
    expect(button('Emergency Stop')).toBeUndefined();
    expect(saved?.stop).toBeFalsy();
  });

  it('is remembered on the phone, works after the session, and is cleared with the phone', async () => {
    answers['/v1/op/remote.session'] = () => [200, STAGE3];
    const first = await render();
    await first.until('Studio phone');
    expect(first.button('Emergency Stop')).toBeTruthy();
    await vi.waitFor(() => expect(saved?.stop).toBe(true));

    // Another start of the page, with an ended session, and then with no answer at all.
    TestBed.resetTestingModule();
    sessionStorage.clear();
    const second = await render();
    await second.until('Sign in with passkey');
    expect(second.button('Emergency Stop')).toBeTruthy();
    TestBed.resetTestingModule();
    delete answers['/v1/status'];
    const third = await render();
    await third.until('Laptop offline');
    expect(third.button('Emergency Stop')).toBeTruthy();

    TestBed.resetTestingModule();
    answers['/v1/status'] = () => [200, {}];
    answers['/v1/op/remote.sign_in_start'] = () => refusal(409, 'NOT_PAIRED');
    const fourth = await render();
    await fourth.until('Sign in with passkey');
    fourth.click('Sign in with passkey');
    await fourth.until('has removed this phone');
    expect(fourth.button('Emergency Stop')).toBeUndefined();
    expect(saved).toBeUndefined();
  });

  it('says how long the laptop took', async () => {
    const { until, click } = await render();
    await until('Emergency Stop');
    const clock = vi.spyOn(performance, 'now').mockReturnValue(1000);
    answers['/v1/emergency-stop'] = () => {
      clock.mockReturnValue(3400);
      return [200, { ...STATUS, stop_active: true, stop_generation: 2, cancellation_requested_count: 1 }];
    };
    click('Emergency Stop');
    await until('Confirm stop');
    click('Confirm stop');
    await until('Emergency Stop confirmed by the laptop after 2.4 seconds (generation 2)');
    clock.mockRestore();
  });

  it('is there while the page is still connecting', async () => {
    saved = { ...saved!, stop: true };
    let answer!: (value: Response) => void;
    vi.mocked(fetch).mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    const { until, button } = await render();
    await until('Connecting to the laptop');
    await vi.waitFor(() => expect(button('Emergency Stop')).toBeTruthy());
    answer(new Response('{}'));
    await until('Studio phone');
  });

  it('disappears when the laptop goes back to Stage 2', async () => {
    saved = { ...saved!, stop: true };
    answers['/v1/op/remote.session'] = () => [200, TIMES];
    const { until, button } = await render();
    await until('Test stream');
    expect(button('Emergency Stop')).toBeUndefined();
    await vi.waitFor(() => expect(saved?.stop).toBe(false));
  });
});

describe('Long chats', () => {
  beforeEach(() => {
    chat.messages = Array.from({ length: 120 }, (_, index) => message(index + 1, index % 2 ? 'assistant' : 'user', `Text ${index + 1}.`));
    chat.revision = 60;
  });

  it('shows the newest messages first and older ones on demand', async () => {
    const { el, page, until, button, click } = await openedChat();
    expect(calls('chats.read')[0].params).toEqual({ conversation_id: CHAT, limit: 50 });
    await until('Text 120.');
    expect(page.activeChat()!.messages.map((item) => item.sequence)[0]).toBe(71);
    expect(button('Load newer messages')).toBeUndefined();
    click('Load older messages');
    await until('Text 21.');
    click('Load older messages');
    await until('Text 1.');
    expect(page.activeChat()!.messages.map((item) => item.sequence)).toEqual(Array.from({ length: 120 }, (_, i) => i + 1));
    expect(button('Load older messages')).toBeUndefined();
    expect(el.textContent!.indexOf('Text 1.')).toBeLessThan(el.textContent!.indexOf('Text 120.'));
  });

  it('keeps the older messages that are already shown when it loads again', async () => {
    const { page, until, click } = await openedChat();
    click('Load older messages');
    await until('Text 21.');
    chat.messages.push(message(121, 'user', 'New one'));
    click('Refresh');
    await until('New one');
    expect(page.activeChat()!.messages.map((item) => item.sequence)).toEqual(Array.from({ length: 101 }, (_, i) => i + 21));
  });

  it('shows a sent message and its answer', async () => {
    const { page, until, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => {
      chat.messages.push(message(121, 'user', 'My question'), message(122, 'assistant', 'The answer'));
      chat.revision += 2;
      return [200, turn('COMPLETED')];
    };
    page.setDraft('My question');
    click('Send');
    await until('The answer');
    await until('My question');
  });
});

describe('A message whose result is not known', () => {
  async function lost(happens: () => void, shows = 'Check status') {
    const run = await openedChat();
    answers['/v1/op/chats.send'] = () => { happens(); return 'no answer'; };
    run.page.setDraft('Pay the bill');
    run.click('Send');
    await run.until('Laptop offline');
    run.click('Try again');
    await run.until(shows);
    return run;
  }

  it('is not called sent because of a rename or a message from the laptop', async () => {
    const { page, until, click } = await lost(() => {
      chat.revision = 3;
      chat.messages.push(message(1, 'user', 'From the laptop'));
    });
    click('Check status');
    await until('was not sent');
    expect(page.draft()).toBe('Pay the bill');
    expect(calls('chats.send').length).toBe(1);
  });

  it('is found by its text', async () => {
    const { page, button } = await lost(() => {
      chat.revision = 3;
      chat.messages.push(message(1, 'user', 'Pay the bill'), message(2, 'assistant', 'Paid.'));
    }, 'Paid.');
    expect(page.draft()).toBe('');
    expect(button('Check status')).toBeUndefined();
    expect(calls('chats.send').length).toBe(1);
  });

  it('is looked for before the same text can be sent again', async () => {
    const { page, until, click } = await openedChat();
    chat.messages.push(message(1, 'user', 'Pay the bill'));
    await page.openChat(CHAT);
    answers['/v1/op/chats.send'] = () => {
      chat.revision = 3;
      chat.messages.push(message(2, 'user', 'Pay the bill'));
      return refusal(504, 'TIMEOUT');
    };
    page.setDraft('Pay the bill');
    click('Send');
    await until('Check status');
    click('Send');
    await vi.waitFor(() => expect(page.draft()).toBe(''));
    expect(calls('chats.send').length).toBe(1);
    await until('Pay the bill');
  });

  it('is still known after the chat was closed, and does not go to another chat', async () => {
    const { page, until, click } = await lost(() => undefined);
    click('Back to chats');
    await page.openChat(OTHER);
    expect(page.draft()).toBe('');
    page.closeChat();
    await page.openChat(CHAT);
    await until('Check status');
    expect(page.draft()).toBe('Pay the bill');
    click('Check status');
    await until('was not sent');
    // The second try uses the same key, so that the laptop can never store it twice.
    answers['/v1/op/chats.send'] = () => [200, turn('COMPLETED')];
    click('Send');
    await vi.waitFor(() => expect(calls('chats.send').length).toBe(2));
    const [one, two] = calls('chats.send').map((item) => item.headers['Idempotency-Key']);
    expect(two).toBe(one);
  });

  it.each([[504, 'TIMEOUT'], [503, 'CANCELLED'], [503, 'REMOTE_OFF'], [500, 'INTERNAL_ERROR']])('also counts %i %s as not known', async (status, code) => {
    const { fixture, page, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => refusal(status, code);
    page.setDraft('Pay the bill');
    click('Send');
    await vi.waitFor(() => expect(page.pendingRetryHint()).not.toBe(''));
    fixture.detectChanges();
    expect(page.draft()).toBe('Pay the bill');
  });
});

describe('An open chat after the connection was lost', () => {
  it('is loaded again, so that a message that was sent can be seen', async () => {
    answers['/v1/op/chats.send'] = () => {
      chat = { revision: 2, messages: [message(1, 'user', 'In a tunnel')], active: null };
      delete answers['/v1/op/chats.read'];
      return [200, turn('COMPLETED')];
    };
    const read = answers['/v1/op/chats.read'];
    const { page, until, click, el } = await openedChat();
    page.setDraft('In a tunnel');
    await page.submitMessage();
    await until('Laptop offline');
    answers['/v1/op/chats.read'] = read;
    click('Try again');
    await until('In a tunnel');
    expect(el.querySelector('.ph-messages')!.textContent).toContain('In a tunnel');
    expect(calls('chats.send')).toHaveLength(1);
  });

  it('follows a reply that is still running and keeps the text being written', async () => {
    const { page, until, click } = await openedChat();
    page.setDraft('Half a sentence');
    delete answers['/v1/op/chats.read'];
    await page.openChat(CHAT);
    await until('Laptop offline');
    chat = { revision: 2, messages: [message(1, 'user', 'From the laptop')], active: turn() };
    answers['/v1/op/chats.read'] = ({ params }) => [200, {
      id: params['conversation_id'], title: 'Chat', state: 'OPEN', revision: 2,
      created_at: '', updated_at: '', messages: chat.messages, active_turn: chat.active,
    }];
    answers['/v1/op/chats.events'] = () => events(text(1, 'Still '), text(2, 'going'));
    click('Try again');
    await until('Still going');
    expect(page.draft()).toBe('Half a sentence');
  });
});

describe('A long reply', () => {
  it('goes on after the stream limit, from the last position and with the text so far', async () => {
    const { page, until, click } = await openedChat();
    const parts = [
      () => events(text(1, 'One '), text(2, 'two ')),
      () => events(text(3, 'three ')),
      () => {
        chat.active = null;
        chat.revision = 3;
        chat.messages.push(message(2, 'assistant', 'One two three four'));
        return events(text(4, 'four'), done(5));
      },
    ];
    const live: string[] = [];
    answers['/v1/op/chats.events'] = () => {
      live.push(page.liveReply());
      return parts[Math.min(live.length, parts.length) - 1]();
    };
    answers['/v1/op/chats.send'] = () => {
      chat.revision = 2;
      chat.messages.push(message(1, 'user', 'Tell me'));
      chat.active = turn();
      return [200, turn('QUEUED')];
    };
    page.setDraft('Tell me');
    click('Send');
    await until('Tell me');
    await vi.waitFor(() => expect(live.length).toBe(3), { timeout: 6000 });
    expect(live).toEqual(['', 'One two ', 'One two three ']);
    expect(calls('chats.events').map((item) => item.params['cursor'])).toEqual([0, 2, 3]);
    await until('One two three four');
    expect(page.liveTurnId()).toBeNull();
    expect(page.message()).toBe('');
  }, 10_000);

  it('starts again at the oldest kept part when the position is too old', async () => {
    chat.messages = [message(1, 'user', 'Tell me')];
    chat.active = turn();
    const { page } = await openedChat();
    await vi.waitFor(() => expect(calls('chats.events').length).toBe(1));
    answers['/v1/op/chats.events'] = ({ params }) => {
      if ('cursor' in params) return refusal(409, 'STREAM_RESYNC_REQUIRED');
      chat.active = null;
      return events(text(90, 'late'), done(91));
    };
    await vi.waitFor(() => expect(page.liveTurnId()).toBeNull(), { timeout: 6000 });
    expect('cursor' in calls('chats.events').at(-1)!.params).toBe(false);
  }, 10_000);

  it('gives up after repeated failures and says so', async () => {
    chat.messages = [message(1, 'user', 'Tell me')];
    chat.active = turn();
    const { page } = await openedChat();
    await vi.waitFor(() => expect(page.message()).toContain('Reply stream interrupted'), { timeout: 8000 });
    expect(calls('chats.events').length).toBeLessThan(5);
  }, 12_000);
});

describe('A cloud message', () => {
  beforeEach(() => {
    answers['/v1/op/remote.models'] = () => [200, { mock: false, explicit_selection: false, models: [CLOUD], expired_models: [] }];
    answers['/v1/op/chats.consent_review'] = ({ body }) => [200, {
      provider: 'openai', model: 'm-1', conversation_revision: chat.revision, context_digest: 'a'.repeat(64),
      max_reservation_micro_usd: 50_000, messages: [{ role: 'user', text: body!['text'] }],
    }];
    answers['/v1/op/remote.confirm_start'] = () => [200, { challenge: 'Y2g', expires_in: 60 }];
    answers['/v1/op/remote.confirm'] = () => [200, { confirmation: 'tok', expires_in: 60 }];
    answers['/v1/op/chats.consent'] = () => [200, { consent_id: 'c-1', context_digest: 'a'.repeat(64) }];
  });

  it.each(['chats.consent', 'chats.send'])('shows the review again after a 410 at %s and asks for a new fingerprint', async (step) => {
    const { page, until, click } = await openedChat();
    const good = answers[`/v1/op/${step}`] ?? (() => [200, turn('COMPLETED')] as Reply);
    answers['/v1/op/chats.send'] = () => [200, turn('COMPLETED')];
    answers[`/v1/op/${step}`] = () => refusal(410, 'CONSENT_EXPIRED');
    page.setDraft('Hello cloud');
    click('Review & send');
    await until('Review cloud message');
    click('Confirm with fingerprint');
    await until('The approval expired');
    await until('Review cloud message');
    await vi.waitFor(() => expect(page.chatBusy()).toBe(false));
    expect(calls('chats.consent_review').length).toBe(2);
    expect(page.draft()).toBe('Hello cloud');
    expect(device.usePasskey).toHaveBeenCalledTimes(1);
    answers[`/v1/op/${step}`] = good;
    click('Confirm with fingerprint');
    await vi.waitFor(() => expect(page.draft()).toBe(''));
    expect(device.usePasskey).toHaveBeenCalledTimes(2);
  });

  it('keeps the review when the fingerprint was cancelled', async () => {
    const { page, until, click } = await openedChat();
    vi.mocked(device.usePasskey).mockRejectedValueOnce(new DOMException('', 'NotAllowedError'));
    page.setDraft('Hello cloud');
    click('Review & send');
    await until('Review cloud message');
    click('Confirm with fingerprint');
    await until('The passkey was not used');
    await until('Review cloud message');
    expect(calls('chats.send').length).toBe(0);
  });

  it('closes the review when the text changes', async () => {
    const { page, until, click } = await openedChat();
    page.setDraft('Hello cloud');
    click('Review & send');
    await until('Review cloud message');
    page.setDraft('Hello cloud, changed');
    expect(page.pendingReview()).toBeNull();
  });

  it('is never sent again by itself after a lost answer', async () => {
    const { page, until, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => { chat.revision = 2; return 'no answer'; };
    page.setDraft('Hello cloud');
    click('Review & send');
    await until('Review cloud message');
    click('Confirm with fingerprint');
    await until('Laptop offline');
    click('Try again');
    await until('Check status');
    click('Check status');
    await until('was not sent');
    expect(page.draft()).toBe('Hello cloud');
    expect(calls('chats.send').length).toBe(1);
  });
});

describe('Small things', () => {
  it('asks for a model whenever the laptop has a list of them', async () => {
    answers['/v1/op/remote.models'] = () => [200, { mock: true, explicit_selection: true, models: [CLOUD], expired_models: [] }];
    const { page, until, click } = await openedChat();
    page.setDraft('Hi');
    click('Send');
    await until('Choose a model before sending');
    expect(calls('chats.send').length).toBe(0);
  });

  it('shows the new end time after it changed', async () => {
    let left = 1700;
    answers['/v1/op/remote.session'] = () => [200, { ...STAGE3, seconds_left: left }];
    const { page, until } = await render();
    await until('Remote access and remote Emergency Stop end at');
    const before = page.endClock();
    left = 1100;
    await page.refreshStatus();
    await vi.waitFor(() => expect(page.endClock()).not.toBe(before));
  });

  it('makes request keys only from the secure random source', async () => {
    const weak = vi.spyOn(Math, 'random');
    vi.stubGlobal('crypto', {
      subtle: crypto.subtle, getRandomValues: crypto.getRandomValues.bind(crypto), randomUUID: undefined,
    });
    answers['/v1/op/chats.create'] = () => [200, { id: CHAT, title: '', state: 'OPEN', revision: 1, created_at: '', updated_at: '' }];
    const { until, click } = await render();
    await until('New chat');
    weak.mockClear();
    click('New chat');
    await vi.waitFor(() => expect(calls('chats.create').length).toBe(1));
    expect(calls('chats.create')[0].headers['Idempotency-Key']).toMatch(/^[A-Za-z0-9_-]{16,}$/);
    expect(weak).not.toHaveBeenCalled();
  });
});

// What the independent review found (docs/phase-4/P4_INTEGRATION.md, "Review").

type Gate = (reply?: Reply) => void;

/** The next request to ``path`` waits until the test lets it go on. */
function held(path: string): Promise<Gate> {
  const normal = vi.mocked(fetch).getMockImplementation()!;
  return new Promise((got) => {
    let used = false;
    vi.mocked(fetch).mockImplementation(async (target, options) => {
      if (target !== path || used) return normal(target, options);
      used = true;
      const reply = await new Promise<Reply | undefined>((release) => got(release));
      const answer = await normal(target, options);
      if (reply === 'no answer') throw new TypeError('offline');
      return answer;
    });
  });
}

/** From now on, nothing answers and nothing fails: Windows drops the packets. */
function silent(...paths: string[]): Promise<void> {
  const normal = vi.mocked(fetch).getMockImplementation()!;
  let arrived!: () => void;
  const started = new Promise<void>((resolve) => { arrived = resolve; });
  vi.mocked(fetch).mockImplementation((target, options) => {
    if (paths.length && !paths.includes(String(target))) return normal(target, options);
    arrived();
    return new Promise((_, refuse) =>
      options?.signal?.addEventListener('abort', () => refuse(new DOMException('', 'AbortError'))));
  });
  return started;
}

const idle = (page: PhoneComponent) => vi.waitFor(() => expect(page.chatBusy()).toBe(false));
const stored = (content: string) => (): Reply => {
  chat.messages.push(message(chat.messages.length + 1, 'user', content));
  chat.revision += 1;
  return [200, turn('COMPLETED')];
};
const reviewOf = (value: unknown) => ({
  provider: 'openai', model: 'm-1', conversation_revision: 1, context_digest: 'a'.repeat(64),
  max_reservation_micro_usd: 1, messages: [{ role: 'user', text: value }],
});
const withModels = (...models: unknown[]) => (): Reply =>
  [200, { mock: false, explicit_selection: false, expired_models: [], models }];

describe('A laptop that does not answer at all', () => {
  it('is called offline after a short time', async () => {
    const { page } = await openedChat();
    vi.useFakeTimers();
    try {
      const started = silent();
      void page.begin();
      await started;
      await vi.advanceTimersByTimeAsync(16_000);
      expect(page.view()).toBe('offline');
      expect(page.busy()).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it('ends the wait for Emergency Stop and says that it is not confirmed', async () => {
    const { page } = await openedChat();
    vi.useFakeTimers();
    try {
      const started = silent('/v1/emergency-stop');
      void page.confirmEmergencyStop();
      await started;
      await vi.advanceTimersByTimeAsync(11_000);
      expect(page.stopBusy()).toBe(false);
      expect(page.stopBanner()?.kind).toBe('unconfirmed');
      expect(page.stopBanner()?.text).toContain('Check the laptop directly');
    } finally {
      vi.useRealTimers();
    }
  });

  it('leaves the result of a write open, after longer than the laptop itself works on it', async () => {
    const { page } = await openedChat();
    vi.useFakeTimers();
    try {
      const started = silent('/v1/op/chats.send');
      page.setDraft('Is it there?');
      void page.submitMessage();
      await started;
      await vi.advanceTimersByTimeAsync(31_000);
      expect(page.chatBusy()).toBe(true);
      await vi.advanceTimersByTimeAsync(15_000);
      expect(page.chatBusy()).toBe(false);
      expect(page.pendingRetryHint()).toContain('Check status');
      expect(page.draft()).toBe('Is it there?');
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not limit a reply that is already running', async () => {
    chat.active = turn();
    let control!: ReadableStreamDefaultController<Uint8Array>;
    answers['/v1/op/chats.events'] = () => new Response(
      new ReadableStream({ start: (value) => { control = value; } }), { status: 200 },
    );
    // Before the request, so that its own time limit runs on this clock too.
    vi.useFakeTimers();
    try {
      const { page } = await openedChat();
      await vi.waitFor(() => expect(control).toBeTruthy());
      const options = vi.mocked(fetch).mock.calls.find((item) => item[0] === '/v1/op/chats.events')![1];
      await vi.advanceTimersByTimeAsync(100_000);
      expect(options?.signal?.aborted).toBeFalsy();
      control.enqueue(new TextEncoder().encode(text(1, 'late')));
      await vi.waitFor(() => expect(page.liveReply()).toBe('late'));
      page.closeChat();
      expect(options?.signal?.aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('The list of models', () => {
  it('always shows the model that is used', async () => {
    const LOCAL = { ...CLOUD, profile_key: 'local-1', kind: 'local', label: 'Local' };
    answers['/v1/op/remote.models'] = withModels(LOCAL, CLOUD);
    const { page, el, fixture, click, until } = await openedChat();
    const shown = () => {
      fixture.detectChanges();
      return (el.querySelector('#ph-model') as HTMLSelectElement).value;
    };
    await vi.waitFor(() => expect(shown()).toBe('local-1'));
    const select = el.querySelector('#ph-model') as HTMLSelectElement;
    select.value = 'cloud-1';
    select.dispatchEvent(new Event('change'));
    expect([shown(), page.selectedProfile()]).toEqual(['cloud-1', 'cloud-1']);
    click('Back to chats');
    fixture.detectChanges();
    await page.openChat(OTHER);
    await until('Revision');
    expect([shown(), page.selectedProfile()]).toEqual(['cloud-1', 'cloud-1']);
  });
});

describe('A send that takes some time', () => {
  it('does not erase what is typed meanwhile', async () => {
    const { page, click } = await openedChat();
    answers['/v1/op/chats.send'] = stored('First');
    const gate = held('/v1/op/chats.send');
    page.setDraft('First');
    click('Send');
    const release = await gate;
    page.setDraft('First. And more that I am typing now');
    release();
    await idle(page);
    expect(page.draft()).toBe('First. And more that I am typing now');
  });

  it('stays in its own chat', async () => {
    const { page, click } = await openedChat();
    answers['/v1/op/chats.send'] = stored('First');
    const gate = held('/v1/op/chats.send');
    page.setDraft('First');
    click('Send');
    const release = await gate;
    click('Back to chats');
    await page.openChat(OTHER);
    expect(page.draft()).toBe('');
    page.setDraft('Text for the other chat');
    release();
    await idle(page);
    expect(page.activeChat()?.id).toBe(OTHER);
    expect(page.draft()).toBe('Text for the other chat');
    page.closeChat();
    await page.openChat(CHAT);
    expect(page.draft()).toBe('');
    page.closeChat();
    await page.openChat(OTHER);
    expect(page.draft()).toBe('Text for the other chat');
  });

  it('that gets lost is remembered in its own chat only', async () => {
    const { page, until, click, button } = await openedChat();
    answers['/v1/op/chats.send'] = () => 'no answer';
    const gate = held('/v1/op/chats.send');
    page.setDraft('Pay the bill');
    click('Send');
    const release = await gate;
    click('Back to chats');
    await page.openChat(OTHER);
    release('no answer');
    await idle(page);
    click('Try again');
    await until('Revision');
    expect(page.activeChat()?.id).toBe(OTHER);
    expect([page.draft(), page.pendingRetryHint()]).toEqual(['', '']);
    expect(button('Check status')).toBeUndefined();
    page.closeChat();
    await page.openChat(CHAT);
    await until('Check status');
    expect(page.draft()).toBe('Pay the bill');
  });

  it('is not brought back by "Stop reply" after another chat was opened', async () => {
    chat.active = turn();
    answers['/v1/op/chats.events'] = () => new Response(new ReadableStream({}), { status: 200 });
    answers['/v1/op/chats.stop'] = () => [200, { stopped: true }];
    const { page, click, until } = await openedChat();
    await until('Stop reply');
    const gate = held('/v1/op/chats.stop');
    click('Stop reply');
    const release = await gate;
    click('Back to chats');
    await page.openChat(OTHER);
    await vi.waitFor(() => expect(calls('chats.events').length).toBe(1));
    page.setDraft('Text for the other chat');
    const following = page.liveTurnId();
    release();
    await vi.waitFor(() => expect(calls('chats.stop').length).toBe(1));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect([page.activeChat()?.id, page.draft()]).toEqual([OTHER, 'Text for the other chat']);
    expect(page.liveTurnId()).toBe(following);
  });

  it('does not bring back text that the owner has deleted', async () => {
    const { page, until, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => 'no answer';
    page.setDraft('Pay the bill');
    click('Send');
    await until('Laptop offline');
    click('Try again');
    await until('Check status');
    page.setDraft('');
    await page.begin();
    await until('Check status');
    expect(page.draft()).toBe('');
    // Only the owner's own question brings it back.
    click('Check status');
    await until('The message was not sent. Your text is still here.');
    expect(page.draft()).toBe('Pay the bill');
  });

  it('names the lost message when the field holds another text', async () => {
    const { page, until, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => 'no answer';
    page.setDraft('Pay the bill');
    click('Send');
    await until('Laptop offline');
    click('Try again');
    await until('Check status');
    page.setDraft('Something else');
    click('Check status');
    await until('The last message was not sent. It was: “Pay the bill”');
    expect(page.draft()).toBe('Something else');
  });

  it('says in which chat something went wrong', async () => {
    const { page, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => refusal(503, 'BUDGET_EXHAUSTED');
    const gate = held('/v1/op/chats.send');
    page.setDraft('First');
    click('Send');
    const release = await gate;
    click('Back to chats');
    await page.openChat(OTHER);
    release();
    await idle(page);
    expect(page.message()).toContain('“Chat”');
    expect(page.message()).toContain('budget');
  });
});

describe('A cloud review', () => {
  beforeEach(() => {
    answers['/v1/op/remote.models'] = withModels(CLOUD);
    answers['/v1/op/chats.consent_review'] = ({ body }) => [200, reviewOf(body!['text'])];
  });

  it('that arrives late is not shown in another chat', async () => {
    const { page, click } = await openedChat();
    const gate = held('/v1/op/chats.consent_review');
    page.setDraft('Private for chat one');
    click('Review & send');
    const release = await gate;
    click('Back to chats');
    await page.openChat(OTHER);
    release();
    await idle(page);
    expect(page.activeChat()?.id).toBe(OTHER);
    expect(page.pendingReview()).toBeNull();
  });

  it('that arrives after the text changed is not shown', async () => {
    const { page, click } = await openedChat();
    const gate = held('/v1/op/chats.consent_review');
    page.setDraft('Old');
    click('Review & send');
    const release = await gate;
    page.setDraft('New');
    release();
    await idle(page);
    expect(page.pendingReview()).toBeNull();
    expect(page.message()).toContain('Review it again');
  });

  it('is never confirmed for another chat', async () => {
    const { page, click, until } = await openedChat();
    page.setDraft('Private for chat one');
    click('Review & send');
    await until('Review cloud message');
    await idle(page);
    const review = page.pendingReview();
    page.closeChat();
    await page.openChat(OTHER);
    page.pendingReview.set(review);
    await page.confirmCloudSend();
    expect(calls('remote.confirm_start')).toEqual([]);
    expect(page.pendingReview()).toBeNull();
  });

  it('does not come back over another chat after the laptop refused it', async () => {
    const { page, click, until } = await openedChat();
    answers['/v1/op/remote.confirm_start'] = () => [200, { challenge: 'Y2g', expires_in: 60 }];
    answers['/v1/op/remote.confirm'] = () => [200, { confirmation: 'tok', expires_in: 60 }];
    answers['/v1/op/chats.consent'] = () => refusal(409, 'CONSENT_MISMATCH');
    page.setDraft('Private for chat one');
    click('Review & send');
    await until('Review cloud message');
    await idle(page);
    const gate = held('/v1/op/chats.consent');
    click('Confirm with fingerprint');
    const release = await gate;
    page.closeChat();
    await page.openChat(OTHER);
    release();
    await idle(page);
    expect(page.activeChat()?.id).toBe(OTHER);
    expect(page.pendingReview()).toBeNull();
    expect(calls('chats.consent_review').length).toBe(1);
  });

  it('loads the chat again when it changed on the laptop', async () => {
    const { page, click, until } = await openedChat();
    chat.revision = 2; // Renamed on the laptop.
    answers['/v1/op/chats.consent_review'] = ({ body }) =>
      body!['expected_revision'] === chat.revision ? [200, reviewOf('Hello')] : refusal(409, 'STALE_VERSION');
    page.setDraft('Hello');
    click('Review & send');
    await until('Reloaded the latest state');
    await idle(page);
    expect(page.activeChat()?.revision).toBe(2);
    click('Review & send');
    await until('Review cloud message');
  });
});

describe('Answers that arrive in another order', () => {
  it('finds a message that was stored between two looks', async () => {
    const { page, until, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => refusal(504, 'TIMEOUT');
    page.setDraft('Pay the bill');
    click('Send');
    await until('Check status');
    await idle(page);
    const read = answers['/v1/op/chats.read'];
    let first = true;
    answers['/v1/op/chats.read'] = (call) => {
      const before = JSON.parse(JSON.stringify(read(call))) as Reply;
      if (first) {
        chat.messages.push(message(1, 'user', 'Pay the bill'), message(2, 'assistant', 'Paid'));
        chat.revision = 3;
      }
      first = false;
      return before;
    };
    click('Check status');
    await vi.waitFor(() => expect(page.activeChat()!.messages.length).toBe(2));
    await idle(page);
    expect(page.message()).not.toContain('was not sent');
    expect([page.draft(), page.pendingRetryHint()]).toEqual(['', '']);
  });

  it('keeps new messages when a rename is answered late, and never opens the chat again', async () => {
    const { page, click } = await openedChat();
    answers['/v1/op/chats.rename'] = () =>
      [200, { id: CHAT, title: 'New', state: 'OPEN', revision: 2, created_at: '', updated_at: '' }];
    let gate = held('/v1/op/chats.rename');
    click('Rename');
    page.setRenameTitle('New');
    click('Save name');
    let release = await gate;
    chat.messages.push(message(1, 'user', 'From the laptop'));
    chat.revision = 4;
    click('Refresh');
    await vi.waitFor(() => expect(page.activeChat()!.messages.length).toBe(1));
    release();
    await idle(page);
    expect(page.activeChat()).toMatchObject({ title: 'New', revision: 4 });
    expect(page.activeChat()!.messages.length).toBe(1);

    gate = held('/v1/op/chats.rename');
    click('Rename');
    page.setRenameTitle('New');
    click('Save name');
    release = await gate;
    page.closeChat();
    await page.openChat(OTHER);
    release();
    await idle(page);
    expect(page.activeChat()?.id).toBe(OTHER);
  });

  it('shows the chat that was asked for last', async () => {
    const { page, until } = await render();
    await until('New chat');
    const gate = held('/v1/op/chats.read');
    const slow = page.openChat(CHAT);
    const release = await gate;
    await page.openChat(OTHER);
    page.setDraft('Only for the second chat');
    release();
    await slow;
    expect(page.activeChat()?.id).toBe(OTHER);
    expect(page.draft()).toBe('Only for the second chat');
  });

  it('shows nothing that arrives after the sign-out', async () => {
    chat.messages = [message(1, 'user', 'Private text')];
    answers['/v1/op/remote.sign_out'] = () => [200, { signed_out: true }];
    const { page, until, click } = await render();
    await until('New chat');
    for (const [path, start] of [
      ['/v1/op/chats.read', () => page.openChat(CHAT)],
      ['/v1/op/remote.session', () => page.refreshStatus()],
      ['/v1/op/system.status', () => page.loadStatus()],
    ] as const) {
      const gate = held(path);
      const late = start();
      const release = await gate;
      click('Sign out');
      await until('Use your passkey to sign in.');
      release();
      await late;
      expect(page.view(), path).toBe('signed_out');
      expect([page.activeChat(), page.statusView()], path).toEqual([null, null]);
      sessionStorage.setItem('studio-binding', 'b'.repeat(43));
      await page.begin();
      await until('New chat');
    }
  });
});

describe('The end of the session', () => {
  it('does not come from a request that Emergency Stop has overtaken', async () => {
    const { page, click, until } = await openedChat();
    let highest = 0;
    const strict = (answer: () => Reply) => (call: Call): Reply => {
      const counter = Number(call.headers['X-Studio-Counter']);
      if (counter <= highest) return refusal(401, 'UNAUTHORIZED');
      highest = counter;
      return answer();
    };
    answers['/v1/op/chats.send'] = strict(stored('A long text'));
    answers['/v1/emergency-stop'] = strict(() =>
      [200, { ...STATUS, stop_active: true, stop_generation: 2, cancellation_requested_count: 0 }]);
    const gate = held('/v1/op/chats.send');
    page.setDraft('A long text');
    click('Send');
    const release = await gate;
    click('Emergency Stop');
    click('Confirm stop');
    await until('confirmed by the laptop after');
    release();
    await idle(page);
    expect(page.view()).toBe('connected');
    const [first, second] = calls('chats.send');
    expect(second.headers['Idempotency-Key']).toBe(first.headers['Idempotency-Key']);
    expect(chat.messages.map((item) => item.content)).toEqual(['A long text']);
  });

  it('is accepted after one question to the laptop', async () => {
    const { page, until, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => refusal(401, 'UNAUTHORIZED');
    answers['/v1/op/remote.session'] = () => refusal(401, 'UNAUTHORIZED');
    page.setDraft('Not sent yet');
    click('Send');
    await until('The session has ended');
    expect(calls('chats.send').length).toBe(1);
    expect(page.view()).toBe('signed_out');
  });

  it('keeps the text that was not sent, and only that', async () => {
    chat.messages = [message(1, 'user', 'Private text')];
    const { page, until, click } = await openedChat();
    page.setDraft('Not sent yet');
    answers['/v1/op/remote.session'] = () => refusal(401, 'UNAUTHORIZED');
    await page.refreshStatus();
    await until('The session has ended');
    expect([page.activeChat(), page.draft()]).toEqual([null, '']);
    answers['/v1/op/remote.session'] = () => [200, STAGE4];
    answers['/v1/op/remote.sign_out'] = () => [200, { signed_out: true }];
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    await page.begin();
    await page.openChat(CHAT);
    expect(page.draft()).toBe('Not sent yet');
    // Who signs out leaves nothing behind.
    await until('Revision');
    click('Sign out');
    await until('Use your passkey to sign in.');
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    await page.begin();
    await page.openChat(CHAT);
    expect(page.draft()).toBe('');
  });

  it('clears the screen when the time is over, also without an answer', async () => {
    chat.messages = [message(1, 'user', 'Private text')];
    for (const over of [{ seconds_left: 1 }, { idle_seconds_left: 1 }]) {
      const { page, el, fixture, until } = await openedChat();
      await until('Private text');
      answers['/v1/op/remote.session'] = () => [200, { ...STAGE4, ...over }];
      await page.refreshStatus();
      silent();
      await vi.waitFor(() => {
        fixture.detectChanges();
        expect(el.textContent).not.toContain('Private text');
      }, { timeout: 4000 });
      // Without activity, the page first asks the laptop. That wait has an end too.
      if ('idle_seconds_left' in over) expect(page.view()).toBe('loading');
      await vi.waitFor(() => expect([page.activeChat(), page.view()]).toEqual([null, 'offline']), { timeout: 16_000 });
      TestBed.resetTestingModule();
      answers['/v1/op/remote.session'] = () => [200, STAGE4];
      vi.mocked(fetch).mockImplementation(serve);
    }
  }, 30_000);

  it('leaves it open whether the last message was stored', async () => {
    const { page, until, click, button } = await openedChat();
    // The laptop stores the message, and the session ends before its answer leaves.
    answers['/v1/op/chats.send'] = () => {
      stored('Pay the bill')();
      return refusal(401, 'SESSION_ENDED');
    };
    page.setDraft('Pay the bill');
    click('Send');
    await until('The session has ended');
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    await page.begin();
    await page.openChat(CHAT);
    await until('Pay the bill');
    expect(page.draft()).toBe('');
    expect(button('Check status')).toBeUndefined();
    expect(calls('chats.send').length).toBe(1);
  });

  it('asks before the text of a message with an open result can be sent again', async () => {
    const { page, until, click } = await openedChat();
    answers['/v1/op/chats.send'] = () => refusal(401, 'SESSION_ENDED');
    page.setDraft('Pay the bill');
    click('Send');
    await until('The session has ended');
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    await page.begin();
    await page.openChat(CHAT);
    await until('Check status');
    expect(page.draft()).toBe('Pay the bill');
    click('Send');
    await until('The message was not sent.');
    expect(calls('chats.send').length).toBe(1);
  });

  it('is asked for first when a request can have given more time', async () => {
    chat.messages = [message(1, 'user', 'Private text')];
    const { page, el, fixture, until } = await openedChat();
    answers['/v1/op/remote.session'] = () => [200, { ...STAGE4, idle_seconds_left: 1 }];
    await page.refreshStatus();
    page.setDraft('Still typing');
    answers['/v1/op/remote.session'] = () => [200, STAGE4];
    const gate = held('/v1/op/remote.session');
    const release = await gate;
    fixture.detectChanges();
    // Nothing private is on the screen while the laptop has not answered.
    expect(el.textContent).not.toContain('Private text');
    release();
    await until('Private text');
    expect([page.view(), page.activeChat()?.id, page.draft()]).toEqual(['connected', CHAT, 'Still typing']);
  });

  it('by the owner leaves nothing on the phone, whatever the laptop answers', async () => {
    const notes: Record<string, string> = {};
    for (const [name, answer] of Object.entries({
      ended: refusal(401, 'UNAUTHORIZED'), lost: 'no answer' as const, broken: refusal(500, 'INTERNAL_ERROR'),
    })) {
      chat.messages = [message(1, 'user', 'Private text')];
      const { page, until, click } = await openedChat();
      page.setDraft('Not sent yet');
      answers['/v1/op/remote.sign_out'] = () => answer;
      if (name === 'ended') answers['/v1/op/remote.session'] = () => answer;
      click('Sign out');
      await until('Use your passkey to sign in.');
      expect([name, page.view(), page.activeChat(), sessionStorage.getItem('studio-binding')]).toEqual([name, 'signed_out', null, null]);
      notes[name] = page.message();
      answers['/v1/op/remote.session'] = () => [200, STAGE4];
      sessionStorage.setItem('studio-binding', 'b'.repeat(43));
      await page.begin();
      await page.openChat(CHAT);
      expect([name, page.draft()]).toEqual([name, '']);
      TestBed.resetTestingModule();
    }
    expect(notes['ended']).toBe('');
    expect(notes['lost']).toContain('did not confirm the sign-out');
    expect(notes['broken']).toContain('did not confirm the sign-out');
  });

  it('also takes a message away that names private text', async () => {
    for (const over of [{ seconds_left: 1 }, { idle_seconds_left: 1 }]) {
      const { page, el, fixture } = await openedChat();
      answers['/v1/op/remote.session'] = () => [200, { ...STAGE4, ...over }];
      await page.refreshStatus();
      page.message.set('The last message was not sent. It was: “Private text”');
      silent();
      await vi.waitFor(() => {
        fixture.detectChanges();
        expect(page.view()).not.toBe('connected');
      }, { timeout: 4000 });
      expect(el.textContent).not.toContain('Private text');
      TestBed.resetTestingModule();
      vi.mocked(fetch).mockImplementation(serve);
      answers['/v1/op/remote.session'] = () => [200, STAGE4];
    }
  });

  it('brings that message back when the laptop has given more time', async () => {
    const { page, until } = await openedChat();
    answers['/v1/op/remote.session'] = () => [200, { ...STAGE4, idle_seconds_left: 1 }];
    await page.refreshStatus();
    page.message.set('The last message was not sent. It was: “Private text”');
    answers['/v1/op/remote.session'] = () => [200, STAGE4];
    const release = await held('/v1/op/remote.session');
    expect(page.message()).toBe('');
    release();
    await until('It was: “Private text”');
  });

  it('by the owner also removes what was still loading', async () => {
    answers['/v1/op/chats.list'] = () => [200, { items: [{ id: OTHER, title: 'Private title', state: 'OPEN', revision: 1, created_at: '', updated_at: '' }], total: 1, limit: 20, offset: 0 }];
    answers['/v1/op/remote.sign_out'] = () => [200, { signed_out: true }];
    const { page, until, click } = await render();
    await until('Private title');
    const status = held('/v1/op/system.status');
    void page.begin();
    const goOn = await status;
    await vi.waitFor(() => expect(page.busy()).toBe(true));
    const leaving = held('/v1/op/remote.sign_out');
    // The refresh of the page itself does not keep the button busy.
    page.busy.set(false);
    click('Sign out');
    const release = await leaving;
    goOn();
    await vi.waitFor(() => expect(page.chats().length).toBe(1));
    release();
    await until('Use your passkey to sign in.');
    expect(page.chats()).toEqual([]);
  });

  it('by the owner clears the screen at once', async () => {
    chat.messages = [message(1, 'user', 'Private text')];
    const { page, el, fixture, click, until } = await openedChat();
    answers['/v1/op/remote.sign_out'] = () => [200, { signed_out: true }];
    const gate = held('/v1/op/remote.sign_out');
    click('Sign out');
    const release = await gate;
    fixture.detectChanges();
    expect(el.textContent).not.toContain('Private text');
    release();
    await until('Use your passkey to sign in.');
    expect(page.message()).toBe('');
  });

  it('is announced: the page shows the time without activity', async () => {
    const { until } = await openedChat();
    await until('Without activity you are signed out in 00:30:00');
  });
});

describe('A new chat', () => {
  it('is made once when the first answer got lost', async () => {
    const keys: string[] = [];
    answers['/v1/op/chats.create'] = (call) => {
      keys.push(call.headers['Idempotency-Key']);
      return keys.length === 1
        ? 'no answer'
        : [200, { id: CHAT, title: '', state: 'OPEN', revision: 1, created_at: '', updated_at: '' }];
    };
    const { page, until, click } = await render();
    await until('New chat');
    click('New chat');
    await until('Laptop offline');
    click('Try again');
    await until('New chat');
    click('New chat');
    await until('Revision');
    expect(keys[1]).toBe(keys[0]);
    page.closeChat();
    await until('New chat');
    await idle(page);
    click('New chat');
    await vi.waitFor(() => expect(keys.length).toBe(3));
    expect(keys[2]).not.toBe(keys[0]);
  });

  it('is a new one after the lost one was opened from the list', async () => {
    const keys: string[] = [];
    answers['/v1/op/chats.create'] = (call) => {
      keys.push(call.headers['Idempotency-Key']);
      return keys.length === 1
        ? 'no answer'
        : [200, { id: OTHER, title: '', state: 'OPEN', revision: 1, created_at: '', updated_at: '' }];
    };
    const { page, until, click } = await render();
    await until('New chat');
    click('New chat');
    await until('Laptop offline');
    click('Try again');
    await until('New chat');
    await page.openChat(CHAT);
    page.closeChat();
    await idle(page);
    await until('New chat');
    click('New chat');
    await vi.waitFor(() => expect(keys.length).toBe(2));
    expect(keys[1]).not.toBe(keys[0]);
  });

  it('does not open over a chat that was opened meanwhile', async () => {
    answers['/v1/op/chats.create'] = () =>
      [200, { id: CHAT, title: '', state: 'OPEN', revision: 1, created_at: '', updated_at: '' }];
    const { page, until, click } = await render();
    await until('New chat');
    const gate = held('/v1/op/chats.create');
    click('New chat');
    const release = await gate;
    await page.openChat(OTHER);
    release();
    await idle(page);
    expect(page.activeChat()?.id).toBe(OTHER);
  });
});

describe('Stopped and failed replies', () => {
  it('marks a stopped reply and keeps the mark after the chat is opened again', async () => {
    chat.messages = [
      message(1, 'user', 'Question'),
      { ...message(2, 'assistant', 'Partial cloud answer'), disposition: 'interrupted' },
      message(3, 'user', 'Follow-up'),
      message(4, 'assistant', 'Complete answer'),
    ];
    chat.revision = 4;
    const { el, page, fixture, until, click } = await openedChat();
    await until('Partial cloud answer');
    const check = () => {
      fixture.detectChanges();
      const cards = [...el.querySelectorAll('article.ph-msg')];
      expect(cards.length).toBe(4);
      expect(cards[1].querySelector('.ph-msg__state')?.textContent?.trim()).toBe('Stopped');
      expect(cards[1].classList.contains('ph-msg--stopped')).toBe(true);
      expect(cards[0].querySelector('.ph-msg__state')).toBeNull();
      expect(cards[3].querySelector('.ph-msg__state')).toBeNull();
    };
    check();
    // Close and open the chat again: the state comes only from what the laptop reports.
    click('Back to chats');
    await until('New chat');
    await page.openChat(CHAT);
    await until('Partial cloud answer');
    check();
  });

  it('marks a failed reply as plain text and keeps the mark after reopening', async () => {
    chat.messages = [
      message(1, 'user', 'Question'),
      { ...message(2, 'assistant', '<script>x()</script> Provider error'), disposition: 'failed' },
    ];
    chat.revision = 2;
    const { el, page, fixture, until, click } = await openedChat();
    await until('Provider error');
    const check = () => {
      fixture.detectChanges();
      const cards = [...el.querySelectorAll('article.ph-msg')];
      expect(cards.length).toBe(2);
      expect(cards[1].querySelector('.ph-msg__state')?.textContent?.trim()).toBe('Failed');
      expect(cards[1].classList.contains('ph-msg--failed')).toBe(true);
      expect(cards[1].querySelector('script')).toBeNull();
      expect(cards[1].textContent).toContain('<script>x()</script> Provider error');
    };
    check();
    click('Back to chats');
    await until('New chat');
    await page.openChat(CHAT);
    await until('Provider error');
    check();
  });

  it('takes stopped state only from the laptop, never from pressing Stop reply alone', async () => {
    chat.messages = [message(1, 'user', 'Race')];
    chat.active = turn('GENERATING');
    answers['/v1/op/chats.events'] = () => events(text(1, 'Working...'));
    answers['/v1/op/chats.stop'] = () => {
      // Laptop had already completed the reply right before the stop arrived.
      chat.active = null;
      chat.messages = [message(1, 'user', 'Race'), message(2, 'assistant', 'Finished normally')];
      chat.revision += 1;
      return [200, turn('COMPLETED')];
    };
    const { el, fixture, until, click } = await openedChat();
    await until('Stop reply');
    click('Stop reply');
    await until('Finished normally');
    fixture.detectChanges();
    const cards = [...el.querySelectorAll('article.ph-msg')];
    expect(cards.length).toBe(2);
    expect(cards[1].querySelector('.ph-msg__state')).toBeNull();
  });
});
