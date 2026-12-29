import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Device, DeviceService } from './device';
import { PhoneComponent } from './phone.component';
import { isSafeHttpsUrl, parseMarkdown } from './safe-text';

const STAGE3_TIMES = { seconds_left: 1700, idle_seconds_left: 900, stage: 3, chat_write: false, chat_create: false, chat_cloud: false };
const STAGE4_TIMES = { seconds_left: 4000, idle_seconds_left: 1800, stage: 4, chat_write: true, chat_create: true, chat_cloud: true };
const STATUS = {
  stop_active: false, stop_generation: 1, active_local_executions: 0, unresolved_local_executions: 0,
  queued_tasks: 2, month_utc: '2026-12', ceiling_micro_usd: 27_000_000, monthly_budget_micro_usd: 30_000_000,
  safety_reserve_micro_usd: 3_000_000, settled_micro_usd: 1_000_000, held_micro_usd: 0,
  available_micro_usd: 26_000_000, budget_status: 'ok',
};
const CHAT_ID = '00000000-0000-4000-8000-000000000001';
type Answer = [number, unknown];

let saved: Device | undefined;
let device: DeviceService;
let answers: Record<string, Answer | ((body: { params: Record<string, unknown>; body: Record<string, unknown> | null }, headers: Record<string, string>) => Answer)>;
let sent: { path: string; headers: Record<string, string>; body: { params: Record<string, unknown>; body: Record<string, unknown> | null } }[];

async function render() {
  await TestBed.configureTestingModule({
    imports: [PhoneComponent],
    providers: [{ provide: DeviceService, useValue: device }],
  }).compileComponents();
  const fixture = TestBed.createComponent(PhoneComponent);
  const el = fixture.nativeElement as HTMLElement;
  const until = (text: string) => vi.waitFor(() => {
    fixture.detectChanges();
    expect(el.textContent).toContain(text);
  }, { timeout: 4000 });
  const click = (text: string) => {
    fixture.detectChanges();
    const btn = [...el.querySelectorAll('button')].find((item) => item.textContent?.includes(text));
    expect(btn, `button "${text}"`).toBeTruthy();
    btn!.click();
  };
  return { fixture, el, until, click };
}

beforeEach(() => {
  saved = undefined;
  sent = [];
  answers = { '/v1/status': [200, { connected: true }] };
  sessionStorage.clear();
  localStorage.clear();
  vi.stubGlobal('isSecureContext', true);
  vi.stubGlobal('PublicKeyCredential', class {});
  vi.stubGlobal('indexedDB', {});
  vi.stubGlobal('fetch', vi.fn(async (path: string, options: RequestInit) => {
    const rawBody = options.body ? JSON.parse(String(options.body)) : {};
    const headers = (options.headers ?? {}) as Record<string, string>;
    sent.push({ path, headers, body: rawBody });
    const handler = answers[path];
    if (!handler) throw new TypeError('offline');
    const [status, content] = typeof handler === 'function' ? handler(rawBody, headers) : handler;
    return new Response(JSON.stringify(content), { status });
  }));
  device = new DeviceService();
  vi.spyOn(device, 'load').mockImplementation(async () => saved);
  vi.spyOn(device, 'save').mockImplementation(async (value) => { saved = value; });
  vi.spyOn(device, 'forget').mockImplementation(async () => { saved = undefined; });
  vi.spyOn(device, 'rememberStop').mockResolvedValue();
  vi.spyOn(device, 'next').mockImplementation(async () => ({ key: saved!.key, counter: ++saved!.counter }));
  vi.spyOn(device, 'usePasskey').mockResolvedValue({ credential: 'cGFzc2tleQ', client_data: 'Yw', authenticator_data: 'YQ', signature: 'cw' });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
  localStorage.clear();
});

