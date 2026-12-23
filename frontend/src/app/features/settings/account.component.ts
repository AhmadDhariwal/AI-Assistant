import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiClientService } from '../../core/api/api-client.service';
import { AuthService } from '../../core/auth/auth.service';
import { UiIconComponent } from '../../shared/components/ui-icon.component';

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
  template: `
    <section class="ai-card ai-card--sectioned">
      <details (toggle)="refresh()">
        <summary class="ai-card__header ai-pointer">
          <span class="ai-card__title-group">
            <span class="ai-icon-well ai-icon-well--sm" aria-hidden="true"><ai-icon name="lock" /></span>
            <span>
              <span class="ai-card__title">Owner account &amp; devices</span>
              <span class="ai-card__subtitle ai-block">Manage password and revoke active browser sessions.</span>
            </span>
          </span>
          <span class="ai-btn ai-btn--sm">Manage</span>
        </summary>
        <div class="ai-card__body">
          <p class="ai-hint">Password changes sign out all sessions. Approved work can continue within its existing limits.</p>
          <form class="ai-field" (ngSubmit)="change()">
            <div class="ai-form-grid">
              <label class="ai-field">
                <span class="ai-label">Current password</span>
                <input
                  class="ai-input"
                  name="current"
                  type="password"
                  autocomplete="current-password"
                  [(ngModel)]="current"
                  required
                  maxlength="256"
                />
              </label>
              <label class="ai-field">
                <span class="ai-label">New password (15–256 characters)</span>
                <input
                  class="ai-input"
                  name="password"
                  type="password"
                  autocomplete="new-password"
                  [(ngModel)]="password"
                  required
                  minlength="15"
                  maxlength="256"
                />
              </label>
            </div>
            <div class="ai-row">
              <button class="ai-btn ai-btn--primary ai-btn--sm" [disabled]="!current || password.length < 15">Change password</button>
              <button class="ai-btn ai-btn--danger-outline ai-btn--sm" type="button" (click)="revoke()">Sign out all sessions</button>
            </div>
          </form>
          @if (message()) {
            <p class="ai-alert ai-alert--info" role="status">{{ message() }}</p>
          }
          @if (devices().length > 0) {
            <div class="ai-field">
              @for (device of devices(); track device.id) {
                <div class="ai-source-card ai-between">
                  <div>
                    <strong class="ai-text-card-sm">
                      Session #{{ device.id }} {{ device.current ? '(this browser)' : '' }}
                      · {{ device.remembered ? 'Remembered' : 'Standard' }}
                    </strong>
                    <p class="ai-hint ai-mono">
                      Started {{ device.created * 1000 | date:'medium' }} · Expires {{ device.expires * 1000 | date:'medium' }}
                    </p>
                  </div>
                  <button class="ai-btn ai-btn--sm" type="button" (click)="revoke(device)">Revoke #{{ device.id }}</button>
                </div>
              }
            </div>
          }
        </div>
      </details>
    </section>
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
