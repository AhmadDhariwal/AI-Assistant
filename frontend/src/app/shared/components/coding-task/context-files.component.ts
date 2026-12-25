import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { CodingContextFileView } from '../../../core/api/api.models';
import { formatBytes } from '../../../core/utils/format.util';

/** Exactly which file contents the coding agent receives, and which it does not. */
@Component({
  selector: 'ai-context-files',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (files().length) {
      <div class="ai-field" id="ai-context-files">
        <span class="ai-label">
          File contents sent with the goal · {{ sent().length }} of {{ files().length }} ·
          about {{ tokens() }} tokens in each request
        </span>
        <ul class="ai-text-xs">
          @for (file of files(); track file.path) {
            <li>
              <span class="ai-mono">{{ file.path }}</span> ·
              {{ file.role === 'editable' ? 'may be changed' : 'test, read only' }} ·
              {{ size(file.size_bytes) }} ·
              <strong>{{ file.included ? 'sent in full' : 'not sent: ' + file.reason }}</strong>
            </li>
          }
        </ul>
      </div>
    }
  `,
})
export class ContextFilesComponent {
  readonly files = input.required<CodingContextFileView[]>();
  readonly tokens = input(0);
  protected readonly sent = computed(() => this.files().filter((file) => file.included));
  protected readonly size = formatBytes;
}
