import { Injectable, computed, inject, signal } from '@angular/core';
import { ApiClientService } from '../api/api-client.service';
import {
  ApiError,
  ApprovalStatus,
  ApprovalView,
  AuditView,
  ResumeRequest,
  TaskDetail,
  TaskStatus,
  TaskSummary,
} from '../api/api.models';
import { generateIdempotencyKey } from '../utils/format.util';
import { SystemStore } from './system.store';
import { ToastStore } from './toast.store';

const TERMINAL_TASK_STATUSES = new Set<TaskStatus>([
  'SUCCEEDED',
  'FAILED',
  'BLOCKED',
  'CANCELLED',
  'UNKNOWN_OUTCOME',
]);

@Injectable({ providedIn: 'root' })
export class TasksStore {
  private readonly api = inject(ApiClientService);
  private readonly system = inject(SystemStore);
  private readonly toasts = inject(ToastStore);

  private readonly _tasks = signal<TaskSummary[]>([]);
  private readonly _statusFilter = signal<TaskStatus | ''>('');
  private readonly _selectedTask = signal<TaskDetail | null>(null);
  private readonly _audit = signal<AuditView[]>([]);
  private readonly _approvals = signal<ApprovalView[]>([]);
  private readonly _approvalFilter = signal<ApprovalStatus | ''>('PENDING');
  private readonly _loadingTasks = signal(false);
  private readonly _loadingApprovals = signal(false);
  private readonly _busyAction = signal(false);

  private pollTimer: ReturnType<typeof setTimeout> | null = null;

  readonly tasks = this._tasks.asReadonly();
  readonly statusFilter = this._statusFilter.asReadonly();
  readonly selectedTask = this._selectedTask.asReadonly();
  readonly audit = this._audit.asReadonly();
  readonly approvals = this._approvals.asReadonly();
  readonly approvalFilter = this._approvalFilter.asReadonly();
  readonly loadingTasks = this._loadingTasks.asReadonly();
  readonly loadingApprovals = this._loadingApprovals.asReadonly();
  readonly busyAction = this._busyAction.asReadonly();

  readonly pendingApprovalCount = computed(
    () => this._approvals().filter((a) => a.status === 'PENDING').length,
  );

  readonly isSelectedTerminal = computed(() => {
    const task = this._selectedTask();
    return task ? TERMINAL_TASK_STATUSES.has(task.status) : true;
  });

  setStatusFilter(status: TaskStatus | ''): void {
    this._statusFilter.set(status);
    void this.loadTasks();
  }

  setApprovalFilter(status: ApprovalStatus | ''): void {
    this._approvalFilter.set(status);
    void this.loadApprovals();
  }

