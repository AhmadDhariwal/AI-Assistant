import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { ApiClientService } from '../../../core/api/api-client.service';
import { BadgeVariant, UiBadgeComponent } from '../../../shared/components/ui-badge/ui-badge.component';
import { UiIconComponent } from '../../../shared/components/ui-icon/ui-icon.component';

type RemoteState = 'not_installed' | 'off' | 'starting' | 'on' | 'stopping' | 'unavailable';

interface RemoteStatus {
  state: RemoteState;
  seconds_left: number;
  ends_at: string | null;
  published: boolean;
  warning: string | null;
}

const LABELS: Record<RemoteState, string> = {
  not_installed: 'Not installed',
  off: 'Off',
  starting: 'Turning on',
  on: 'On',
  stopping: 'Turning off',
  unavailable: 'Unavailable',
};
const POLL_MS = 5000;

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
    const timer = setInterval(() => void this.refresh(), POLL_MS);
    this.destroyRef.onDestroy(() => clearInterval(timer));
  }

  async refresh(): Promise<void> {
    if (this.busy()) return;
    try {
      const status = await this.api.request<RemoteStatus>('/api/v1/remote');
      if (!this.busy()) this.status.set(status);
    } catch {
      // Never keep showing an old "off".
      if (!this.busy()) this.status.set(null);
    }
  }

  async power(on: boolean): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.message.set('');
    try {
      this.status.set(await this.api.request<RemoteStatus>('/api/v1/remote/power', { method: 'POST', body: { on } }));
    } catch {
      this.message.set(on ? 'Remote access was not turned on.' : 'Could not confirm that remote access is off.');
    } finally {
      this.busy.set(false);
    }
    if (this.message()) await this.refresh();
  }
}
