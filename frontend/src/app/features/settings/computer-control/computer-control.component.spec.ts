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
  const field = (list: string, name: string, value: string) => {
    const input = el.querySelector<HTMLInputElement>(`[data-list="${list}"] [data-field="${name}"]`)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  };
  return { el, box, type, field, settle };
}

describe('ComputerControlComponent', () => {
  it('shows everything off and says what it can and cannot do', async () => {
    const { el, box } = await render(vi.fn().mockResolvedValue(settings()));
    expect(box('open').checked).toBe(false);
    expect(box('power').checked).toBe(false);
    expect(el.querySelector('ai-badge')?.textContent).toContain('Off');
    expect(el.textContent).toContain('The text of a search goes to the website that you name.');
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

  it('adds a website with a search address and short names', async () => {
    const saved = { name: 'Wikipedia', url: 'https://en.wikipedia.org/', search: 'https://en.wikipedia.org/?search={text}', short: ['wiki', 'wp'] };
    const request = vi.fn().mockResolvedValueOnce(settings()).mockResolvedValue(settings({ sites: [saved] }));
    const { el, type, field } = await render(request);
    field('sites', 'search', saved.search);
    field('sites', 'short', ' wiki, wp ,');
    await type('sites', saved.name, saved.url);
    expect(request.mock.calls[1][1].body.sites[1]).toEqual(saved);
    expect(el.querySelector('[data-list="sites"]')?.textContent).toContain('Search: ' + saved.search);
    expect(el.querySelector('[data-list="sites"]')?.textContent).toContain('Short names: wiki, wp');
    expect(el.querySelector<HTMLInputElement>('[data-list="sites"] [data-field="search"]')?.value).toBe('');
    expect(el.querySelector<HTMLInputElement>('[data-list="sites"] [data-field="short"]')?.value).toBe('');
  });

  it('leaves out an empty search address, so that the usual one can be used', async () => {
    const request = vi.fn().mockResolvedValue(settings({ sites: [] }));
    const { type } = await render(request);
    await type('sites', 'YouTube', 'https://www.youtube.com/');
    expect(request.mock.calls[1][1].body.sites).toEqual([{ name: 'YouTube', url: 'https://www.youtube.com/' }]);
  });

  it('turns WhatsApp on by its own switch and says that Studio never sends', async () => {
    const request = vi.fn().mockResolvedValueOnce(settings()).mockResolvedValue(settings({ revision: 4, whatsapp: true }));
    const { el, box, settle } = await render(request);
    expect(box('whatsapp').checked).toBe(false);
    expect(el.textContent).toContain('Studio never sends');
    box('whatsapp').click();
    await settle();
    expect(request.mock.calls[1][1].body).toMatchObject({ whatsapp: true, open: false, power: false });
    expect(box('whatsapp').checked).toBe(true);
    expect(el.querySelector('ai-badge')?.textContent).toContain('On');
  });

  it('adds and removes a person, and takes only spaces and hyphens out of a number', async () => {
    const saved = { name: 'Sara', number: '+447700900123' };
    const request = vi.fn().mockResolvedValueOnce(settings()).mockResolvedValue(settings({ people: [saved] }));
    const { el, type, settle } = await render(request);
    await type('people', 'Sara', '+44 7700-900 123');
    expect(request.mock.calls[1][1].body.people).toEqual([saved]);
    expect(el.querySelector('[data-list="people"]')?.textContent).toContain('+447700900123');
    expect(el.querySelectorAll('[data-list="people"] form input').length).toBe(2);
    el.querySelector<HTMLButtonElement>('[aria-label="Remove Sara"]')!.click();
    await settle();
    expect(request.mock.calls[2][1].body.people).toEqual([]);
  });

  it.each(['07700900123', '447700900123', '0044 7700 900123', '+44 (0)7700 900123', '+0447700900123', '+4477', '+4477009001234567', ''])(
    'does not guess what the number %s means', async (number) => {
      const request = vi.fn().mockResolvedValue(settings());
      const { el, type } = await render(request);
      await type('people', 'Sara', number);
      expect(request).toHaveBeenCalledTimes(1);
      expect(el.querySelector('[role="alert"]')?.textContent).toContain('country code');
    });

  it('offers short names for programs, and only a name and a path for folders', async () => {
    const request = vi.fn().mockResolvedValue(settings());
    const { el, type, field } = await render(request);
    expect(el.querySelectorAll('[data-list="programs"] form input').length).toBe(3);
    expect(el.querySelectorAll('[data-list="folders"] form input').length).toBe(2);
    field('programs', 'short', 'np');
    await type('programs', 'Notepad', 'C:\\n.exe');
    expect(request.mock.calls[1][1].body.programs).toEqual([{ name: 'Notepad', path: 'C:\\n.exe', short: ['np'] }]);
  });

  it('refuses more than five short names, or one that could look like a command', async () => {
    const request = vi.fn().mockResolvedValue(settings());
    const { el, type, field } = await render(request);
    for (const short of ['a,b,c,d,e,f', 'open: it']) {
      field('programs', 'short', short);
      await type('programs', 'Notepad', 'C:\\n.exe');
      expect(el.querySelector('[role="alert"]')?.textContent).toContain('at most 5 short names');
    }
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('has its own switch for changes, and no folder may be changed at first', async () => {
    const folders = [{ name: 'Work', path: 'C:\\Work', change: false }];
    const request = vi.fn()
      .mockResolvedValueOnce(settings({ change: false, folders }))
      .mockResolvedValue(settings({ change: true, folders }));
    const { el, box, settle } = await render(request);
    expect(box('change').checked).toBe(false);
    expect(el.querySelector<HTMLInputElement>('[data-change="Work"]')!.checked).toBe(false);
    expect(el.textContent).toContain('always asks for your approval');
    box('change').click();
    await settle();
    expect(request.mock.calls[1][1].body).toMatchObject({ open: false, power: false, change: true, folders });
    expect(el.querySelector('ai-badge')?.textContent).toContain('On');
  });

  it('saves the tick of one folder and keeps the others', async () => {
    const folders = [{ name: 'Work', path: 'C:\\Work', change: false }, { name: 'Shown', path: 'C:\\Shown', change: false }];
    const request = vi.fn()
      .mockResolvedValueOnce(settings({ folders }))
      .mockResolvedValue(settings({ folders: [{ ...folders[0], change: true }, folders[1]] }));
    const { el, settle } = await render(request);
    el.querySelector<HTMLInputElement>('[data-change="Work"]')!.click();
    await settle();
    expect(request.mock.calls[1][1].body.folders).toEqual([{ ...folders[0], change: true }, folders[1]]);
    expect(el.querySelector<HTMLInputElement>('[data-change="Work"]')!.checked).toBe(true);
    expect(el.querySelector<HTMLInputElement>('[data-change="Shown"]')!.checked).toBe(false);
  });

  it('never shows a tick that was not saved', async () => {
    const folders = [{ name: 'Work', path: 'C:\\Work', change: false }];
    const request = vi.fn()
      .mockResolvedValueOnce(settings({ folders }))
      .mockRejectedValueOnce(new ApiError('The settings were changed in another window.', 409, 'SETTINGS_CHANGED'))
      .mockResolvedValue(settings({ folders }));
    const { el, settle } = await render(request);
    el.querySelector<HTMLInputElement>('[data-change="Work"]')!.click();
    await settle();
    expect(el.querySelector<HTMLInputElement>('[data-change="Work"]')!.checked).toBe(false);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('another window');
  });

  it('adds a new folder without the tick', async () => {
    const request = vi.fn().mockResolvedValue(settings());
    const { type } = await render(request);
    await type('folders', 'Work', 'C:\\Work');
    expect(request.mock.calls[1][1].body.folders).toEqual([{ name: 'Work', path: 'C:\\Work' }]);
  });

  it('keeps search addresses and short names when a switch is saved', async () => {
    const sites = [{ name: 'A', url: 'https://a.org/', search: 'https://a.org/?q={text}', short: ['b'] }];
    const request = vi.fn().mockResolvedValue(settings({ sites }));
    const { box, settle } = await render(request);
    box('open').click();
    await settle();
    expect(request.mock.calls[1][1].body.sites).toEqual(sites);
  });

  it('separates name, address, search address and short names cleanly in list entries', async () => {
    const site = {
      name: 'Wikipedia',
      url: 'https://en.wikipedia.org/',
      search: 'https://en.wikipedia.org/w/index.php?search={text}',
      short: ['wiki', 'wp'],
    };
    const program = { name: 'Notepad', path: 'C:\\Windows\\notepad.exe', short: ['np'] };
    const folder = { name: 'Work', path: 'C:\\Work', change: false };
    const person = { name: 'Sara', number: '+447700900123' };
    const { el } = await render(vi.fn().mockResolvedValue(settings({
      sites: [site], programs: [program], folders: [folder], people: [person],
    })));
    const siteDetails = el.querySelector('[data-list="sites"] .ai-computer-entry__details');
    expect(siteDetails).not.toBeNull();
    const parts = Array.from(siteDetails!.children).map((child) => child.textContent?.trim());
    expect(parts).toEqual([
      'Wikipedia',
      'https://en.wikipedia.org/',
      'Search: https://en.wikipedia.org/w/index.php?search={text}',
      'Short names: wiki, wp',
    ]);
    for (const list of ['programs', 'folders', 'people']) {
      expect(el.querySelector(`[data-list="${list}"] .ai-computer-entry__details`)).not.toBeNull();
    }
  });
});
