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
import { ToastStore } from '../../core/state/toast.store';
import { InlineNode, parseMarkdown } from '../../core/utils/markdown.util';
import { UiIconComponent } from './ui-icon.component';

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
  template: `
    <div class="ai-md">
      @for (block of blocks(); track $index) {
        @switch (block.kind) {
          @case ('heading') {
            @if (block.level === 1) {
              <h1><ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: block.inlines }" /></h1>
            } @else if (block.level === 2) {
              <h2><ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: block.inlines }" /></h2>
            } @else if (block.level === 3) {
              <h3><ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: block.inlines }" /></h3>
            } @else {
              <h4><ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: block.inlines }" /></h4>
            }
          }
          @case ('paragraph') {
            <p>
              @for (line of block.lines; track $index; let first = $first) {
                @if (!first) { <br /> }
                <ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: line }" />
              }
            </p>
          }
          @case ('blockquote') {
            <blockquote>
              @for (line of block.lines; track $index; let first = $first) {
                @if (!first) { <br /> }
                <ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: line }" />
              }
            </blockquote>
          }
          @case ('list') {
            @if (block.ordered) {
              <ol>
                @for (item of block.items; track $index) {
                  <li><ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: item }" /></li>
                }
              </ol>
            } @else {
              <ul>
                @for (item of block.items; track $index) {
                  <li><ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: item }" /></li>
                }
              </ul>
            }
          }
          @case ('code') {
            <div class="ai-md__code-block">
              <div class="ai-md__code-head">
                <span>{{ block.language }}</span>
                <button
                  type="button"
                  class="ai-btn ai-btn--ghost ai-btn--sm"
                  (click)="copyCode(block.content, $index)"
                >
                  <ai-icon [name]="copiedIndex() === $index ? 'check' : 'copy'" />
                  {{ copiedIndex() === $index ? 'Copied' : 'Copy' }}
                </button>
              </div>
              <pre class="ai-md__pre"><code>{{ block.content }}</code></pre>
            </div>
          }
        }
      }
    </div>

    <ng-template #inlineTpl let-nodes>
      @for (node of nodes; track $index) {
        @switch (node.kind) {
          @case ('text') { {{ node.value }} }
          @case ('code') { <code class="ai-md__inline-code">{{ node.value }}</code> }
          @case ('bold') { <strong>{{ node.value }}</strong> }
          @case ('italic') { <em>{{ node.value }}</em> }
          @case ('link') {
            <a [href]="node.href" target="_blank" rel="noopener noreferrer">{{ node.label }}</a>
          }
          @case ('citation') {
            <button
              type="button"
              class="ai-md__cite"
              [attr.aria-label]="'Open citation ' + node.id"
              (click)="citationClick.emit(node.id)"
            >[{{ node.id }}]</button>
          }
        }
      }
    </ng-template>
  `,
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
