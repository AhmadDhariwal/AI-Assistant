import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApprovalView } from '../../core/api/api.models';
import { formatTimestamp } from '../../core/utils/format.util';
import { UI_DIALOG_DATA, UiDialogRef } from '../services/ui-dialog.service';
import { UiBadgeComponent } from './ui-badge.component';
import { UiIconComponent } from './ui-icon.component';

export interface ApprovalDialogResult {
  decision: 'approve' | 'reject';
  reason: string;
}

@Component({
  selector: 'ai-approval-dialog',
  standalone: true,
  imports: [FormsModule, UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="ai-dialog ai-dialog--wide" role="dialog" aria-modal="true" aria-labelledby="ai-approval-title">
      <header class="ai-dialog__header">
        <h2 id="ai-approval-title" class="ai-dialog__title">
          <ai-icon name="shield" />
          Pending Approval Review
        </h2>
        <div class="ai-row">
          <ai-badge [variant]="approval.risk === 'R3' ? 'danger' : 'warning'">
            {{ approval.risk }} {{ approval.risk === 'R3' ? 'High Impact' : 'Approval' }}
          </ai-badge>
          <button type="button" class="ai-btn ai-btn--ghost ai-btn--icon" aria-label="Close dialog" (click)="dialogRef.close()">
            <ai-icon name="x" />
          </button>
        </div>
      </header>

      <div class="ai-dialog__body">
        <div class="ai-kv-grid">
          <div class="ai-kv">
            <span class="ai-kv__k">Tool</span>
            <span class="ai-kv__v ai-mono">{{ approval.tool_id }} v{{ approval.tool_version }}</span>
          </div>
          <div class="ai-kv">
            <span class="ai-kv__k">Expires</span>
            <span class="ai-kv__v ai-mono">{{ expiresText() }}</span>
          </div>
        </div>

        <div class="ai-field">
          <span class="ai-label">Reviewed Arguments (Untrusted Data Preview)</span>
          <pre class="ai-code-box">{{ formattedArgs() }}</pre>
        </div>

        <div class="ai-field">
          <span class="ai-label">SHA-256 Binding Fingerprint</span>
          <div class="ai-code-box">{{ approval.fingerprint }}</div>
        </div>

        <div class="ai-field">
          <label class="ai-label" for="ai-approval-reason">Audit Note / Reason (Optional)</label>
          <input
            id="ai-approval-reason"
            class="ai-input"
            type="text"
            maxlength="512"
            placeholder="Add an optional note for the audit log…"
            [ngModel]="reason()"
            (ngModelChange)="reason.set($event)"
          />
        </div>

        <div class="ai-alert ai-alert--warning">
          <ai-icon name="alert" />
          <span>Approvals are <strong>single-use</strong> and cryptographically bound to the exact fingerprint and version above.</span>
        </div>
      </div>

      <footer class="ai-dialog__footer">
        <button type="button" class="ai-btn" (click)="dialogRef.close()">Close</button>
        <button
          type="button"
          class="ai-btn ai-btn--danger-outline"
          (click)="dialogRef.close({ decision: 'reject', reason: reason() })"
        >
          Reject
        </button>
        <button
          type="button"
          class="ai-btn ai-btn--primary"
          (click)="dialogRef.close({ decision: 'approve', reason: reason() })"
        >
          Approve (Single-Use)
        </button>
      </footer>
    </section>
  `,
})
export class ApprovalDialogComponent {
  protected readonly dialogRef = inject<UiDialogRef<ApprovalDialogResult>>(UiDialogRef);
  protected readonly approval = inject<ApprovalView>(UI_DIALOG_DATA);
  protected readonly reason = signal('');

  protected readonly formattedArgs = computed(() =>
    JSON.stringify(this.approval.reviewed_args, null, 2),
  );
  protected readonly expiresText = computed(() => formatTimestamp(this.approval.expires_at));
}
