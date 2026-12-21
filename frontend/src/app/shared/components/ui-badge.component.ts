import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';

export type BadgeVariant =
  | 'neutral'
  | 'local'
  | 'cloud'
  | 'offline'
  | 'simulated'
  | 'blocked'
  | 'unavailable'
  | 'success'
  | 'warning'
  | 'danger'
  | 'info';

@Component({
  selector: 'ai-badge',
  standalone: true,
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span [class]="classes()">
      <ng-content />
    </span>
  `,
})
export class UiBadgeComponent {
  readonly variant = input<BadgeVariant>('neutral');
  protected readonly classes = computed(() => `ai-badge ai-badge--${this.variant()}`);
}
