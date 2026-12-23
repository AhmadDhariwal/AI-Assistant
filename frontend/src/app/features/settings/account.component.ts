import { Component, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiClientService } from '../../core/api/api-client.service';
import { AuthService } from '../../core/auth/auth.service';

interface Device {
  id: number;
  current: boolean;
  remembered: boolean;
  created: number;
  expires: number;
}

@Component({
  selector: 'ai-account',
  imports: [FormsModule, DatePipe],
  template: `
    <details class="ai-field" (toggle)="refresh()">
      <summary class="ai-btn">Owner account &amp; devices</summary>
      <p class="ai-hint">Password changes sign out all sessions. Approved work can continue within its existing limits.</p>
      <form class="ai-field" (ngSubmit)="change()">
        <label>Current password
          <input class="ai-input" name="current" type="password" autocomplete="current-password"
            [(ngModel)]="current" required maxlength="256" />
        </label>
        <label>New password (15–256 characters)
          <input class="ai-input" name="password" type="password" autocomplete="new-password"
            [(ngModel)]="password" required minlength="15" maxlength="256" />
        </label>
        <button class="ai-btn ai-btn--primary" [disabled]="!current || password.length < 15">Change password</button>
      </form>
      <p role="status">{{ message() }}</p>
      @for (device of devices(); track device.id) {
        <div class="ai-between">
          <div>Session #{{ device.id }} {{ device.current ? '(this browser)' : '' }}
            · {{ device.remembered ? 'Remembered' : 'Standard' }}
            <p class="ai-hint">Started {{ device.created * 1000 | date:'medium' }} ·
              Expires {{ device.expires * 1000 | date:'medium' }}</p>
          </div>
          <button class="ai-btn" (click)="revoke(device)">Revoke #{{ device.id }}</button>
        </div>
      }
      <button class="ai-btn" (click)="revoke()">Sign out all sessions</button>
    </details>
  `,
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
    this.current = this.password = '';
    try {
      await this.api.request('/api/v1/account/password', { method: 'POST', body });
      this.auth.clearSession('Password changed. Sign in again.');
    } catch {
      this.message.set('Password change failed. Check your password or retry later.');
    }
  }
}
