import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { UI_DIALOG_DATA, UiDialogRef } from '../services/ui-dialog.service';
import { UiIconComponent } from './ui-icon.component';

export interface ConfirmDialogData {
  title: string;
  context?: { role: string; text: string }[];
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  requireReason?: boolean;
  reasonLabel?: string;
}

@Component({
  selector: 'ai-confirm-dialog',
  standalone: true,
  imports: [FormsModule, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="ai-dialog ai-dialog--confirm" role="alertdialog" aria-modal="true" aria-labelledby="ai-confirm-title">
      <header class="ai-dialog__header">
        <h2 id="ai-confirm-title" class="ai-dialog__title">
          <span class="ai-icon-well ai-icon-well--sm" [class.ai-icon-well--danger]="data.danger" aria-hidden="true">
            <ai-icon [name]="data.danger ? 'alert' : 'shield'" />
          </span>
          {{ data.title }}
        </h2>
        <button type="button" class="ai-btn ai-btn--ghost ai-btn--icon" aria-label="Close dialog" (click)="dialogRef.close(false)">
          <ai-icon name="x" />
        </button>
      </header>
      <div class="ai-dialog__body">
        <p>{{ data.message }}</p>
        @if (data.context) {
          <details class="ai-dialog__context" open>
            <summary class="ai-dialog__context-summary">Exact message context</summary>
            <div class="ai-dialog__context-list">
              @for (entry of data.context; track $index) {
                <div class="ai-dialog__context-item">
                  <strong class="ai-dialog__context-role">{{ entry.role }}</strong>
                  <p class="ai-plan-text">{{ entry.text }}</p>
                </div>
              }
            </div>
          </details>
        }
        @if (data.requireReason) {
          <div class="ai-field">
            <label class="ai-label" for="ai-confirm-reason">{{ data.reasonLabel ?? 'Reason (required for audit log)' }}</label>
            <input
              id="ai-confirm-reason"
              class="ai-input"
              type="text"
              maxlength="512"
              placeholder="Enter concise reason…"
              [ngModel]="reason()"
              (ngModelChange)="reason.set($event)"
            />
          </div>
        }
      </div>
      <footer class="ai-dialog__footer">
        <button type="button" class="ai-btn" (click)="dialogRef.close(false)">
          {{ data.cancelLabel ?? 'Cancel' }}
        </button>
        <button
          type="button"
          class="ai-btn"
          [class.ai-btn--danger]="data.danger"
          [class.ai-btn--primary]="!data.danger"
          [disabled]="!canConfirm()"
          (click)="dialogRef.close(true)"
        >
          {{ data.confirmLabel ?? 'Confirm' }}
        </button>
      </footer>
    </section>
  `,
})
export class UiConfirmDialogComponent {
  protected readonly dialogRef = inject<UiDialogRef<boolean>>(UiDialogRef);
  protected readonly data = inject<ConfirmDialogData>(UI_DIALOG_DATA);
  protected readonly reason = signal('');
  protected readonly canConfirm = computed(
    () => !this.data.requireReason || this.reason().trim().length > 0,
  );
}
