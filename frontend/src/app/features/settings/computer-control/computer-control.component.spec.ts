import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../../core/api/api-client.service';
import { ApiError } from '../../../core/api/api.models';
import { ComputerControlComponent } from './computer-control.component';

const settings = (extra = {}) => ({
  available: true, damaged: false, revision: 3, open: false, power: false,
  sites: [{ name: 'YouTube', url: 'https://www.youtube.com/' }], programs: [], folders: [], ...extra,
});

async function render(request: ReturnType<typeof vi.fn>) {
  await TestBed.configureTestingModule({
    imports: [ComputerControlComponent],
    providers: [{ provide: ApiClientService, useValue: { request } }],
  }).compileComponents();
  const fixture = TestBed.createComponent(ComputerControlComponent);
  const settle = async () => {
    for (let i = 0; i < 4; i++) {
      fixture.detectChanges();
      await fixture.whenStable();
    }
    fixture.detectChanges();
  };
  await settle();
  const el = fixture.nativeElement as HTMLElement;
  const box = (id: string) => el.querySelector<HTMLInputElement>(`#ai-computer-${id}`)!;
  const type = async (list: string, name: string, place: string) => {
    for (const [field, value] of [['name', name], ['place', place]]) {
      const input = el.querySelectorAll<HTMLInputElement>(`[data-list="${list}"] form input`)[field === 'name' ? 0 : 1];
      input.value = value;
      input.dispatchEvent(new Event('input'));
    }
    el.querySelector<HTMLButtonElement>(`[data-list="${list}"] form button`)!.click();
    await settle();
  };
  return { el, box, type, settle };
}

describe('ComputerControlComponent', () => {
  it('shows everything off and says what it can and cannot do', async () => {
    const { el, box } = await render(vi.fn().mockResolvedValue(settings()));
    expect(box('open').checked).toBe(false);
    expect(box('power').checked).toBe(false);
    expect(el.querySelector('ai-badge')?.textContent).toContain('Off');
    expect(el.textContent).toContain('The text of a search goes to YouTube or Google.');
    expect(el.textContent).toContain('Your phone cannot use it.');
  });

  it('offers no switch if this start of Studio has no computer control', async () => {
    const { el } = await render(vi.fn().mockResolvedValue(settings({ available: false })));
    expect(el.querySelector('input')).toBeNull();
    expect(el.textContent).toContain('not available');
  });

  it('says that a damaged file means off', async () => {
    const { el } = await render(vi.fn().mockResolvedValue(settings({ damaged: true })));
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('everything is off');
  });

  it('saves a switch with the revision that it read', async () => {
    const request = vi.fn().mockResolvedValueOnce(settings()).mockResolvedValueOnce(settings({ revision: 4, open: true }));
    const { el, box, settle } = await render(request);
    box('open').click();
    await settle();
    const [path, sent] = request.mock.calls[1];
    expect(path).toBe('/api/v1/computer/settings');
    expect(sent.body).toEqual({
      revision: 3, open: true, power: false,
      sites: [{ name: 'YouTube', url: 'https://www.youtube.com/' }], programs: [], folders: [],
    });
    expect(el.querySelector('ai-badge')?.textContent).toContain('On');
  });

  it('never shows a switch as on that was not saved', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(settings())
      .mockRejectedValueOnce(new ApiError('The settings were changed in another window.', 409, 'SETTINGS_CHANGED'))
      .mockResolvedValue(settings());
    const { el, box, settle } = await render(request);
    box('power').click();
    await settle();
    expect(box('power').checked).toBe(false);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('another window');
  });

  it('adds and removes a line, and keeps the input if it was refused', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(settings())
      .mockRejectedValueOnce(new ApiError('Notepad: This program was not found.', 422, 'PROGRAM_NOT_FOUND'))
      .mockResolvedValueOnce(settings())
      .mockResolvedValueOnce(settings({ programs: [{ name: 'Notepad', path: 'C:\\n.exe' }] }))
      .mockResolvedValue(settings());
    const { el, type, settle } = await render(request);
    await type('programs', 'Notepad', 'C:\\no.exe');
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('was not found');
    expect(el.querySelectorAll<HTMLInputElement>(`[data-list="programs"] form input`)[1].value).toBe('C:\\no.exe');
    await type('programs', 'Notepad', 'C:\\n.exe');
    expect(request.mock.calls[3][1].body.programs).toEqual([{ name: 'Notepad', path: 'C:\\n.exe' }]);
    expect(el.querySelectorAll<HTMLInputElement>(`[data-list="programs"] form input`)[1].value).toBe('');
    el.querySelector<HTMLButtonElement>('[aria-label="Remove Notepad"]')!.click();
    await settle();
    expect(request.mock.calls[4][1].body.programs).toEqual([]);
  });

  it('refuses a name that could look like a second command', async () => {
    const request = vi.fn().mockResolvedValue(settings());
    const { el, type } = await render(request);
    await type('sites', 'a, lock the laptop', 'https://a.org/');
    expect(request).toHaveBeenCalledTimes(1);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('plain letters');
  });
});
