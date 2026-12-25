import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, inject } from '@angular/core';
import { CodingStore } from '../../../core/state/coding.store';
import { formatMicroUsd, formatShortSha, parseUnifiedDiff } from '../../../core/utils/format.util';
import { BadgeVariant, UiBadgeComponent } from '../ui-badge/ui-badge.component';
import { UiIconComponent } from '../ui-icon/ui-icon.component';
import { ContextFilesComponent } from './context-files.component';

export function taskBadgeVariant(status: string): BadgeVariant {
  if (status === 'applied' || status === 'ready_for_review') return 'success';
  if (status === 'running' || status === 'awaiting_execution_approval') return 'info';
  if (status === 'rolled_back' || status === 'rejected' || status === 'cancelled') return 'warning';
  return 'danger';
}

/** Execution approval, recorded progress, verification and patch decisions for the active task. */
@Component({
  selector: 'ai-coding-task',
  imports: [ContextFilesComponent, UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './coding-task.component.html',
})
export class CodingTaskComponent {
  protected readonly coding = inject(CodingStore);
  protected readonly taskBadgeVariant = taskBadgeVariant;
  protected readonly activeDiffLines = computed(() => {
    const ch = this.coding.selectedChange();
    return ch ? parseUnifiedDiff(ch.unified_diff) : [];
  });

  protected title(goal: string): string {
    return goal.split('\n', 1)[0];
  }

  protected shortSha(value: string, length: number): string {
    return formatShortSha(value, length);
  }

  protected fmtUsd(microUsd: number): string {
    return formatMicroUsd(microUsd, 4);
  }

  protected fmtCount(value: unknown): string {
    return typeof value === 'number' ? value.toLocaleString('en-US') : 'not stated';
  }
}
