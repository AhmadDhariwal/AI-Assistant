import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, inject, output, signal } from '@angular/core';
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
          <div class="ai-pair-card__logo" aria-hidden="true">
            <ai-icon name="bot" />
          </div>
          <div>
            <h1 id="ai-pair-heading" class="ai-pair-card__title">AI Assistant</h1>
            <p class="ai-hint">Local-first permission-controlled workstation</p>
          </div>
        </div>

        <div class="ai-pair-card__divider" aria-hidden="true"></div>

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
            <a class="ai-btn ai-btn--primary ai-btn--tall ai-btn--full ai-no-underline" href="http://127.0.0.1:8000/">
              Open the local owner sign-in
            </a>
          } @else {
            <form class="ai-field ai-gap-md" (ngSubmit)="submit()">
              <div class="ai-field">
                <h2 class="ai-pair-card__mode-title">{{ labels[mode] }}</h2>
                @if (mode === 'login') {
                  <p class="ai-hint">Use your owner password to unlock this local workstation session.</p>
                } @else {
                  <p class="ai-hint">
                    Type <strong>pair</strong> in the launcher. Use its one-time code and choose a password of 15–256 characters. Recovery signs out every device.
                  </p>
                }
              </div>

              @if (mode !== 'login') {
                <div class="ai-field">
                  <label class="ai-label" for="ai-pairing-code">Pairing code</label>
                  <div class="ai-control-wrap">
                    <input
                      id="ai-pairing-code"
                      class="ai-input ai-input--lg ai-mono"
                      name="code"
                      [type]="showCode() ? 'text' : 'password'"
                      autocomplete="off"
                      [(ngModel)]="code"
                      required
                      maxlength="22"
                    />
                    <button
                      type="button"
                      class="ai-control-action"
                      [attr.aria-label]="showCode() ? 'Hide pairing code' : 'Show pairing code'"
                      (click)="showCode.set(!showCode())"
                    >
                      <ai-icon [name]="showCode() ? 'eye-off' : 'eye'" />
                      <span>{{ showCode() ? 'Hide' : 'Show' }}</span>
                    </button>
                  </div>
                </div>
              }

              <div class="ai-field">
                <label class="ai-label" for="owner-password">{{ mode === 'login' ? 'Password' : 'New password' }}</label>
                <div class="ai-control-wrap">
                  <input
                    class="ai-input ai-input--lg"
                    id="owner-password"
                    name="password"
                    [type]="showPassword() ? 'text' : 'password'"
                    [autocomplete]="mode === 'login' ? 'current-password' : 'new-password'"
                    [(ngModel)]="password"
                    required
                    minlength="15"
                    maxlength="256"
                  />
                  <button
                    type="button"
                    class="ai-control-action"
                    [attr.aria-label]="showPassword() ? 'Hide password' : 'Show password'"
                    (click)="showPassword.set(!showPassword())"
                  >
                    <ai-icon [name]="showPassword() ? 'eye-off' : 'eye'" />
                    <span>{{ showPassword() ? 'Hide' : 'Show' }}</span>
                  </button>
                </div>
              </div>

              <label class="ai-checkbox-row">
                <input type="checkbox" name="remember" [(ngModel)]="remember" />
                <span>Remember this device for 7 days</span>
              </label>

              <button
                class="ai-btn ai-btn--primary ai-btn--tall ai-btn--full"
                id="ai-pair-submit"
                type="submit"
                [disabled]="submitting() || password.length < 15 || (mode !== 'login' && code.trim().length !== 22)"
              >
                {{ submitting() ? 'Checking…' : labels[mode] }}
              </button>

              <div class="ai-pair-card__modes">
                @for (option of modes; track option) {
                  @if (option !== mode) {
                    <button
                      class="ai-btn ai-btn--secondary ai-btn--tall ai-btn--full"
                      type="button"
                      [disabled]="submitting()"
                      (click)="switchMode(option)"
                    >{{ labels[option] }}</button>
                  }
                }
              </div>
            </form>
          }
        }

        <div class="ai-pair-card__trust">
          <ai-icon name="shield" />
          <span>Local access only · Strict CSP · Default deny</span>
        </div>
      </section>
    </main>
  `,
})
export class PairingGateComponent implements OnInit {
  protected readonly auth = inject(AuthService);
  private readonly api = inject(ApiClientService);
  readonly paired = output<void>();
  readonly submitting = signal(false);
  readonly errorMessage = signal<string | null>(null);
  readonly showPassword = signal(false);
  readonly showCode = signal(false);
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

  protected switchMode(option: 'login' | 'enroll' | 'recover'): void {
    this.mode = option;
    this.password = '';
    this.code = '';
    this.showPassword.set(false);
    this.showCode.set(false);
    this.errorMessage.set(null);
  }

  async submit(): Promise<void> {
    if (this.submitting()) return;
    this.submitting.set(true);
    this.errorMessage.set(null);
    try {
      const body = {
        password: this.password,
        remember: this.remember,
        ...(this.mode === 'login' ? {} : { code: this.code.trim() }),
      };
      this.password = '';
      this.code = '';
      this.showPassword.set(false);
      this.showCode.set(false);
      const result = await this.api.request<{ csrf: string }>('/api/v1/account/' + this.mode, {
        method: 'POST',
        body,
      });
      this.auth.activate(result.csrf);
      this.paired.emit();
    } catch (err) {
      this.errorMessage.set(err instanceof ApiError ? err.message : 'Unable to sign in.');
    } finally {
      this.submitting.set(false);
    }
  }
}
