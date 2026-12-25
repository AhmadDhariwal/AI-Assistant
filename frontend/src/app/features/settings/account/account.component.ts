import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiClientService } from '../../../core/api/api-client.service';
import { AuthService } from '../../../core/auth/auth.service';
import { UiIconComponent } from '../../../shared/components/ui-icon/ui-icon.component';

interface Device {
  id: number;
  current: boolean;
  remembered: boolean;
  created: number;
  expires: number;
}

@Component({
  selector: 'ai-account',
  standalone: true,
  imports: [FormsModule, DatePipe, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './account.component.html',
})
export class AccountComponent {
  private readonly api = inject(ApiClientService);
  private readonly auth = inject(AuthService);
  readonly devices = signal<Device[]>([]);
  readonly message = signal('');
  current = '';
  password = '';

  async refresh(): Promise<void> {
    try {
      this.devices.set(await this.api.request<Device[]>('/api/v1/account/devices'));
    } catch {
      this.message.set('Unable to load sessions.');
    }
  }

  async revoke(device?: Device): Promise<void> {
    try {
      await this.api.request('/api/v1/account/revoke', { method: 'POST', body: { device: device?.id ?? null } });
      if (!device || device.current) this.auth.clearSession('Signed out.');
      else await this.refresh();
    } catch {
      this.message.set('Could not revoke session. Refresh and try again.');
    }
  }

  async change(): Promise<void> {
    const body = { current: this.current, password: this.password };
    this.current = '';
    this.password = '';
    try {
      await this.api.request('/api/v1/account/password', { method: 'POST', body });
      this.auth.clearSession('Password changed. Sign in again.');
    } catch {
      this.message.set('Password change failed. Check your password or retry later.');
    }
  }
}
