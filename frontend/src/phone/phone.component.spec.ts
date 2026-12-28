import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PhoneComponent } from './phone.component';
import { canonical, decode, encode, signedText } from './signing';
import { Device, DeviceService } from './device';

const PAIR = '#pair=AbCdEfGhIjKlMnOpQrStUv';
const TIMES = { seconds_left: 3661, idle_seconds_left: 1800 };
type Answer = [number, unknown];
let saved: Device | undefined;
let device: DeviceService;
let answers: Record<string, Answer | (() => Answer)>;
let sent: { path: string; headers: Record<string, string>; body: { params: object; body: Record<string, unknown> | null } }[];

const refusal = (status: number, code: string): Answer => [status, { error: { code } }];

async function render() {
  await TestBed.configureTestingModule({
    imports: [PhoneComponent], providers: [{ provide: DeviceService, useValue: device }],
  }).compileComponents();
  const fixture = TestBed.createComponent(PhoneComponent);
  const el = fixture.nativeElement as HTMLElement;
  const until = (text: string) => vi.waitFor(() => {
    fixture.detectChanges();
    expect(el.textContent).toContain(text);
  }, { timeout: 4000 });
  const click = (text: string) => {
    fixture.detectChanges();
    [...el.querySelectorAll('button')].find((item) => item.textContent?.includes(text))!.click();
  };
  return { fixture, el, until, click };
}

beforeEach(() => {
  saved = undefined;
  sent = [];
  answers = { '/v1/status': [200, { connected: true }] };
  sessionStorage.clear();
  history.replaceState(null, '', '/');
  vi.stubGlobal('isSecureContext', true);
  vi.stubGlobal('PublicKeyCredential', class {});
  vi.stubGlobal('indexedDB', {});
  vi.stubGlobal('fetch', vi.fn(async (path: string, options: RequestInit) => {
    sent.push({ path, headers: options.headers as Record<string, string>, body: JSON.parse(String(options.body ?? '{}')) });
    const answer = answers[path];
    if (!answer) throw new TypeError('offline');
    const [status, content] = typeof answer === 'function' ? answer() : answer;
    return new Response(JSON.stringify(content), { status });
  }));
  device = new DeviceService();
  vi.spyOn(device, 'load').mockImplementation(async () => saved);
  vi.spyOn(device, 'save').mockImplementation(async (value) => { saved = value; });
  vi.spyOn(device, 'forget').mockImplementation(async () => { saved = undefined; });
  vi.spyOn(device, 'rememberStop').mockResolvedValue();
  vi.spyOn(device, 'next').mockImplementation(async () => ({ key: saved!.key, counter: ++saved!.counter }));
  vi.spyOn(device, 'createPasskey').mockResolvedValue({ passkey: 'cGFzc2tleQ', client_data: 'Yw', authenticator_data: 'YQ' });
  vi.spyOn(device, 'usePasskey').mockResolvedValue({ credential: 'cGFzc2tleQ', client_data: 'Yw', authenticator_data: 'YQ', signature: 'cw' });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
  localStorage.clear();
});

const pairedDevice = async () => ({ key: (await device.newKey()).key, passkey: 'cGFzc2tleQ', counter: 5 });

