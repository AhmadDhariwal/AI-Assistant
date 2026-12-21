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

          <form class="ai-field ai-gap-md" (ngSubmit)="submit()">
            <p class="ai-hint">
              Enter the single-use pairing code shown in your local launcher terminal.
              The session bearer token is kept strictly in memory and never saved to browser storage.
            </p>
            <div class="ai-field">
              <label class="ai-label" for="ai-pairing-code">Pairing code</label>
              <input
                id="ai-pairing-code"
                name="code"
                class="ai-input ai-mono"
                type="password"
                maxlength="128"
                autocomplete="off"
                required
                [disabled]="submitting()"
                [ngModel]="code()"
                (ngModelChange)="code.set($event)"
              />
            </div>
            <button
              id="ai-pair-submit"
              type="submit"
              class="ai-btn ai-btn--primary ai-btn--full"
              [disabled]="submitting() || !code().trim()"
            >
              <ai-icon name="lock" />
              {{ submitting() ? 'Pairing…' : 'Pair browser' }}
            </button>
          </form>
        }

        <div class="ai-pair-card__trust">
          <ai-icon name="shield" />
          <span>Authenticated loopback only · Strict CSP · Default deny</span>
        </div>
      </section>
    </main>
  `,
})
export class PairingGateComponent {
  protected readonly auth = inject(AuthService);
  private readonly api = inject(ApiClientService);

  readonly paired = output<void>();

  protected readonly code = signal('');
  protected readonly submitting = signal(false);
  protected readonly errorMessage = signal<string | null>(null);

  protected async submit(): Promise<void> {
    const trimmed = this.code().trim();
    if (!trimmed || this.submitting()) return;
    this.code.set('');
    this.errorMessage.set(null);
    this.submitting.set(true);
    try {
      const session = await this.api.exchangePairing(trimmed);
      this.auth.setSession(session.token, session.expires_at);
      this.paired.emit();
    } catch (err) {
      this.errorMessage.set(
        err instanceof ApiError ? err.message : 'Unable to pair browser with local runtime.',
      );
    } finally {
      this.submitting.set(false);
    }
  }
}
