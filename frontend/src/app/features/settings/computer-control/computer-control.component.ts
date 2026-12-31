import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiError } from '../../../core/api/api.models';
import { ComputerSettings, ComputerStore } from '../../../core/state/computer.store';
import { UiBadgeComponent } from '../../../shared/components/ui-badge/ui-badge.component';

type ListName = 'sites' | 'programs' | 'folders';

const NAME = /^[A-Za-z0-9]+(?:[ .+_-][A-Za-z0-9]+)*\+{0,2}$/;

@Component({
  selector: 'ai-computer-control',
  standalone: true,
  imports: [FormsModule, UiBadgeComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './computer-control.component.html',
})
export class ComputerControlComponent implements OnInit {
  protected readonly computer = inject(ComputerStore);
  readonly busy = signal(false);
  readonly message = signal('');
  protected readonly on = computed(() => this.computer.on());
  protected readonly lists: { id: ListName; title: string; hint: string; example: string; place: string }[] = [
    { id: 'sites', title: 'Known websites', hint: 'They open without a question. To search one too, add its search address with {text} in place of the search text, on the same host. YouTube and Google get theirs if you leave it empty.', example: 'https://www.example.com/', place: 'Address' },
    { id: 'programs', title: 'Allowed programs', hint: 'The full path of one program with a window. After an update, remove it and add it again.', example: 'C:\\Windows\\System32\\notepad.exe', place: 'Full path' },
    { id: 'folders', title: 'Allowed folders', hint: 'Documents, pictures, audio and video in them can be opened. Choose single folders. A whole drive, your user folder, and all of Documents, Desktop or Downloads are refused. A new folder may only be opened, not changed.', example: 'C:\\Users\\Me\\Documents\\Invoices', place: 'Full path' },
  ];
  protected readonly names = signal<Record<ListName, string>>({ sites: '', programs: '', folders: '' });
  protected readonly places = signal<Record<ListName, string>>({ sites: '', programs: '', folders: '' });
  protected readonly searches = signal<Record<ListName, string>>({ sites: '', programs: '', folders: '' });
  protected readonly shorts = signal<Record<ListName, string>>({ sites: '', programs: '', folders: '' });
  protected readonly searchExample = 'https://www.example.com/search?q={text} (optional)';

  ngOnInit(): void {
    void this.computer.load();
  }

  protected entries(settings: ComputerSettings, list: ListName): { name: string; place: string; search?: string | null; short?: string; change?: boolean }[] {
    if (list === 'folders') {
      return settings.folders.map((entry) => ({ name: entry.name, place: entry.path, change: entry.change === true }));
    }
    if (list === 'programs') {
      return settings.programs.map((entry) => ({ name: entry.name, place: entry.path, short: entry.short?.join(', ') }));
    }
    return settings.sites.map((entry) => ({
      name: entry.name, place: entry.url, search: entry.search, short: entry.short?.join(', '),
    }));
  }

  protected write(field: 'names' | 'places' | 'searches' | 'shorts', list: ListName, value: string): void {
    this[field].update((all) => ({ ...all, [list]: value }));
  }

  async turn(group: 'open' | 'power' | 'change', event: Event): Promise<void> {
    const box = event.target as HTMLInputElement;
    await this.change((settings) => ({ ...settings, [group]: box.checked }));
    // Never show a switch that was not saved.
    box.checked = this.computer.settings()?.[group] ?? false;
  }

  /** The tick "May be changed" of one folder. */
  async tick(name: string, event: Event): Promise<void> {
    const box = event.target as HTMLInputElement;
    await this.change((settings) => ({
      ...settings,
      folders: settings.folders.map((entry) => (entry.name === name ? { ...entry, change: box.checked } : entry)),
    }));
    // Never show a tick that was not saved.
    box.checked = this.computer.settings()?.folders.find((entry) => entry.name === name)?.change === true;
  }

  remove(list: ListName, name: string): Promise<boolean> {
    return this.change((settings) => ({
      ...settings,
      [list]: (settings[list] as { name: string }[]).filter((entry) => entry.name !== name),
    }));
  }

  async add(list: ListName): Promise<void> {
    const name = this.names()[list].trim();
    const place = this.places()[list].trim();
    if (!NAME.test(name) || name.length > 40) {
      this.message.set('A name has at most 40 plain letters and digits, with single spaces or hyphens.');
      return;
    }
    const search = this.searches()[list].trim();
    const short = this.shorts()[list].split(',').map((item) => item.trim()).filter(Boolean);
    if (short.length > 5 || short.some((item) => !NAME.test(item) || item.length > 40)) {
      this.message.set('Write at most 5 short names with commas between them. They have the same letters as a name.');
      return;
    }
    const entry = {
      ...(list === 'sites' ? { name, url: place } : { name, path: place }),
      ...(search ? { search } : {}),
      ...(short.length ? { short } : {}),
    };
    const added = await this.change((settings) => ({ ...settings, [list]: [...settings[list], entry] }));
    if (added) {
      this.write('names', list, '');
      this.write('places', list, '');
      this.write('searches', list, '');
      this.write('shorts', list, '');
    }
  }

  private async change(edit: (settings: ComputerSettings) => ComputerSettings): Promise<boolean> {
    const settings = this.computer.settings();
    if (!settings || this.busy()) return false;
    this.busy.set(true);
    this.message.set('');
    try {
      await this.computer.save(edit(settings));
      return true;
    } catch (error) {
      this.message.set(
        error instanceof ApiError && error.code !== 'INVALID_INPUT'
          ? error.message
          : 'This was not saved. A website needs a plain https address, a search address needs the same host and {text} once, ' +
            'and a list has at most 20 lines.',
      );
      await this.computer.load();
      return false;
    } finally {
      this.busy.set(false);
    }
  }
}
