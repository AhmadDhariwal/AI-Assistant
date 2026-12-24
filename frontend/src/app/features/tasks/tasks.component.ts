import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApprovalView, StepStatus, TaskStatus } from '../../core/api/api.models';
import { SystemStore } from '../../core/state/system.store';
import { TasksStore } from '../../core/state/tasks.store';
import { formatMicroUsd, formatShortSha, formatTimestamp } from '../../core/utils/format.util';
import {
  ApprovalDialogComponent,
  ApprovalDialogResult,
} from '../../shared/components/approval-dialog/approval-dialog.component';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiEmptyStateComponent } from '../../shared/components/ui-empty-state/ui-empty-state.component';
import { UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';

import { WorkflowComponent } from '../../shared/components/workflow/workflow.component';

@Component({
  selector: 'ai-tasks',
  standalone: true,
  imports: [WorkflowComponent, FormsModule, UiBadgeComponent, UiEmptyStateComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './tasks.component.html',
})
export class TasksComponent implements OnInit {
  protected readonly tasks = inject(TasksStore);
  protected readonly system = inject(SystemStore);
  private readonly dialog = inject(UiDialogService);

  protected readonly instruction = signal('');
  protected readonly answerText = signal('');
  protected readonly activeTaskCount = computed(() =>
    this.tasks.tasks().filter((t) =>
      ['QUEUED', 'RUNNING', 'PLANNING', 'VERIFYING', 'AWAITING_APPROVAL'].includes(t.status),
    ).length,
  );

  ngOnInit(): void {
    void this.tasks.loadTasks();
    void this.tasks.loadApprovals();
  }

  protected async submitTask(): Promise<void> {
    const res = await this.tasks.createTask(this.instruction());
    if (res) this.instruction.set('');
  }

  protected async submitHealth(): Promise<void> {
    await this.tasks.createTask('system_health');
  }

  protected async submitAnswer(taskId: string, expectedVersion: number, questionId: string): Promise<void> {
    const ok = await this.tasks.resumeTask(taskId, {
      action: 'answer',
      expected_version: expectedVersion,
      question_id: questionId,
      answer: this.answerText().trim(),
    });
    if (ok) this.answerText.set('');
  }

  protected openTaskApproval(taskId: string): void {
    const approval = this.tasks
      .approvals()
      .find((a) => a.task_id === taskId && a.status === 'PENDING');
    if (!approval) return;
    const ref = this.dialog.open<ApprovalDialogResult, ApprovalView>(ApprovalDialogComponent, {
      data: approval,
    });
    ref.closed.subscribe((result) => {
      if (result) {
        void this.tasks.decideApproval(approval, result.decision, result.reason);
      }
    });
  }

  protected statusVariant(status: TaskStatus): BadgeVariant {
    if (status === 'SUCCEEDED') return 'success';
    if (status === 'FAILED' || status === 'BLOCKED' || status === 'UNKNOWN_OUTCOME') return 'danger';
    if (status === 'AWAITING_APPROVAL' || status === 'NEEDS_USER_INPUT' || status === 'WAITING_BUDGET') {
      return 'warning';
    }
    if (status === 'RUNNING' || status === 'PLANNING' || status === 'VERIFYING') return 'info';
    return 'neutral';
  }

  protected stepVariant(status: StepStatus): BadgeVariant {
    if (status === 'SUCCEEDED') return 'success';
    if (status === 'FAILED' || status === 'UNKNOWN_OUTCOME') return 'danger';
    if (status === 'AWAITING_APPROVAL' || status === 'RUNNING' || status === 'VERIFYING') return 'warning';
    return 'neutral';
  }

  protected dotClass(status: StepStatus): string {
    if (status === 'SUCCEEDED') return 'ai-timeline__dot ai-timeline__dot--done';
    if (status === 'FAILED' || status === 'UNKNOWN_OUTCOME') return 'ai-timeline__dot ai-timeline__dot--error';
    if (status === 'AWAITING_APPROVAL' || status === 'RUNNING' || status === 'VERIFYING') {
      return 'ai-timeline__dot ai-timeline__dot--active';
    }
    return 'ai-timeline__dot';
  }

  protected shortSha(v: string, len = 12): string {
    return formatShortSha(v, len);
  }

  protected formatTime(iso: string): string {
    return formatTimestamp(iso);
  }

  protected formatCost(microUsd: number): string {
    return formatMicroUsd(microUsd, 6);
  }

  protected formatCostShort(microUsd: number): string {
    return formatMicroUsd(microUsd, 4);
  }
}
