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
    { id: 'sites', title: 'Known websites', hint: 'They open without a question.', example: 'https://www.example.com/', place: 'Address' },
    { id: 'programs', title: 'Allowed programs', hint: 'The full path of one program with a window. After an update, remove it and add it again.', example: 'C:\\Windows\\System32\\notepad.exe', place: 'Full path' },
    { id: 'folders', title: 'Allowed folders', hint: 'Documents, pictures, audio and video in them can be opened.', example: 'C:\\Users\\Me\\Documents', place: 'Full path' },
  ];
  protected readonly names = signal<Record<ListName, string>>({ sites: '', programs: '', folders: '' });
  protected readonly places = signal<Record<ListName, string>>({ sites: '', programs: '', folders: '' });

  ngOnInit(): void {
    void this.computer.load();
  }

  protected entries(settings: ComputerSettings, list: ListName): { name: string; place: string }[] {
    return list === 'sites'
      ? settings.sites.map((entry) => ({ name: entry.name, place: entry.url }))
      : settings[list].map((entry) => ({ name: entry.name, place: entry.path }));
  }

  protected write(field: 'names' | 'places', list: ListName, value: string): void {
    this[field].update((all) => ({ ...all, [list]: value }));
  }

  async turn(group: 'open' | 'power', event: Event): Promise<void> {
    const box = event.target as HTMLInputElement;
    await this.change((settings) => ({ ...settings, [group]: box.checked }));
    // Never show a switch that was not saved.
    box.checked = this.computer.settings()?.[group] ?? false;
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
    const entry = list === 'sites' ? { name, url: place } : { name, path: place };
    const added = await this.change((settings) => ({ ...settings, [list]: [...settings[list], entry] }));
    if (added) {
      this.write('names', list, '');
      this.write('places', list, '');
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
          : 'This was not saved. A website needs a plain https address, and a list has at most 20 lines.',
      );
      await this.computer.load();
      return false;
    } finally {
      this.busy.set(false);
    }
  }
}
