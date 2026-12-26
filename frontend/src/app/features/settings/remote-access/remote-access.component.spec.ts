import { TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../../core/api/api-client.service';
import { qrModules } from './qr';
import { RemoteAccessComponent } from './remote-access.component';

const status = (state: string, extra = {}) => ({
  state, seconds_left: 0, ends_at: null, published: false, warning: null,
  address: 'https://studio.example', phone: null, pairing: null, ...extra,
});
const on = (extra = {}) => status('on', { seconds_left: 43200, ends_at: '2026-12-27T00:00:00Z', published: true, ...extra });
const CODE = { url: 'https://studio.example/#pair=AbCdEfGhIjKlMnOpQrStUv', seconds_left: 60 };

async function render(request: ReturnType<typeof vi.fn>) {
  await TestBed.configureTestingModule({
    imports: [RemoteAccessComponent],
    providers: [{ provide: ApiClientService, useValue: { request } }],
  }).compileComponents();
  const fixture = TestBed.createComponent(RemoteAccessComponent);
  const settle = async () => {
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  };
  await settle();
  const el = fixture.nativeElement as HTMLElement;
  const button = (text: string) => [...el.querySelectorAll('button')].find((item) => item.textContent?.includes(text));
  const click = async (text: string) => {
    button(text)!.click();
    for (let i = 0; i < 4; i++) await settle();
  };
  return { fixture, el, button, click, settle };
}

afterEach(() => vi.useRealTimers());

describe('RemoteAccessComponent', () => {
  it('says "Not installed" and offers no button before setup', async () => {
    const { el } = await render(vi.fn().mockResolvedValue(status('not_installed')));
    expect(el.textContent).toContain('Not installed');
    expect(el.querySelector('button')).toBeNull();
  });

  it('turns on, shows the address and the time left, then turns off', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(status('off')).mockResolvedValueOnce(on()).mockResolvedValue(status('off'));
    const { el, click, button } = await render(request);
    expect(button('Pair a phone')).toBeUndefined();
    await click('Turn on');
    expect(request).toHaveBeenLastCalledWith('/api/v1/remote/power', { method: 'POST', body: { on: true } });
    expect(el.textContent).toContain('12 h 0 min left');
    expect(el.textContent).toContain('https://studio.example');
    await click('Turn off');
    expect(button('Turn on')).toBeDefined();
  });

  it('never keeps an old state when the status cannot be read', async () => {
    const request = vi.fn().mockResolvedValueOnce(on()).mockRejectedValue(new Error('down'));
    const { el, click } = await render(request);
    await click('Turn off');
    expect(el.textContent).toContain('Could not confirm that remote access is off');
    expect(el.textContent).toContain('Status could not be read');
    expect(el.querySelector('button')).toBeNull();
  });

  it('shows a warning from the core', async () => {
    const { el } = await render(vi.fn().mockResolvedValue(status('unavailable', { warning: 'Service did not stop.' })));
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Service did not stop.');
  });

  it('shows the code, compares the number, then shows and removes the phone', async () => {
    let now = on();
    const request = vi.fn(async (path: string, options?: { body: unknown }) => {
      if (path.endsWith('/pairing')) {
        now = on({ pairing: { stage: 'code', seconds_left: 60, number: null } });
        return CODE;
      }
      if (path.endsWith('/decision')) {
        expect(options?.body).toEqual({ number: '012345', accept: true });
        now = on({ phone: { paired_at: '2026-12-26T00:00:00Z', signed_in_at: null, signed_in: false, streams: 0 } });
      }
      if (path.endsWith('/revoke')) now = on();
      return now;
    });
    const { fixture, el, click, settle, button } = await render(request);
    await click('Pair a phone');
    expect(el.querySelector('svg.ai-remote-qr path')?.getAttribute('d')).toContain('M0 0h1v1h-1z');
    expect(el.innerHTML).not.toContain('AbCdEfGh');
    now = on({ pairing: { stage: 'compare', seconds_left: 100, number: '012345' } });
    await fixture.componentInstance.refresh();
    await settle();
    expect(el.querySelector('svg.ai-remote-qr')).toBeNull();
    expect(el.textContent).toContain('012345');
    await click('Yes, pair');
    expect(el.textContent).toContain('Not signed in.');
    expect(button('Pair a phone')).toBeUndefined();
    await click('Remove phone');
    expect(el.textContent).toContain('No phone is paired.');
  });

  it('removes the code when its time is over', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    const waiting = on({ pairing: { stage: 'code', seconds_left: 60, number: null } });
    const request = vi.fn(async (path: string) => (path.endsWith('/pairing') ? CODE : waiting));
    const { el, settle, fixture } = await render(request);
    await fixture.componentInstance.pair();
    await settle();
    expect(el.querySelector('svg.ai-remote-qr')).not.toBeNull();
    vi.advanceTimersByTime(61_000);
    await settle();
    expect(el.querySelector('svg.ai-remote-qr')).toBeNull();
  });
});

describe('qrModules', () => {
  it('stays the same as the code that was read back with a separate QR reader', async () => {
    const text = qrModules('https://studio.tail7a1eab.ts.net/#pair=AbCdEfGhIjKlMnOpQrStUv')
      .map((row) => row.map(Number).join('')).join('');
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    expect([...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')).toBe('0bdd95665375bb668c595a7247ed2fdb0719cd43b42cf473eaf5dcea7a69c9f4');
  });

  it('refuses text that does not fit', () => expect(() => qrModules('x'.repeat(85))).toThrow());
});