describe('Stage 3 & 4 phone screens', () => {
  it('shows Emergency Stop while signed out, confirms only after laptop answer, and flags failures', async () => {
    saved = { key: (await device.newKey()).key, passkey: 'cGFzc2tleQ', counter: 1, stop: true };
    answers['/v1/emergency-stop'] = [200, { stop_active: true, stop_generation: 3, cancellation_requested_count: 1, active_local_executions: 0, unresolved_local_executions: 0 }];
    const { until, click } = await render();
    await until('Sign in with passkey');
    click('Emergency Stop');
    await until('Activate Emergency Stop on the laptop?');
    click('Confirm stop');
    await until('Emergency Stop confirmed by the laptop after');
    await until('seconds (generation 3)');
    const stopCall = sent.find((item) => item.path === '/v1/emergency-stop')!;
    expect(stopCall.headers['X-Studio-Signature']).toBeTruthy();
    expect(stopCall.headers['X-Studio-Binding']).toBeUndefined();

    // Failure must never say confirmed.
    delete answers['/v1/emergency-stop'];
    click('Emergency Stop');
    await until('Confirm stop');
    click('Confirm stop');
    await until('NOT confirmed by the laptop');
  });

  it('shows exact 30-minute and 5-minute warnings and renders untrusted text safely', async () => {
    saved = { key: (await device.newKey()).key, passkey: 'cGFzc2tleQ', counter: 2 };
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    answers['/v1/op/remote.session'] = [200, STAGE3_TIMES];
    answers['/v1/op/system.status'] = [200, STATUS];
    answers['/v1/op/chats.list'] = [200, {
      items: [{ id: CHAT_ID, title: '<script>alert(1)</script> Chat', state: 'OPEN', revision: 1, created_at: '2026-12-26T10:00:00Z', updated_at: '2026-12-26T10:00:00Z' }],
      total: 1, limit: 20, offset: 0,
    }];
    answers['/v1/op/chats.read'] = [200, {
      id: CHAT_ID, title: '<script>alert(1)</script> Chat', state: 'OPEN', revision: 1,
      created_at: '2026-12-26T10:00:00Z', updated_at: '2026-12-26T10:00:00Z',
      messages: [{ id: 'm1', sequence: 1, role: 'assistant', content: '<img src=x onerror=alert(1)> [evil](javascript:alert(1)) [ok](https://example.com)', disposition: 'complete', provider: 'mock', model: 'fixture', linked_task_id: null }],
      active_turn: null,
    }];
    const { el, until, click } = await render();
    await until('Remote access and remote Emergency Stop end at');
    expect(el.textContent).toContain('Running work will continue on the laptop.');
    expect(el.querySelector('script')).toBeNull();
    click('<script>alert(1)</script> Chat');
    await until('evil (javascript:alert(1)');
    expect(el.textContent).toContain('javascript:alert(1)');
    expect(el.querySelector('img')).toBeNull();
    const links = [...el.querySelectorAll('a')];
    expect(links.length).toBe(1);
    expect(links[0].getAttribute('href')).toBe('https://example.com');
  });

  it('uses the Android back button for the open item, and gives it back in the lists', async () => {
    const watchers: EventTarget[] = [];
    const destroyed: EventTarget[] = [];
    vi.stubGlobal('CloseWatcher', class extends EventTarget {
      constructor() { super(); watchers.push(this); }
      destroy() { destroyed.push(this); }
    });
    saved = { key: (await device.newKey()).key, passkey: 'cGFzc2tleQ', counter: 2, stop: true };
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    const flow = { id: CHAT_ID, objective: 'Flow goal', status: 'RUNNING', revision: 4, steps: [] };
    const chat = { id: CHAT_ID, title: 'First chat', state: 'OPEN', revision: 7 };
    answers['/v1/op/remote.session'] = [200, STAGE3_TIMES];
    answers['/v1/op/system.status'] = [200, STATUS];
    answers['/v1/op/chats.list'] = [200, { items: [chat], total: 1, limit: 20, offset: 0 }];
    answers['/v1/op/chats.read'] = [200, { ...chat, messages: [], active_turn: null }];
    answers['/v1/op/workflows.list'] = [200, { items: [flow] }];
    answers['/v1/op/workflows.read'] = [200, flow];
    const { fixture, el, until, click } = await render();
    await until('First chat');
    expect(watchers.length).toBe(0);
    click('First chat');
    await until('Back to chats');
    expect(watchers.length).toBe(1);

    // Another tab without an open item gives the button back, and takes nothing away.
    click('Flows');
    await until('Flow goal');
    expect(destroyed).toEqual([watchers[0]]);
    click('Flow goal');
    await until('Back to flows');
    watchers[1].dispatchEvent(new Event('close'));
    await vi.waitFor(() => expect(destroyed.length).toBe(2));
    await until('Workflows');
    expect(el.textContent).not.toContain('Back to flows');
    click('Chats');
    await until('Back to chats');
    // A question on the screen comes first. The chat under it stays open.
    click('Emergency Stop');
    await until('Activate Emergency Stop on the laptop?');
    expect(watchers.length).toBe(4);
    watchers[3].dispatchEvent(new Event('close'));
    await vi.waitFor(() => { fixture.detectChanges(); expect(watchers.length).toBe(5); });
    expect(el.textContent).not.toContain('Activate Emergency Stop');
    expect(el.textContent).toContain('Back to chats');
    expect(sent.some((item) => item.path === '/v1/emergency-stop')).toBe(false);
    watchers[4].dispatchEvent(new Event('close'));
    await until('Rev 7');
    expect(el.textContent).not.toContain('Back to chats');
    expect(watchers.length).toBe(5);
  });

  it('creates a chat, reviews a cloud message and sends it after the fingerprint', async () => {
    saved = { key: (await device.newKey()).key, passkey: 'cGFzc2tleQ', counter: 10 };
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    answers['/v1/op/remote.session'] = [200, STAGE4_TIMES];
    answers['/v1/op/system.status'] = [200, STATUS];
    answers['/v1/op/remote.models'] = [200, {
      mock: false, explicit_selection: false, expired_models: [],
      models: [{ profile_key: 'openai-mini', provider: 'openai', model: 'gpt-4o-mini', label: 'OpenAI · gpt-4o-mini', kind: 'cloud', max_reservation_micro_usd: 50000, price_expired: false, price_expires_at: null }],
    }];
    answers['/v1/op/chats.list'] = [200, { items: [], total: 0, limit: 20, offset: 0 }];
    answers['/v1/op/chats.create'] = [200, { id: CHAT_ID, title: '', state: 'OPEN', revision: 1, created_at: '2026-12-26T10:00:00Z', updated_at: '2026-12-26T10:00:00Z' }];
    answers['/v1/op/chats.read'] = [200, { id: CHAT_ID, title: '', state: 'OPEN', revision: 1, created_at: '2026-12-26T10:00:00Z', updated_at: '2026-12-26T10:00:00Z', messages: [], active_turn: null }];
    answers['/v1/op/chats.consent_review'] = [200, { provider: 'openai', model: 'gpt-4o-mini', conversation_revision: 1, context_digest: 'a'.repeat(64), max_reservation_micro_usd: 50000, messages: [{ role: 'user', text: 'Hi cloud' }] }];
    answers['/v1/op/remote.confirm_start'] = [200, { challenge: 'Y2g', expires_in: 60 }];
    answers['/v1/op/remote.confirm'] = [200, { confirmation: 'tok-123', expires_in: 60 }];
    answers['/v1/op/chats.consent'] = [200, { consent_id: 'cid-1', profile_key: 'openai-mini', provider: 'openai', model: 'gpt-4o-mini', conversation_revision: 1, included_message_count: 0, context_digest: 'a'.repeat(64), expires_at: '2026-12-26T10:01:00Z' }];
    answers['/v1/op/chats.send'] = [200, { turn_id: 't-1', user_message_id: 'u-1', state: 'COMPLETED', conversation_revision: 2, linked_task_id: null }];

    const { fixture, el, until, click } = await render();
    await until('New chat');
    click('New chat');
    await until('Review & send');
    const createReq = sent.find((item) => item.path.endsWith('/chats.create'))!;
    expect(createReq.headers['Idempotency-Key']).toBeTruthy();

    fixture.componentInstance.setDraft('Hi cloud');
    click('Review & send');
    await until('Review cloud message');
    expect(el.textContent).toContain('$0.05');
    click('Confirm with fingerprint');
    await vi.waitFor(() => {
      expect(sent.some((item) => item.path.endsWith('/chats.send'))).toBe(true);
    }, { timeout: 4000 });
    const consentReq = sent.find((item) => item.path.endsWith('/chats.consent'))!;
    const sendReq = sent.find((item) => item.path.endsWith('/chats.send'))!;
    expect(consentReq.headers['X-Studio-Confirmation']).toBe('tok-123');
    expect(sendReq.headers['X-Studio-Confirmation']).toBe('tok-123');
    expect(sendReq.headers['Idempotency-Key']).toBeTruthy();
  });

  it('safe-text rejects unsafe link schemes', () => {
    expect(isSafeHttpsUrl('https://example.com/path')).toBe(true);
    expect(isSafeHttpsUrl('http://example.com')).toBe(false);
    expect(isSafeHttpsUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeHttpsUrl('data:text/html,hi')).toBe(false);
    expect(parseMarkdown('# Heading').map((b) => b.kind)).toEqual(['heading']);
  });

  it('shows clear messages for budget, model unavailable, price changed, session ended, and rate limit', async () => {
    saved = { key: (await device.newKey()).key, passkey: 'cGFzc2tleQ', counter: 20 };
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    answers['/v1/op/remote.session'] = [200, STAGE4_TIMES];
    answers['/v1/op/system.status'] = [200, STATUS];
    answers['/v1/op/remote.models'] = [200, { mock: true, explicit_selection: false, models: [], expired_models: [] }];
    answers['/v1/op/chats.list'] = [200, { items: [], total: 0, limit: 20, offset: 0 }];
    const { fixture, until } = await render();
    await until('New chat');

    const cases: [string, string][] = [
      ['BUDGET_EXHAUSTED', 'monthly budget limit'],
      ['PROVIDER_UNAVAILABLE', 'model is not available'],
      ['PRICE_CHANGED', 'model price changed'],
      ['RATE_LIMITED', 'Too many requests'],
      ['UNAUTHORIZED', 'session has ended'],
    ];
    for (const [code, expected] of cases) {
      answers['/v1/op/chats.list'] = [code === 'UNAUTHORIZED' ? 401 : code === 'RATE_LIMITED' ? 429 : 409, { error: { code } }];
      await fixture.componentInstance.loadChats(false);
      await until(expected);
    }
  });
});
