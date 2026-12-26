import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, ViewEncapsulation, inject, signal } from '@angular/core';
import { PhoneClient, Refusal } from './client';
import { DeviceService } from './device';

type View = 'loading' | 'unsupported' | 'offline' | 'unpaired' | 'ready' | 'compare' | 'signed_out' | 'connected';

interface Times {
  seconds_left: number;
  idle_seconds_left: number;
}

const CODE = /^#pair=([A-Za-z0-9_-]{22})$/;
const CHECK_MS = 2000;
const REFRESH_SECONDS = 30;
const MESSAGES: Record<string, string> = {
  PAIRING_REFUSED: 'The code was used, wrong or older than 60 seconds. Show a new code on the laptop and scan it.',
  SIGN_IN_FAILED: 'The laptop did not accept this sign-in. Try again.',
  UNAUTHORIZED: 'The session has ended. Sign in again.',
  NOT_PAIRED: 'The laptop has removed this phone. Pair it again from the laptop.',
  REMOTE_OFF: 'Remote access is off. Turn it on at the laptop.',
  OFFLINE: 'The laptop did not answer. Check that Tailscale is on and that remote access is turned on at the laptop.',
  RATE_LIMITED: 'Too many tries. Wait one minute.',
  TOO_MANY_STREAMS: 'Another test stream is already open.',
  WRONG_TAILNET_USER: 'Tailscale on this phone uses a different account than the laptop.',
};

@Component({
  selector: 'ph-root',
  standalone: true,
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './phone.component.html',
})
export class PhoneComponent implements OnInit {
  private readonly client = inject(PhoneClient);
  private readonly device = inject(DeviceService);
  private readonly destroyRef = inject(DestroyRef);
  readonly view = signal<View>('loading');
  readonly busy = signal(false);
  readonly message = signal('');
  readonly number = signal('');
  readonly left = signal(0);
  readonly idle = signal(0);
  readonly streaming = signal(false);
  readonly received = signal(0);
  private code = '';
  private end = 0;
  private idleEnd = 0;
  private refreshAt = 0;
  private stream: AbortController | null = null;

