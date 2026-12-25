import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

export type IconName =
  | 'chat'
  | 'search'
  | 'tasks'
  | 'code'
  | 'shield'
  | 'folder'
  | 'settings'
  | 'plus'
  | 'menu'
  | 'sidebar'
  | 'panel-right'
  | 'stop'
  | 'reset'
  | 'send'
  | 'copy'
  | 'trash'
  | 'check'
  | 'x'
  | 'alert'
  | 'lock'
  | 'mic'
  | 'logout'
  | 'sun'
  | 'moon'
  | 'monitor'
  | 'refresh'
  | 'external'
  | 'chevron-down'
  | 'chevron-up'
  | 'chevron-right'
  | 'keyboard'
  | 'sparkles'
  | 'file'
  | 'eye'
  | 'eye-off'
  | 'info'
  | 'activity'
  | 'cpu'
  | 'bot';

@Component({
  selector: 'ai-icon',
  standalone: true,
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ui-icon.component.html',
})
export class UiIconComponent {
  readonly name = input.required<IconName>();
  readonly ariaLabel = input<string>('');
  protected ariaHidden(): string | null {
    return this.ariaLabel() ? null : 'true';
  }
}
