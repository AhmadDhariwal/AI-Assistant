import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../../core/api/api-client.service';
import { RemoteAccessComponent } from './remote-access.component';

const status = (state: string, extra = {}) => ({
  state, seconds_left: 0, ends_at: null, published: false, warning: null, ...extra,
});

async function render(request: ReturnType<typeof vi.fn>) {
  await TestBed.configureTestingModule({
    imports: [RemoteAccessComponent],
    providers: [{ provide: ApiClientService, useValue: { request } }],
  }).compileComponents();
  const fixture = TestBed.createComponent(RemoteAccessComponent);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  return { fixture, el, button: () => el.querySelector('button') };
}

describe('RemoteAccessComponent', () => {
  it('says "Not installed" and offers no button before setup', async () => {
    const { el, button } = await render(vi.fn().mockResolvedValue(status('not_installed')));
    expect(el.textContent).toContain('Not installed');
    expect(button()).toBeNull();
  });

  it('turns on, shows that no phone can connect, then turns off', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(status('off'))
      .mockResolvedValueOnce(status('on', { seconds_left: 43200, ends_at: '2026-12-27T00:00:00Z' }))
      .mockResolvedValue(status('off'));
    const { fixture, el, button } = await render(request);
    await fixture.componentInstance.power(true);
    fixture.detectChanges();
    expect(request).toHaveBeenLastCalledWith('/api/v1/remote/power', { method: 'POST', body: { on: true } });
    expect(el.textContent).toContain('No phone can connect yet');
    expect(button()?.textContent).toContain('Turn off');
    await fixture.componentInstance.power(false);
    fixture.detectChanges();
    expect(button()?.textContent).toContain('Turn on');
  });

  it('never keeps an old state when the status cannot be read', async () => {
    const request = vi.fn().mockResolvedValueOnce(status('off')).mockRejectedValue(new Error('down'));
    const { fixture, el, button } = await render(request);
    await fixture.componentInstance.power(false);
    fixture.detectChanges();
    expect(el.textContent).toContain('Could not confirm that remote access is off');
    expect(el.textContent).toContain('Status could not be read');
    expect(button()).toBeNull();
  });

  it('shows a warning from the core', async () => {
    const { el } = await render(vi.fn().mockResolvedValue(status('unavailable', { warning: 'Service did not stop.' })));
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Service did not stop.');
  });
});
