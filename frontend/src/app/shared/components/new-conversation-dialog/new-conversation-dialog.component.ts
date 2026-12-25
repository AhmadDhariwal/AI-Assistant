import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { UI_DIALOG_DATA, UiDialogRef } from '../../services/ui-dialog.service';
import { UiIconComponent } from '../ui-icon/ui-icon.component';

export interface ConversationDialogData {
  heading?: string;
  initialTitle?: string;
  confirmLabel?: string;
  requireNonEmpty?: boolean;
}

@Component({
  selector: 'ai-new-conversation-dialog',
  standalone: true,
  imports: [FormsModule, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './new-conversation-dialog.component.html',
})
export class NewConversationDialogComponent {
  protected readonly dialogRef = inject<UiDialogRef<string>>(UiDialogRef);
  protected readonly data = inject<ConversationDialogData | null>(UI_DIALOG_DATA, { optional: true });
  protected readonly title = signal(this.data?.initialTitle ?? '');

  protected submit(): void {
    const trimmed = this.title().trim();
    if (this.data?.requireNonEmpty && !trimmed) return;
    this.dialogRef.close(trimmed);
  }
}
