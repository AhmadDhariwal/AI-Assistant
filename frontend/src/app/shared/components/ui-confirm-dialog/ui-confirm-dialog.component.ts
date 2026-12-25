import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { UI_DIALOG_DATA, UiDialogRef } from '../../services/ui-dialog.service';
import { UiIconComponent } from '../ui-icon/ui-icon.component';

export interface ConfirmDialogData {
  title: string;
  context?: { role: string; text: string }[];
  message: string;
  /** Short list shown under the message, such as affected files. */
  items?: string[];
  note?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  /** Start on Cancel, so Enter cannot confirm by accident. */
  focusCancel?: boolean;
  requireReason?: boolean;
  reasonLabel?: string;
}

@Component({
  selector: 'ai-confirm-dialog',
  standalone: true,
  imports: [FormsModule, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ui-confirm-dialog.component.html',
})
export class UiConfirmDialogComponent {
  protected readonly dialogRef = inject<UiDialogRef<boolean>>(UiDialogRef);
  protected readonly data = inject<ConfirmDialogData>(UI_DIALOG_DATA);
  protected readonly reason = signal('');
  protected readonly canConfirm = computed(
    () => !this.data.requireReason || this.reason().trim().length > 0,
  );
}
