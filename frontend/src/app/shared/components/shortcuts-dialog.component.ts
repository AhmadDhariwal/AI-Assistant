import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject } from '@angular/core';
import { UiDialogRef } from '../services/ui-dialog.service';
import { UiIconComponent } from './ui-icon.component';

@Component({
  selector: 'ai-shortcuts-dialog',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="ai-dialog" role="dialog" aria-modal="true" aria-labelledby="ai-shortcuts-title">
      <header class="ai-dialog__header">
        <h2 id="ai-shortcuts-title" class="ai-dialog__title">
          <ai-icon name="keyboard" />
          Keyboard Shortcuts
        </h2>
        <button type="button" class="ai-btn ai-btn--ghost ai-btn--icon" aria-label="Close shortcuts" (click)="dialogRef.close()">
          <ai-icon name="x" />
        </button>
      </header>
      <div class="ai-dialog__body">
        <div class="ai-table-wrap">
          <table class="ai-table">
            <thead>
              <tr><th>Shortcut</th><th>Action</th></tr>
            </thead>
            <tbody>
              <tr><td class="ai-mono">Ctrl / Cmd + K</td><td>Focus conversation search</td></tr>
              <tr><td class="ai-mono">Ctrl / Cmd + B</td><td>Toggle left navigation sidebar</td></tr>
              <tr><td class="ai-mono">Ctrl / Cmd + .</td><td>Toggle contextual right panel</td></tr>
              <tr><td class="ai-mono">Ctrl / Cmd + Shift + N</td><td>Create new conversation</td></tr>
              <tr><td class="ai-mono">Shift + ?</td><td>Open this shortcuts dialog</td></tr>
              <tr><td class="ai-mono">Enter / Shift+Enter</td><td>Send message / insert newline</td></tr>
              <tr><td class="ai-mono">Escape</td><td>Close drawer or dialog</td></tr>
            </tbody>
          </table>
        </div>
      </div>
      <footer class="ai-dialog__footer">
        <button type="button" class="ai-btn ai-btn--primary" (click)="dialogRef.close()">Done</button>
      </footer>
    </section>
  `,
})
export class ShortcutsDialogComponent {
  protected readonly dialogRef = inject<UiDialogRef<void>>(UiDialogRef);
}
