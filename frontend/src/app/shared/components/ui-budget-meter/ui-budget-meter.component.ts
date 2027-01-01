import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';
import { formatMicroUsd } from '../../../core/utils/format.util';

@Component({
  selector: 'ai-budget-meter',
  standalone: true,
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ui-budget-meter.component.html',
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
