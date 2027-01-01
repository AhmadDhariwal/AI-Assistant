import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';
import { IconName, UiIconComponent } from '../ui-icon/ui-icon.component';

@Component({
  selector: 'ai-empty-state',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ui-empty-state.component.html',
})
export class UiEmptyStateComponent {
  readonly icon = input<IconName>('sparkles');
  readonly title = input.required<string>();
  readonly description = input<string>('');
}
