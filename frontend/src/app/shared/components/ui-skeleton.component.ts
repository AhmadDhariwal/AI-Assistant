import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';

@Component({
  selector: 'ai-skeleton',
  standalone: true,
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-field" aria-hidden="true">
      @for (row of rowArray(); track row) {
        <span [class]="itemClass()"></span>
      }
    </div>
  `,
})
export class UiSkeletonComponent {
  readonly rows = input(3);
  readonly variant = input<'line' | 'lg' | 'card'>('line');

  protected readonly rowArray = computed(() =>
    Array.from({ length: Math.max(1, this.rows()) }, (_, idx) => idx),
  );

  protected readonly itemClass = computed(() => {
    const v = this.variant();
    if (v === 'card') return 'ai-skeleton ai-skeleton--card';
    if (v === 'lg') return 'ai-skeleton ai-skeleton--lg';
    return 'ai-skeleton';
  });
}

