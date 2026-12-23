import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiClientService } from '../core/api/api-client.service';
import { ApiError } from '../core/api/api.models';
import { AuthService } from '../core/auth/auth.service';
import { UiIconComponent } from '../shared/components/ui-icon.component';

@Component({
  selector: 'ai-pairing-gate',
  standalone: true,
  imports: [FormsModule, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <main class="ai-pair-screen">
      <section class="ai-pair-card" aria-labelledby="ai-pair-heading">
        <div class="ai-pair-card__brand">
          <div class="ai-pair-card__logo">
            <ai-icon name="bot" />
          </div>
          <div>
            <h1 id="ai-pair-heading" class="ai-pair-card__title">AI Assistant</h1>
            <p class="ai-hint">Local-first permission-controlled workstation</p>
          </div>
        </div>

        @if (!auth.isAllowedOrigin()) {
          <div class="ai-alert ai-alert--warning" role="alert">
            <ai-icon name="alert" />
            <span>
              Pairing is available at
              <a [href]="auth.getCanonicalOrigin() + '/'">{{ auth.getCanonicalOrigin() }}/</a>.
            </span>
          </div>
        } @else {
          @if (auth.lastMessage()) {
            <div class="ai-alert ai-alert--info" role="status">
              <ai-icon name="lock" />
              <span>{{ auth.lastMessage() }}</span>
            </div>
          }

          @if (errorMessage()) {
            <div class="ai-alert ai-alert--danger" role="alert">
              <ai-icon name="alert" />
              <span>{{ errorMessage() }}</span>
            </div>
          }

          @if (!auth.isCanonicalOrigin()) {
            <a href="http://127.0.0.1:8000/">Open the local owner sign-in</a>
          } @else {
            <form class="ai-field ai-gap-md" (ngSubmit)="submit()">
              <h2>{{ labels[mode] }}</h2>
              @if (mode !== 'login') {
                <p class="ai-hint">Type pair in the launcher. Use its one-time code and choose a password of 15–256 characters.
                  Recovery signs out every device.</p>
                <label for="ai-pairing-code">Pairing code</label>
                <input id="ai-pairing-code" class="ai-input" name="code" type="password"
                  autocomplete="off" [(ngModel)]="code" required maxlength="22" />
              }
              <label for="owner-password">{{ mode === 'login' ? 'Password' : 'New password' }}</label>
              <input class="ai-input" id="owner-password" name="password" type="password"
                [autocomplete]="mode === 'login' ? 'current-password' : 'new-password'"
                [(ngModel)]="password" required minlength="15" maxlength="256" />
              <label><input type="checkbox" name="remember" [(ngModel)]="remember" />
                Remember this device for 7 days</label>
              <button class="ai-btn ai-btn--primary" id="ai-pair-submit" type="submit"
                [disabled]="submitting() || password.length < 15 || (mode !== 'login' && code.trim().length !== 22)">
                {{ submitting() ? 'Checking…' : labels[mode] }}
              </button>
              @for (option of modes; track option) {
                @if (option !== mode) {
                  <button class="ai-btn" type="button" [disabled]="submitting()"
                    (click)="mode = option; password = code = ''; errorMessage.set(null)">{{ labels[option] }}</button>
                }
              }
            </form>
          }
        }
        <div class="ai-pair-card__trust"><ai-icon name="shield" /> Local access only</div>
      </section>
    </main>
  `,
})
export class PairingGateComponent {
  protected readonly auth = inject(AuthService);
  private readonly api = inject(ApiClientService);
  readonly paired = output<void>();
  readonly submitting = signal(false);
  readonly errorMessage = signal<string | null>(null);
  readonly modes = ['login', 'enroll', 'recover'] as const;
  readonly labels = { login: 'Sign in', enroll: 'Create owner account', recover: 'Recover account' };
  mode: 'login' | 'enroll' | 'recover' = 'login';
  password = '';
  code = '';
  remember = false;

  async ngOnInit(): Promise<void> {
    if (!this.auth.isCanonicalOrigin()) return;
    const binding = localStorage.getItem('studio.csrf');
    if (!binding) return;
    this.submitting.set(true);
    try {
      await this.api.request('/api/v1/account/devices', { headers: { 'X-Studio-CSRF': binding } });
      this.auth.activate(binding);
      this.paired.emit();
    } catch {
      this.errorMessage.set('Session unavailable. Sign in again.');
    } finally {
      this.submitting.set(false);
    }
  }

  async submit(): Promise<void> {
    if (this.submitting()) return;
    this.submitting.set(true);
    this.errorMessage.set(null);
    try {
      const body = { password: this.password, remember: this.remember,
        ...(this.mode === 'login' ? {} : { code: this.code.trim() }) };
      this.password = this.code = '';
      const result = await this.api.request<{csrf: string}>('/api/v1/account/' + this.mode, { method: 'POST', body });
      this.auth.activate(result.csrf);
      this.paired.emit();
    } catch (err) {
      this.errorMessage.set(err instanceof ApiError ? err.message : 'Unable to sign in.');
    } finally {
      this.submitting.set(false);
    }
  }
}
