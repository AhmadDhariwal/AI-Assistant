import {
  ChangeDetectionStrategy,
  Component,
  ViewEncapsulation,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { ToastStore } from '../../../core/state/toast.store';
import { InlineNode, parseMarkdown } from '../../../core/utils/markdown.util';
import { UiIconComponent } from '../ui-icon/ui-icon.component';

/**
 * Safe AST-based Markdown renderer using pure Angular templates.
 * ZERO innerHTML, ZERO bypassSecurityTrustHtml, strict https:// links only.
 */
@Component({
  selector: 'ai-markdown',
  standalone: true,
  imports: [NgTemplateOutlet, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ui-markdown.component.html',
})
export class UiMarkdownComponent {
  private readonly toasts = inject(ToastStore);

  readonly content = input.required<string>();
  readonly citationClick = output<string>();

  protected readonly blocks = computed(() => parseMarkdown(this.content()));
  protected readonly copiedIndex = signal<number | null>(null);

  protected async copyCode(text: string, idx: number): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      this.copiedIndex.set(idx);
      setTimeout(() => {
        if (this.copiedIndex() === idx) this.copiedIndex.set(null);
      }, 1800);
    } catch {
      this.toasts.push('Clipboard unavailable. Select the code block to copy.', 'warning');
    }
  }

  protected trackInline(node: InlineNode): string {
    return node.kind;
  }
}