  async loadTasks(): Promise<TaskSummary[]> {
    this._loadingTasks.set(true);
    try {
      const filter = this._statusFilter() || null;
      const page = await this.api.listTasks(filter, 50, 0);
      this._tasks.set(page.items);
      return page.items;
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) {
        this.toasts.push(
          err instanceof ApiError ? err.message : 'Unable to load tasks.',
          'error',
        );
      }
      return [];
    } finally {
      this._loadingTasks.set(false);
    }
  }

  async loadApprovals(): Promise<ApprovalView[]> {
    this._loadingApprovals.set(true);
    try {
      const filter = this._approvalFilter() || null;
      const page = await this.api.listApprovals(filter, null, 50, 0);
      this._approvals.set(page.items);
      return page.items;
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) {
        this.toasts.push(
          err instanceof ApiError ? err.message : 'Unable to load approvals.',
          'error',
        );
      }
      return [];
    } finally {
      this._loadingApprovals.set(false);
    }
  }

  async createTask(instruction: string): Promise<TaskSummary | null> {
    const clean = instruction.trim();
    if (!clean || this.system.stopActive() || this._busyAction()) return null;
    this._busyAction.set(true);
    try {
      const summary = await this.api.createTask(
        { instruction: clean },
        generateIdempotencyKey(),
      );
      await this.loadTasks();
      await this.selectTask(summary.task_id);
      this.toasts.push('Task submitted to execution pipeline.', 'success');
      return summary;
    } catch (err) {
      this.toasts.push(
        err instanceof ApiError ? err.message : 'Unable to create task.',
        'error',
      );
      return null;
    } finally {
      this._busyAction.set(false);
    }
  }

  async selectTask(taskId: string): Promise<void> {
    this.stopPolling();
    try {
      const [detail, auditPage] = await Promise.all([
        this.api.getTask(taskId),
        this.api.getTaskAudit(taskId, 100, 0),
      ]);
      this._selectedTask.set(detail);
      this._audit.set(auditPage.items);
      if (!TERMINAL_TASK_STATUSES.has(detail.status)) {
        this.pollTimer = setTimeout(() => {
          void this.selectTask(taskId);
        }, 1500);
      } else {
        this._tasks.update((list) =>
          list.map((t) =>
            t.task_id === detail.task_id
              ? {
                  ...t,
                  status: detail.status,
                  version: detail.version,
                  updated_at: detail.updated_at,
                  error_code: detail.error_code,
                }
              : t,
          ),
        );
      }
    } catch (err) {
      this.toasts.push(
        err instanceof ApiError ? err.message : 'Unable to load task details.',
        'error',
      );
    }
  }

  async cancelTask(taskId: string, reason?: string): Promise<boolean> {
    if (this._busyAction()) return false;
    this._busyAction.set(true);
    try {
      const detail = await this.api.cancelTask(taskId, reason);
      this._selectedTask.set(detail);
      await this.loadTasks();
      this.toasts.push('Task cancellation requested.', 'info');
      return true;
    } catch (err) {
      this.toasts.push(
        err instanceof ApiError ? err.message : 'Unable to cancel task.',
        'error',
      );
      return false;
    } finally {
      this._busyAction.set(false);
    }
  }

  async resumeTask(taskId: string, body: ResumeRequest): Promise<boolean> {
    if (this._busyAction()) return false;
    this._busyAction.set(true);
    try {
      const detail = await this.api.resumeTask(taskId, body);
      this._selectedTask.set(detail);
      await this.selectTask(taskId);
      await this.loadTasks();
      this.toasts.push('Task resumed.', 'success');
      return true;
    } catch (err) {
      this.toasts.push(
        err instanceof ApiError ? err.message : 'Unable to resume task.',
        'error',
      );
      return false;
    } finally {
      this._busyAction.set(false);
    }
  }

  async decideApproval(
    approval: ApprovalView,
    decision: 'approve' | 'reject',
    reason?: string,
  ): Promise<boolean> {
    if (this._busyAction()) return false;
    this._busyAction.set(true);
    try {
      await this.api.decideApproval(approval.approval_id, {
        decision,
        fingerprint: approval.fingerprint,
        expected_version: approval.version,
        ...(reason?.trim() ? { reason: reason.trim() } : {}),
      });
      await this.loadApprovals();
      if (this._selectedTask()?.task_id === approval.task_id) {
        await this.selectTask(approval.task_id);
      }
      this.toasts.push(
        decision === 'approve'
          ? 'Single-use approval recorded.'
          : 'Approval request rejected.',
        decision === 'approve' ? 'success' : 'info',
      );
      return true;
    } catch (err) {
      this.toasts.push(
        err instanceof ApiError ? err.message : 'Unable to submit approval decision.',
        'error',
      );
      return false;
    } finally {
      this._busyAction.set(false);
    }
  }

  stopPolling(): void {
    if (this.pollTimer !== null) {
      clearTimeout(this.pollTimer);
      this.pollTimer = null;
    }
  }

  reset(): void {
    this.stopPolling();
    this._tasks.set([]);
    this._selectedTask.set(null);
    this._audit.set([]);
    this._approvals.set([]);
  }
}
