import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApprovalView, StepStatus, TaskStatus } from '../../core/api/api.models';
import { SystemStore } from '../../core/state/system.store';
import { TasksStore } from '../../core/state/tasks.store';
import { formatMicroUsd, formatShortSha, formatTimestamp } from '../../core/utils/format.util';
import {
  ApprovalDialogComponent,
  ApprovalDialogResult,
} from '../../shared/components/approval-dialog.component';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiEmptyStateComponent } from '../../shared/components/ui-empty-state.component';
import { UiIconComponent } from '../../shared/components/ui-icon.component';

import { WorkflowComponent } from '../../shared/components/workflow.component';

@Component({
  selector: 'ai-tasks',
  standalone: true,
  imports: [WorkflowComponent, FormsModule, UiBadgeComponent, UiEmptyStateComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <header class="ai-page-head">
        <div class="ai-page-head__text">
          <span class="ai-page-head__eyebrow">Operations</span>
          <h2 class="ai-page-head__title">Task Orchestration</h2>
          <p class="ai-page-head__lede">Policy-checked execution timelines, single-use approvals, and independent postcondition verification.</p>
        </div>
      </header>

      <div class="ai-kpi-grid" aria-label="Task metrics">
        <div class="ai-kpi-card">
          <span class="ai-icon-well" aria-hidden="true"><ai-icon name="tasks" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Loaded Tasks</span>
            <span class="ai-kpi-card__value">{{ tasks.tasks().length }}</span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--info" aria-hidden="true"><ai-icon name="activity" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Queued / Active</span>
            <span class="ai-kpi-card__value">{{ activeTaskCount() }}</span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--warning" aria-hidden="true"><ai-icon name="shield" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Pending Approvals</span>
            <span class="ai-kpi-card__value">{{ tasks.pendingApprovalCount() }}</span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--neutral" aria-hidden="true"><ai-icon name="cpu" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Settled Spend</span>
            <span class="ai-kpi-card__value">{{ formatCostShort(system.settledMicroUsd()) }}</span>
          </div>
        </div>
      </div>

      <ai-workflow scope="tasks" />
      <section class="ai-card ai-card--sectioned">
        <header class="ai-card__header">
          <div class="ai-card__title-group">
            <span class="ai-icon-well" aria-hidden="true"><ai-icon name="tasks" /></span>
            <div>
              <h3 class="ai-card__title">Submit Task</h3>
              <p class="ai-card__subtitle">Tasks run through policy verification, single-use approvals, and independent postcondition checks.</p>
            </div>
          </div>
          <button
            type="button"
            class="ai-btn ai-btn--sm"
            [disabled]="system.stopActive() || tasks.busyAction()"
            (click)="submitHealth()"
          >
            <ai-icon name="shield" /> Check system health
          </button>
        </header>
        <div class="ai-card__body">
          <form class="ai-row ai-nowrap" (ngSubmit)="submitTask()">
          <label class="ai-sr-only" for="ai-task-instruction">Task instruction</label>
          <input
            id="ai-task-instruction"
            name="instruction"
            class="ai-input"
            type="text"
            maxlength="2000"
            placeholder="Describe a bounded task (e.g. system_health)…"
            [disabled]="system.stopActive() || tasks.busyAction()"
            [ngModel]="instruction()"
            (ngModelChange)="instruction.set($event)"
          />
          <button
            type="submit"
            class="ai-btn ai-btn--primary"
            [disabled]="system.stopActive() || tasks.busyAction() || !instruction().trim()"
          >
            Run Task
          </button>
          </form>
        </div>
      </section>

      <div class="ai-split-grid">
        <!-- Task History List -->
        <section class="ai-card">
          <header class="ai-card__header">
            <h3 class="ai-card__title">Execution History</h3>
            <select
              class="ai-select ai-w-auto"
              aria-label="Filter tasks by status"
              [ngModel]="tasks.statusFilter()"
              (ngModelChange)="tasks.setStatusFilter($event)"
            >
              <option value="">All statuses</option>
              <option value="QUEUED">Queued</option>
              <option value="RUNNING">Running</option>
              <option value="AWAITING_APPROVAL">Awaiting approval</option>
              <option value="NEEDS_USER_INPUT">Needs input</option>
              <option value="SUCCEEDED">Succeeded</option>
              <option value="CANCELLED">Cancelled</option>
              <option value="FAILED">Failed</option>
              <option value="BLOCKED">Blocked</option>
            </select>
          </header>

          @if (tasks.tasks().length > 0) {
            <div class="ai-table-wrap">
              <table class="ai-table">
                <thead>
                  <tr><th>ID</th><th>Status</th><th>Updated</th></tr>
                </thead>
                <tbody>
                  @for (t of tasks.tasks(); track t.task_id) {
                    <tr
                      [class.is-selected]="tasks.selectedTask()?.task_id === t.task_id"
                      class="ai-pointer"
                      (click)="tasks.selectTask(t.task_id)"
                    >
                      <td class="ai-mono">{{ shortSha(t.task_id, 8) }}</td>
                      <td>
                        <ai-badge [variant]="statusVariant(t.status)">{{ t.status }}</ai-badge>
                      </td>
                      <td class="ai-hint ai-mono">{{ formatTime(t.updated_at) }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          } @else {
            <ai-empty-state
              icon="tasks"
              title="No tasks yet"
              description="Submit a bounded task above or click Check system health."
            />
          }
        </section>

        <!-- Task Detail & Step Timeline -->
        <section class="ai-card">
          @if (tasks.selectedTask(); as detail) {
            <header class="ai-card__header">
              <div>
                <h3 class="ai-card__title ai-mono">Task {{ shortSha(detail.task_id, 12) }}</h3>
                <p class="ai-card__subtitle">
                  Version {{ detail.version }} · Cancellation: {{ detail.cancellation_status }} · Cost: {{ formatCost(detail.usage_micro_usd) }}
                </p>
              </div>
              <div class="ai-row">
                <ai-badge [variant]="statusVariant(detail.status)">{{ detail.status }}</ai-badge>
                @if (!tasks.isSelectedTerminal()) {
                  <button
                    type="button"
                    class="ai-btn ai-btn--danger-outline ai-btn--sm"
                    [disabled]="detail.status === 'CANCEL_REQUESTED' || tasks.busyAction()"
                    (click)="tasks.cancelTask(detail.task_id)"
                  >
                    <ai-icon name="stop" /> Cancel task
                  </button>
                }
              </div>
            </header>

            @if (detail.pending_approval_ids.length > 0) {
              <div class="ai-alert ai-alert--warning ai-between">
                <span>This task is paused awaiting single-use owner approval.</span>
                <button type="button" class="ai-btn ai-btn--sm ai-btn--primary" (click)="openTaskApproval(detail.task_id)">
                  Review approval
                </button>
              </div>
            }

            @if (detail.input_question; as q) {
              <div class="ai-alert ai-alert--info">
                <div class="ai-field ai-flex-1">
                  <strong>Input required: {{ q.text }}</strong>
                  <div class="ai-row ai-nowrap">
                    <input
                      class="ai-input"
                      type="text"
                      [ngModel]="answerText()"
                      (ngModelChange)="answerText.set($event)"
                      placeholder="Enter answer…"
                    />
                    <button
                      type="button"
                      class="ai-btn ai-btn--primary ai-btn--sm"
                      [disabled]="!answerText().trim() || tasks.busyAction()"
                      (click)="submitAnswer(detail.task_id, detail.version, q.question_id)"
                    >
                      Submit
                    </button>
                  </div>
                </div>
              </div>
            }

            <div>
              <span class="ai-label ai-block ai-mb-3">Execution Timeline</span>
              @if (detail.steps.length > 0) {
                <div class="ai-timeline">
                  @for (step of detail.steps; track step.step_id) {
                    <div class="ai-timeline__step">
                      <span [class]="dotClass(step.status)"></span>
                      <div class="ai-between">
                        <strong>Step {{ step.ordinal }}: <span class="ai-mono">{{ step.tool_id }}</span></strong>
                        <ai-badge [variant]="stepVariant(step.status)">{{ step.status }}</ai-badge>
                      </div>
                      @if (step.outcome) {
                        <span class="ai-hint ai-mono">{{ step.outcome }}</span>
                      }
                    </div>
                  }
                </div>
              } @else {
                <p class="ai-hint">No steps recorded yet.</p>
              }
            </div>

            <div>
              <span class="ai-label ai-block ai-mb-2">Audit Events</span>
              <div class="ai-table-wrap">
                <table class="ai-table">
                  <thead>
                    <tr><th>Seq</th><th>Actor</th><th>Event</th><th>Outcome</th><th>Time</th></tr>
                  </thead>
                  <tbody>
                    @for (ev of tasks.audit(); track ev.sequence) {
                      <tr>
                        <td class="ai-mono">{{ ev.sequence }}</td>
                        <td class="ai-mono">{{ ev.actor }}</td>
                        <td class="ai-mono">{{ ev.event_code }}</td>
                        <td class="ai-mono">{{ ev.outcome_code || '—' }}</td>
                        <td class="ai-hint ai-mono">{{ formatTime(ev.timestamp) }}</td>
                      </tr>
                    } @empty {
                      <tr><td colspan="5" class="ai-hint">No audit entries recorded.</td></tr>
                    }
                  </tbody>
                </table>
              </div>
            </div>
          } @else {
            <ai-empty-state
              icon="tasks"
              title="Select a task"
              description="Choose any task from the execution history to inspect its plan steps, approvals, and audit log."
            />
          }
        </section>
      </div>
    </div>
  `,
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
