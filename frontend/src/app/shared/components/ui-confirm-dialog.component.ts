import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject } from '@angular/core';
import { UI_DIALOG_DATA, UiDialogRef } from '../services/ui-dialog.service';
import { UiIconComponent } from './ui-icon.component';

export interface ConfirmDialogData {
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
}

@Component({
  selector: 'ai-confirm-dialog',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="ai-dialog" role="alertdialog" aria-modal="true" aria-labelledby="ai-confirm-title">
      <header class="ai-dialog__header">
        <h2 id="ai-confirm-title" class="ai-dialog__title">
          <ai-icon [name]="data.danger ? 'alert' : 'shield'" />
          {{ data.title }}
        </h2>
        <button type="button" class="ai-btn ai-btn--ghost ai-btn--icon" aria-label="Close dialog" (click)="dialogRef.close(false)">
          <ai-icon name="x" />
        </button>
      </header>
      <div class="ai-dialog__body">
        <p>{{ data.message }}</p>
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
}
