import { A11yModule } from '@angular/cdk/a11y';
import { DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { UiIconComponent } from './ui-icon.component';

@Component({
  selector: 'ai-new-conversation-dialog',
  standalone: true,
  imports: [A11yModule, FormsModule, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="ai-dialog" role="dialog" aria-modal="true" aria-labelledby="ai-new-chat-title">
      <header class="ai-dialog__header">
        <h2 id="ai-new-chat-title" class="ai-dialog__title">
          <ai-icon name="plus" />
          New Conversation
        </h2>
        <button type="button" class="ai-btn ai-btn--ghost ai-btn--icon" aria-label="Close dialog" (click)="dialogRef.close()">
          <ai-icon name="x" />
        </button>
      </header>
      <form class="ai-dialog__body" (ngSubmit)="submit()">
        <div class="ai-field">
          <label class="ai-label" for="ai-new-chat-name">Conversation name (optional)</label>
          <input
            id="ai-new-chat-name"
            name="title"
            class="ai-input"
            type="text"
            maxlength="200"
            placeholder="e.g. PEP 695 syntax notes"
            [ngModel]="title()"
            (ngModelChange)="title.set($event)"
            cdkFocusInitial
          />
          <span class="ai-hint">Leave blank to create an untitled conversation.</span>
        </div>
        <footer class="ai-dialog__footer">
          <button type="button" class="ai-btn" (click)="dialogRef.close()">Cancel</button>
          <button type="submit" class="ai-btn ai-btn--primary">Create</button>
        </footer>
      </form>
    </section>
  `,
})
export class NewConversationDialogComponent {
  protected readonly dialogRef = inject<DialogRef<string>>(DialogRef);
  protected readonly title = signal('');

  protected submit(): void {
    this.dialogRef.close(this.title().trim());
  }
}