  ngOnInit(): void {
    const timer = setInterval(() => this.tick(), 1000);
    const pageShown = () => { if (!document.hidden && this.view() === 'connected') void this.refresh(); };
    const linkOpened = () => void this.begin();
    document.addEventListener('visibilitychange', pageShown);
    window.addEventListener('hashchange', linkOpened);
    this.destroyRef.onDestroy(() => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', pageShown);
      window.removeEventListener('hashchange', linkOpened);
      this.stream?.abort();
    });
    void this.begin();
  }

  async begin(): Promise<void> {
    const code = CODE.exec(location.hash)?.[1];
    // Out of the address bar and the history at once.
    if (location.hash) history.replaceState(null, '', location.pathname);
    if (code) this.code = code;
    this.message.set('');
    if (!window.isSecureContext || !window.PublicKeyCredential || !window.indexedDB) {
      this.view.set('unsupported');
      return;
    }
    await this.run(async () => {
      await this.client.connected();
      if (this.code) {
        this.view.set('ready');
      } else if (!(await this.device.load())) {
        this.view.set('unpaired');
      } else if (this.client.binding) {
        await this.refresh();
      } else {
        this.view.set('signed_out');
      }
    });
  }

  /** One try for each code. */
  async pair(): Promise<void> {
    const code = this.code;
    this.code = '';
    await this.run(async () => {
      const { key, point } = await this.device.newKey();
      const start = await this.client.open<{ pairing: string; challenge: string; user: string }>(
        'remote.pair_start', { code, device_key: point },
      );
      // The laptop accepts a code only while no phone is paired, so an older key here is useless.
      this.client.binding = '';
      const { passkey, ...proof } = await this.device.createPasskey(start.challenge, start.user);
      await this.device.save({ key, passkey, counter: 1 });
      void navigator.storage?.persist(); // So that Chrome does not clear the key when space is short.
      const response = await this.client.signed(
        'remote.pair_finish', { pairing: start.pairing, ...proof },
        { next: async () => ({ key, counter: 1 }), signedIn: false },
      );
      this.number.set(((await response.json()) as { number: string }).number);
      this.view.set('compare');
      void this.waitForOwner(start.pairing);
    }, 'unpaired');
  }

  private async waitForOwner(pairing: string): Promise<void> {
    while (this.view() === 'compare' && !this.destroyRef.destroyed) {
      await new Promise((resolve) => setTimeout(resolve, CHECK_MS));
      let state = 'waiting';
      try {
        state = (await this.client.read<{ state: string }>('remote.pair_check', { pairing })).state;
      } catch (error) {
        if (error instanceof Refusal && error.code !== 'OFFLINE' && error.code !== 'RATE_LIMITED') state = 'refused';
      }
      if (state === 'waiting') continue;
      this.number.set('');
      if (state === 'paired') {
        this.message.set('');
        this.view.set('signed_out');
      } else {
        await this.device.forget();
        this.message.set('The laptop did not confirm this phone. Start again with a new code.');
        this.view.set('unpaired');
      }
    }
  }

  async signIn(): Promise<void> {
    await this.run(async () => {
      const saved = await this.device.load();
      if (!saved) throw new Refusal('NOT_PAIRED');
      this.client.binding = '';
      const { challenge } = await this.client.open<{ challenge: string }>('remote.sign_in_start', {});
      const proof = await this.device.usePasskey(challenge, saved.passkey);
      const response = await this.client.signed('remote.sign_in', proof, { signedIn: false });
      const reply = (await response.json()) as Times & { binding: string };
      this.client.binding = reply.binding;
      this.show(reply);
    }, 'signed_out');
  }

  async signOut(): Promise<void> {
    this.stopStream();
    await this.run(async () => {
      await this.client.signed('remote.sign_out', {});
      this.client.binding = '';
      this.view.set('signed_out');
    });
  }

  async startStream(): Promise<void> {
    if (this.stream) return;
    const control = (this.stream = new AbortController());
    this.received.set(0);
    this.message.set('');
    try {
      const response = await this.client.signed('remote.test_stream', null, { signal: control.signal });
      this.streaming.set(true);
      const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
      let text = '';
      for (let part = await reader.read(); !part.done; part = await reader.read()) {
        const events = (text + part.value).split('\n\n');
        text = events.pop() ?? '';
        for (const event of events) {
          if (!event.startsWith('data: ')) continue;
          this.received.set((JSON.parse(event.slice(6)) as { number: number }).number);
        }
      }
      this.message.set('The test stream ended.');
    } catch (error) {
      if (!control.signal.aborted) {
        this.message.set(error instanceof Refusal ? this.explain(error.code) : 'The test stream was cut off.');
      }
    } finally {
      this.stream = null;
      this.streaming.set(false);
    }
    // It also ends when the session, the phone or remote access does.
    if (!control.signal.aborted && this.view() === 'connected') await this.refresh();
  }

  stopStream(): void {
    this.stream?.abort();
  }

  protected time(seconds: number): string {
    const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
    return parts.map((part) => String(part).padStart(2, '0')).join(':');
  }

  private async refresh(): Promise<void> {
    this.refreshAt = Date.now() + REFRESH_SECONDS * 1000;
    try {
      this.show(await this.client.read<Times>('remote.session'));
    } catch (error) {
      this.failed(error);
    }
  }

  private show(times: Times): void {
    this.end = Date.now() + times.seconds_left * 1000;
    this.idleEnd = Date.now() + times.idle_seconds_left * 1000;
    this.refreshAt = Date.now() + REFRESH_SECONDS * 1000;
    this.view.set('connected');
    this.count();
  }

  private count(): void {
    this.left.set(Math.max(0, Math.round((this.end - Date.now()) / 1000)));
    this.idle.set(Math.max(0, Math.round((this.idleEnd - Date.now()) / 1000)));
  }

  private tick(): void {
    if (this.view() !== 'connected') return;
    this.count();
    if (!document.hidden && Date.now() >= this.refreshAt) void this.refresh();
  }

  private explain(code: string): string {
    return MESSAGES[code] ?? 'The laptop refused this request.';
  }

  private failed(error: unknown, back?: View): void {
    const code = error instanceof Refusal ? error.code : '';
    const name = error instanceof DOMException ? ` (${error.name})` : '';
    this.message.set(code ? this.explain(code) : `The passkey was not used${name}. Try again.`);
    if (code === 'NOT_PAIRED') {
      this.client.binding = '';
      void this.device.forget();
      this.view.set('unpaired');
    } else if (code === 'UNAUTHORIZED') {
      this.client.binding = '';
      this.view.set('signed_out');
    } else if (code === 'OFFLINE' || code === 'REMOTE_OFF') {
      this.view.set('offline');
    } else if (back) {
      this.view.set(back);
    } else if (this.view() === 'loading') {
      this.view.set('offline');
    }
  }

  private async run(work: () => Promise<void>, back?: View): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.message.set('');
    try {
      await work();
    } catch (error) {
      this.failed(error, back);
    } finally {
      this.busy.set(false);
    }
  }
}
