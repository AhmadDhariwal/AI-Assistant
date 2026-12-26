import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { ApiClientService } from '../../../core/api/api-client.service';
import { BadgeVariant, UiBadgeComponent } from '../../../shared/components/ui-badge/ui-badge.component';
import { UiIconComponent } from '../../../shared/components/ui-icon/ui-icon.component';
import { qrPath } from './qr';

type RemoteState = 'not_installed' | 'off' | 'starting' | 'on' | 'stopping' | 'unavailable';

interface RemoteStatus {
  state: RemoteState;
  seconds_left: number;
  ends_at: string | null;
  published: boolean;
  warning: string | null;
  address: string;
  phone: { paired_at: string; signed_in_at: string | null; signed_in: boolean; streams: number } | null;
  pairing: { stage: 'code' | 'creating' | 'compare' | 'paired' | 'refused'; seconds_left: number; number: string | null } | null;
}

const LABELS: Record<RemoteState, string> = {
  not_installed: 'Not installed',
  off: 'Off',
  starting: 'Turning on',
  on: 'On',
  stopping: 'Turning off',
  unavailable: 'Unavailable',
};
const POLL_SECONDS = 5;
const UNCONFIRMED = 'Could not confirm that remote access is off.';

@Component({
  selector: 'ai-remote-access',
  standalone: true,
  imports: [DatePipe, UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './remote-access.component.html',
})
export class RemoteAccessComponent implements OnInit {
  private readonly api = inject(ApiClientService);
  private readonly destroyRef = inject(DestroyRef);
  readonly status = signal<RemoteStatus | null>(null);
  readonly busy = signal(false);
  readonly message = signal('');
  /** The one-time code as a picture. Kept only while it can be used. */
  readonly code = signal('');
  readonly codeLeft = signal(0);
  protected readonly timeLeft = signal('');
  private codeEnd = 0;
  private end = 0;
  private ticks = 0;
  protected readonly label = computed(() => {
    const status = this.status();
    return status ? LABELS[status.state] ?? 'Unknown' : 'Unknown';
  });
  protected readonly variant = computed<BadgeVariant>(() => {
    const state = this.status()?.state;
    if (state === 'on') return 'warning';
    return state === 'unavailable' ? 'danger' : 'neutral';
  });

  ngOnInit(): void {
    void this.refresh();
    const timer = setInterval(() => this.tick(), 1000);
    this.destroyRef.onDestroy(() => clearInterval(timer));
  }

  private tick(): void {
    this.count();
    this.ticks += 1;
    if (this.code() || this.status()?.pairing || this.ticks % POLL_SECONDS === 0) void this.refresh();
  }

  private count(): void {
    const left = Math.max(0, Math.round((this.end - Date.now()) / 60_000));
    this.timeLeft.set(`${Math.floor(left / 60)} h ${left % 60} min`);
    this.codeLeft.set(Math.max(0, Math.ceil((this.codeEnd - Date.now()) / 1000)));
    if (!this.codeLeft()) this.code.set('');
  }

  private show(status: RemoteStatus | null): void {
    this.status.set(status);
    this.end = Date.now() + (status?.seconds_left ?? 0) * 1000;
    if (status?.pairing?.stage !== 'code') this.codeEnd = 0;
    this.count();
  }

  async refresh(): Promise<void> {
    if (this.busy()) return;
    try {
      const status = await this.api.request<RemoteStatus>('/api/v1/remote');
      if (!this.busy()) this.show(status);
    } catch {
      // Never keep showing an old "off".
      if (!this.busy()) this.show(null);
    }
  }

  power(on: boolean): Promise<void> {
    return this.change('/api/v1/remote/power', { on }, on ? 'Remote access was not turned on.' : UNCONFIRMED);
  }

  async pair(): Promise<void> {
    await this.run(async () => {
      const reply = await this.api.request<{ url: string; seconds_left: number }>(
        '/api/v1/remote/pairing', { method: 'POST', body: {} },
      );
      this.code.set(qrPath(reply.url));
      this.codeEnd = Date.now() + reply.seconds_left * 1000;
      this.count();
    }, 'No code could be made. Check that remote access is on and that no phone is paired.');
    await this.refresh();
  }

  decide(accept: boolean): Promise<void> {
    const number = this.status()?.pairing?.number ?? '';
    return this.change('/api/v1/remote/pairing/decision', { number, accept }, 'The phone was not paired. Start again with a new code.');
  }

  revoke(): Promise<void> {
    return this.change('/api/v1/remote/phone/revoke', {}, 'Could not confirm that the phone was removed. Turn remote access off.');
  }

  private async change(path: string, body: object, failure: string): Promise<void> {
    await this.run(async () => this.show(await this.api.request<RemoteStatus>(path, { method: 'POST', body })), failure);
    if (this.message()) await this.refresh();
  }

  private async run(work: () => Promise<void>, failure: string): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.message.set('');
    try {
      await work();
    } catch {
      this.message.set(failure);
    } finally {
      this.busy.set(false);
    }
  }
}
