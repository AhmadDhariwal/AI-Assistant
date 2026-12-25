import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { CodingStore } from '../../../core/state/coding.store';
import { ToastStore } from '../../../core/state/toast.store';
import { formatMicroUsd, formatShortSha, parseUnifiedDiff } from '../../../core/utils/format.util';
import { UiDialogService } from '../../services/ui-dialog.service';
import { BadgeVariant, UiBadgeComponent } from '../ui-badge/ui-badge.component';
import { ConfirmDialogData, UiConfirmDialogComponent } from '../ui-confirm-dialog/ui-confirm-dialog.component';
import { UiIconComponent } from '../ui-icon/ui-icon.component';
import { ContextFilesComponent } from './context-files.component';

export function taskBadgeVariant(status: string): BadgeVariant {
  if (status === 'applied' || status === 'ready_for_review') return 'success';
  if (status === 'running' || status === 'awaiting_execution_approval') return 'info';
  if (status === 'rolled_back' || status === 'rejected' || status === 'cancelled') return 'warning';
  return 'danger';
}

const STAGE_LABELS: Record<string, string> = {
  proposal_created: 'Proposal created',
  approval_consumed: 'Execution approved',
  disposable_copy_created: 'Private copy created',
  broker_started: 'Broker started',
  codex_started: 'Codex running',
  codex_exited: 'Codex finished',
  verifying_diff: 'Checking changes',
  running_tests: 'Tests running',
  ready_for_review: 'Ready for review',
  patch_applied: 'Patch applied',
  patch_rolled_back: 'Patch rolled back',
  patch_rejected: 'Patch rejected',
  apply_failed: 'Apply failed',
  timed_out: 'Timed out',
  cancel_requested: 'Cancel requested',
  emergency_stop: 'Emergency Stop',
};
const FAILED_STAGES = new Set(['failed', 'timed_out', 'cancelled', 'apply_failed', 'emergency_stop', 'expired', 'interrupted']);
const GOAL_TITLE_LENGTH = 120;

export function stageLabel(stage: string): string {
  const words = stage.replaceAll('_', ' ');
  return STAGE_LABELS[stage] ?? words.charAt(0).toUpperCase() + words.slice(1);
}

/** First line of a goal, shortened. The full goal is shown when the task is open. */
export function goalTitle(goal: string): string {
  const line = goal.split('\n', 1)[0].trim();
  return line.length > GOAL_TITLE_LENGTH ? line.slice(0, GOAL_TITLE_LENGTH - 1).trimEnd() + '…' : line;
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
  private readonly dialogs = inject(UiDialogService);
  private readonly toasts = inject(ToastStore);
  protected readonly taskBadgeVariant = taskBadgeVariant;
  protected readonly activeDiffLines = computed(() => {
    const ch = this.coding.selectedChange();
    return ch ? parseUnifiedDiff(ch.unified_diff) : [];
  });

  /** Saved history keeps line counts and hashes, not the diff text. */
  protected readonly diffNotKept = computed(() => {
    const ch = this.coding.selectedChange();
    return Boolean(ch && !ch.unified_diff && ch.added_lines + ch.removed_lines > 0);
  });

  /** Failed checks first. The order inside each group stays as recorded. */
  protected readonly checks = computed(() => {
    const all = this.coding.activeTask()?.verification?.checks ?? [];
    return [...all.filter((c) => !c.passed), ...all.filter((c) => c.passed)];
  });

  protected readonly steps = computed(() => {
    const task = this.coding.activeTask();
    if (!task) return [];
    const running = task.status === 'running';
    const shown = new Set(task.error_message ? [task.error_message] : []);
    return task.events.map((event, index) => {
      const label = stageLabel(event.stage);
      const last = index === task.events.length - 1;
      // Saved events repeat the stage name as their message. Every text is shown once.
      const message = [event.stage, label].includes(event.message) || shown.has(event.message) ? '' : event.message;
      shown.add(event.message);
      return {
        label,
        message,
        state: FAILED_STAGES.has(event.stage) ? 'error' : last && running ? 'active' : 'done',
      };
    });
  });

  protected readonly title = goalTitle;

  /** Applying writes to the owner's workspace, so it names the target and files first. */
  protected async confirmApply(): Promise<void> {
    const task = this.coding.activeTask();
    const approval = task?.apply_approval?.approval_id;
    if (!task || !approval) return;
    const confirmed = await firstValueFrom(
      this.dialogs.open<boolean, ConfirmDialogData>(UiConfirmDialogComponent, {
        data: {
          title: 'Apply this patch?',
          message: `These files will be changed in the workspace “${task.workspace_name}”:`,
          items: task.proposed_changes.map((c) => `${c.kind}  ${c.path}  (+${c.added_lines} −${c.removed_lines})`),
          note: 'Original files are checked again and backed up first. Nothing is committed or pushed.',
          confirmLabel: 'Approve & Apply Patch',
          cancelLabel: 'Cancel',
          focusCancel: true,
        },
      }).closed,
    );
    if (!confirmed) return;
    if (this.coding.activeTask()?.apply_approval?.approval_id !== approval) {
      this.toasts.push('The open task changed. Nothing was applied. Review it again.', 'warning');
      return;
    }
    await this.coding.applyPatch('apply');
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
