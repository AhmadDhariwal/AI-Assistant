import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';
import { IconName, UiIconComponent } from './ui-icon.component';

@Component({
  selector: 'ai-empty-state',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-empty">
      <div class="ai-empty__icon">
        <ai-icon [name]="icon()" />
      </div>
      <h3 class="ai-empty__title">{{ title() }}</h3>
      @if (description()) {
        <p class="ai-empty__desc">{{ description() }}</p>
      }
      <ng-content />
    </div>
  `,
})
export class UiEmptyStateComponent {
  readonly icon = input<IconName>('sparkles');
  readonly title = input.required<string>();
  readonly description = input<string>('');
}
