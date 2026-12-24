import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, inject, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiClientService } from '../../core/api/api-client.service';
import { ApiError } from '../../core/api/api.models';
import { AuthService } from '../../core/auth/auth.service';
import { UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';

@Component({
  selector: 'ai-pairing-gate',
  standalone: true,
  imports: [FormsModule, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './pairing-gate.component.html',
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
