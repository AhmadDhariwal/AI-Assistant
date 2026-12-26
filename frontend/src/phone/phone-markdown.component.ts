import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';
import { parseMarkdown } from './safe-text';

@Component({
  selector: 'ph-markdown',
  standalone: true,
  imports: [NgTemplateOutlet],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ph-md">
      @for (block of blocks(); track $index) {
        @switch (block.kind) {
          @case ('heading') {
            <p class="ph-md__h" [class.ph-md__h--lg]="block.level <= 2">
              <ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: block.inlines }" />
            </p>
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
            <blockquote class="ph-md__quote">
              @for (line of block.lines; track $index; let first = $first) {
                @if (!first) { <br /> }
                <ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: line }" />
              }
            </blockquote>
          }
          @case ('list') {
            @if (block.ordered) {
              <ol class="ph-md__list">
                @for (item of block.items; track $index) {
                  <li><ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: item }" /></li>
                }
              </ol>
            } @else {
              <ul class="ph-md__list">
                @for (item of block.items; track $index) {
                  <li><ng-container *ngTemplateOutlet="inlineTpl; context: { $implicit: item }" /></li>
                }
              </ul>
            }
          }
          @case ('code') {
            <pre class="ai-code-box ph-md__pre"><code>{{ block.content }}</code></pre>
          }
        }
      }
    </div>
    <ng-template #inlineTpl let-nodes>
      @for (node of nodes; track $index) {
        @switch (node.kind) {
          @case ('text') { {{ node.value }} }
          @case ('code') { <code class="ph-md__code">{{ node.value }}</code> }
          @case ('bold') { <strong>{{ node.value }}</strong> }
          @case ('italic') { <em>{{ node.value }}</em> }
          @case ('link') {
            <a class="ph-md__link" [href]="node.href" target="_blank" rel="noopener noreferrer">{{ node.label }}</a>
          }
        }
      }
    </ng-template>
  `,
})
export class PhoneMarkdownComponent {
  readonly text = input.required<string>();
  protected readonly blocks = computed(() => parseMarkdown(this.text()));
}
