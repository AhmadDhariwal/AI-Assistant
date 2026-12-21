import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { UI_DIALOG_DATA, UiDialogRef } from '../services/ui-dialog.service';
import { UiIconComponent } from './ui-icon.component';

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
  template: `
    <section class="ai-dialog" role="dialog" aria-modal="true" aria-labelledby="ai-new-chat-title">
      <header class="ai-dialog__header">
        <h2 id="ai-new-chat-title" class="ai-dialog__title">
          <ai-icon name="plus" />
          {{ data?.heading || 'New Conversation' }}
        </h2>
        <button type="button" class="ai-btn ai-btn--ghost ai-btn--icon" aria-label="Close dialog" (click)="dialogRef.close()">
          <ai-icon name="x" />
        </button>
      </header>
      <form class="ai-dialog__body" (ngSubmit)="submit()">
        <div class="ai-field">
          <label class="ai-label" for="ai-new-chat-name">
            {{ data?.requireNonEmpty ? 'Conversation name' : 'Conversation name (optional)' }}
          </label>
          <input
            id="ai-new-chat-name"
            name="title"
            class="ai-input"
            type="text"
            maxlength="120"
            placeholder="e.g. PEP 695 syntax notes"
            [ngModel]="title()"
            (ngModelChange)="title.set($event)"
          />
          <span class="ai-hint">
            {{ data?.requireNonEmpty ? 'Enter a concise title (1–120 characters).' : 'Leave blank to create an untitled conversation.' }}
          </span>
        </div>
        <footer class="ai-dialog__footer">
          <button type="button" class="ai-btn" (click)="dialogRef.close()">Cancel</button>
          <button
            type="submit"
            class="ai-btn ai-btn--primary"
            [disabled]="data?.requireNonEmpty && !title().trim()"
          >
            {{ data?.confirmLabel || 'Create' }}
          </button>
        </footer>
      </form>
    </section>
  `,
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