describe('PhoneComponent', () => {
  it('pairs once, compares the number, then offers sign-in', async () => {
    history.replaceState(null, '', '/' + PAIR);
    let state = 'waiting';
    Object.assign(answers, {
      '/v1/op/remote.pair_start': [200, { pairing: 'id', challenge: 'Y2g', user: 'dQ' }],
      '/v1/op/remote.pair_finish': [200, { number: '012345', seconds_left: 120 }],
      '/v1/op/remote.pair_check': () => [200, { state }],
    });
    const { until, click } = await render();
    await until('Pair this phone');
    expect(location.hash).toBe('');
    click('Create passkey');
    await until('012345');
    const finish = sent.find((item) => item.path.endsWith('pair_finish'))!;
    expect(finish.headers['X-Studio-Counter']).toBe('1');
    expect(finish.body.body).toEqual({ pairing: 'id', client_data: 'Yw', authenticator_data: 'YQ' });
    state = 'paired';
    await until('Sign in with passkey');
    expect(saved?.passkey).toBe('cGFzc2tleQ');
  });

  it('forgets the key when the laptop refuses', async () => {
    history.replaceState(null, '', '/' + PAIR);
    Object.assign(answers, {
      '/v1/op/remote.pair_start': [200, { pairing: 'id', challenge: 'Y2g', user: 'dQ' }],
      '/v1/op/remote.pair_finish': [200, { number: '012345', seconds_left: 120 }],
      '/v1/op/remote.pair_check': [200, { state: 'refused' }],
    });
    const { until, click } = await render();
    await until('Pair this phone');
    click('Create passkey');
    await until('did not confirm this phone');
    expect(saved).toBeUndefined();
  });

  it('explains an old code and keeps nothing', async () => {
    history.replaceState(null, '', '/' + PAIR);
    answers['/v1/op/remote.pair_start'] = refusal(403, 'PAIRING_REFUSED');
    const { until, click } = await render();
    await until('Pair this phone');
    click('Create passkey');
    await until('older than 60 seconds');
    expect(device.save).not.toHaveBeenCalled();
  });

  it('signs in, shows the time left and signs out with rising counters', async () => {
    saved = await pairedDevice();
    Object.assign(answers, {
      '/v1/op/remote.sign_in_start': [200, { challenge: 'Y2g' }],
      '/v1/op/remote.sign_in': [200, { binding: 'b'.repeat(43), ...TIMES }],
      '/v1/op/remote.sign_out': [200, { signed_out: true }],
    });
    const { el, until, click } = await render();
    await until('Sign in with passkey');
    click('Sign in with passkey');
    await until('Connected');
    expect(el.textContent).toContain('01:01:01');
    click('Sign out');
    await until('Use your passkey to sign in.');
    const signed = sent.filter((item) => item.headers?.['X-Studio-Signature']);
    expect(signed.map((item) => item.headers['X-Studio-Counter'])).toEqual(['6', '7']);
    expect(signed[1].headers['X-Studio-Binding']).toBe('b'.repeat(43));
    expect(sessionStorage.length).toBe(0);
  });

  it('counts the events of the test stream and ends with the session', async () => {
    saved = await pairedDevice();
    sessionStorage.setItem('studio-binding', 'b'.repeat(43));
    answers['/v1/op/remote.session'] = [200, TIMES];
    const { until, click } = await render();
    await until('Connected');
    let push!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({ start: (control) => { push = control; } });
    vi.mocked(fetch).mockResolvedValueOnce(new Response(body));
    click('Start test stream');
    await until('Running.');
    push.enqueue(new TextEncoder().encode('data: {"number":1}\n\ndata: {"num'));
    push.enqueue(new TextEncoder().encode('ber":2}\n\n: keep-alive\n\n'));
    await until('Received: 2');
    answers['/v1/op/remote.session'] = refusal(401, 'UNAUTHORIZED');
    push.close();
    await until('The session has ended');
  });

  it('forgets a phone that the laptop removed', async () => {
    saved = await pairedDevice();
    answers['/v1/op/remote.sign_in_start'] = refusal(409, 'NOT_PAIRED');
    const { until, click } = await render();
    await until('Sign in with passkey');
    click('Sign in with passkey');
    await until('has removed this phone');
    expect(saved).toBeUndefined();
  });

  it('says so when the laptop is offline or the browser is too old', async () => {
    answers = {};
    const { until, click } = await render();
    await until('The laptop did not answer');
    answers = { '/v1/status': [200, {}] };
    click('Try again');
    await until('not paired');
    TestBed.resetTestingModule();
    vi.stubGlobal('PublicKeyCredential', undefined);
    await (await render()).until('Browser not supported');
  });
});

describe('signed text', () => {
  it('is the same as in tests/integration/test_remote_phones.py', () => {
    const text = new TextDecoder().decode(signedText(
      'https://studio.example', 'remote.sign_in', { b: 1, a: [true, null] }, { text: 'é"\\\n\u0001 \u2028😀' }, null, 'bind', 'nonce', 7,
    ));
    expect(text).toBe(
      '["studio-remote-v1","https://studio.example","remote.sign_in",{"a":[true,null],"b":1},'
      + '{"text":"é\\"\\\\\\n\\u0001 \u2028😀"},null,"bind","nonce",7]',
    );
  });

  it('includes params and idempotency key matching Python test_remote_stage3_4.py', () => {
    const text = new TextDecoder().decode(signedText(
      'https://studio.example',
      'chats.send',
      { conversation_id: '00000000-0000-4000-8000-000000000001', limit: 20 },
      { expected_revision: 3, text: 'hello' },
      'idem-key-123',
      'bind-val',
      'nonce-val',
      9,
    ));
    expect(text).toBe(
      '["studio-remote-v1","https://studio.example","chats.send",'
      + '{"conversation_id":"00000000-0000-4000-8000-000000000001","limit":20},'
      + '{"expected_revision":3,"text":"hello"},"idem-key-123","bind-val","nonce-val",9]',
    );
  });

  it('refuses numbers that two languages could write differently', () => {
    expect(() => canonical(1.5)).toThrow();
    expect(() => canonical(2 ** 53)).toThrow();
  });

  it('uses base64url without padding', () => {
    expect(encode(new Uint8Array([251, 255, 254, 1]))).toBe('-__-AQ');
    expect([...decode('-__-AQ')]).toEqual([251, 255, 254, 1]);
  });
});
