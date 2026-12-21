import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';
import { formatMicroUsd } from '../../core/utils/format.util';

@Component({
  selector: 'ai-budget-meter',
  standalone: true,
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-budget" [attr.aria-label]="ariaSummary()">
      <div class="ai-budget__header">
        <strong>{{ label() }}</strong>
        <span class="ai-mono">{{ remainingText() }} / {{ ceilingText() }}</span>
      </div>
      <div class="ai-budget__bar" role="img" [attr.aria-label]="ariaSummary()">
        <div class="ai-budget__ceiling" title="Operational ceiling ($27.00)">
          <progress
            class="ai-budget__progress ai-budget__progress--held"
            [value]="heldTotalValue()"
            [max]="ceilingMax()"
            aria-label="Settled plus active holds"
          ></progress>
          <progress
            class="ai-budget__progress ai-budget__progress--settled"
            [value]="settledValue()"
            [max]="ceilingMax()"
            aria-label="Settled spend"
          ></progress>
        </div>
        <div class="ai-budget__reserve" title="Protected safety reserve ($3.00)"></div>
      </div>
      <div class="ai-budget__legend">
        <span><i class="ai-budget__dot ai-budget__dot--settled"></i>Settled <span class="ai-mono">{{ settledText() }}</span></span>
        <span><i class="ai-budget__dot ai-budget__dot--held"></i>Held <span class="ai-mono">{{ heldText() }}</span></span>
        <span><i class="ai-budget__dot ai-budget__dot--remaining"></i>Ceiling <span class="ai-mono">{{ ceilingText() }}</span></span>
        <span><i class="ai-budget__dot ai-budget__dot--reserve"></i>Reserve <span class="ai-mono">{{ reserveText() }}</span></span>
      </div>
    </div>
  `,
})
export class UiBudgetMeterComponent {
  readonly label = input('Monthly Budget');
  readonly settledMicroUsd = input(0);
  readonly heldMicroUsd = input(0);
  readonly availableMicroUsd = input(27_000_000);
  readonly ceilingMicroUsd = input(27_000_000);
  readonly reserveMicroUsd = input(3_000_000);

  protected readonly settledText = computed(() => formatMicroUsd(this.settledMicroUsd(), 6));
  protected readonly heldText = computed(() => formatMicroUsd(this.heldMicroUsd(), 6));
  protected readonly remainingText = computed(() => formatMicroUsd(this.availableMicroUsd(), 6));
  protected readonly ceilingText = computed(() => formatMicroUsd(this.ceilingMicroUsd(), 2));
  protected readonly reserveText = computed(() => formatMicroUsd(this.reserveMicroUsd(), 2));

  protected readonly ceilingMax = computed(() => Math.max(1, this.ceilingMicroUsd()));
  protected readonly settledValue = computed(() =>
    Math.min(this.ceilingMax(), Math.max(0, this.settledMicroUsd())),
  );
  protected readonly heldTotalValue = computed(() =>
    Math.min(this.ceilingMax(), Math.max(0, this.settledMicroUsd() + this.heldMicroUsd())),
  );

  protected readonly ariaSummary = computed(
    () =>
      `Settled ${this.settledText()}, held ${this.heldText()}, remaining ${this.remainingText()} of ${this.ceilingText()} operational ceiling, ${this.reserveText()} protected reserve`,
  );
}
