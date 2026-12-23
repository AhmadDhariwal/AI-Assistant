import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

@Component({
  selector: 'ai-loading-state',
  standalone: true,
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-loading-state" role="status" aria-live="polite">
      <div class="ai-spinner" aria-hidden="true"></div>
      <span>{{ label() }}</span>
    </div>
  `,
})
export class UiLoadingStateComponent {
  readonly label = input('Loading…');
}
