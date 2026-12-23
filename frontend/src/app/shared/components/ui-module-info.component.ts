import { ChangeDetectionStrategy, Component, ViewEncapsulation, input, signal } from '@angular/core';
import { IconName, UiIconComponent } from './ui-icon.component';

@Component({
  selector: 'ai-module-info',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="ai-module-info" [attr.aria-label]="title()">
      <div class="ai-module-info__head">
        <div class="ai-module-info__main">
          <div class="ai-icon-well ai-icon-well--sm" aria-hidden="true">
            <ai-icon [name]="icon()" />
          </div>
          <div class="ai-module-info__text">
            <h3 class="ai-module-info__title">{{ title() }}</h3>
            @if (description()) {
              <p class="ai-module-info__desc">{{ description() }}</p>
            }
          </div>
        </div>
        @if (bullets().length > 0) {
          <button
            type="button"
            class="ai-btn ai-btn--sm ai-module-info__toggle"
            [attr.aria-expanded]="expanded()"
            (click)="expanded.set(!expanded())"
          >
            <span>{{ expanded() ? 'Hide guide' : toggleLabel() }}</span>
            <span class="ai-module-info__chevron" [class.is-open]="expanded()">
              <ai-icon name="chevron-down" />
            </span>
          </button>
        }
      </div>
      @if (expanded() && bullets().length > 0) {
        <ul class="ai-module-info__list">
          @for (item of bullets(); track item) {
            <li>{{ item }}</li>
          }
        </ul>
      }
    </section>
  `,
})
export class UiModuleInfoComponent {
  readonly icon = input<IconName>('info');
  readonly title = input.required<string>();
  readonly description = input<string>('');
  readonly bullets = input<string[]>([]);
  readonly toggleLabel = input<string>('Guide');
  protected readonly expanded = signal(false);
}
