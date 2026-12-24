import { ChangeDetectionStrategy, Component, ViewEncapsulation, input, signal } from '@angular/core';
import { IconName, UiIconComponent } from '../ui-icon/ui-icon.component';

@Component({
  selector: 'ai-module-info',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ui-module-info.component.html',
})
export class UiModuleInfoComponent {
  readonly icon = input<IconName>('info');
  readonly title = input.required<string>();
  readonly description = input<string>('');
  readonly bullets = input<string[]>([]);
  readonly toggleLabel = input<string>('Guide');
  protected readonly expanded = signal(false);
}
