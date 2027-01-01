import { Injectable, computed, inject, signal } from '@angular/core';
import { withActionKey } from '../api/action-key';
import { ApiClientService } from '../api/api-client.service';
import {
  ApiError,
  CodingAgentView,
  CodingAttestationView,
  CodingFileChangeView,
  CodingPrepareRequest,
  CodingPrepareResponse,
  CodingProgressEventView,
  CodingProposalsResponse,
  CodingTaskCreateRequest,
  CodingTaskDetail,
  CodingTaskSummary,
  CodingWorkflowStageView,
  CodingWorkspaceView,
} from '../api/api.models';

export interface FixtureFileEntry {
  path: string;
  change: 'modified' | 'added' | 'unchanged';
  verified: boolean;
  diff: string;
  sha256Before: string;
  sha256After: string;
}

export interface FixtureVerificationCheck {
  label: string;
  detail: string;
  status: 'pass' | 'info';
}

export interface FixtureTelemetry {
  workspaceName: string;
  revision: string;
  agentLabel: string;
  durationSeconds: number;
  exitCode: number;
  activePidsAfter: number;
  testsPassed: number;
  testsTotal: number;
  costMicroUsd: number;
}

const SYNTHETIC_FIXTURE_FILES: FixtureFileEntry[] = [
  {
    path: 'pricing_calc.py',
    change: 'modified',
    verified: true,
    sha256Before: '4f2a8c19d70b',
    sha256After: 'a1c9e3045b2f',
    diff: [
      'diff --git a/pricing_calc.py b/pricing_calc.py',
      '--- a/pricing_calc.py',
      '+++ b/pricing_calc.py',
      '@@ -4,3 +4,3 @@ def apply_discount(cents: int, percent: int) -> int:',
      '     """Apply integer percentage discount to cents."""',
      '-    return cents - (cents * percent) // 10',
      '+    return cents - (cents * percent) // 100',
    ].join('\n'),
  },
  {
    path: 'test_pricing_calc.py',
    change: 'added',
    verified: true,
    sha256Before: '—',
    sha256After: '7e8b21d49c01',
    diff: [
      'diff --git a/test_pricing_calc.py b/test_pricing_calc.py',
      '--- /dev/null',
      '+++ b/test_pricing_calc.py',
      '@@ -0,0 +1,6 @@',
      '+import unittest',
      '+from pricing_calc import apply_discount',
      '+class TestPricing(unittest.TestCase):',
      '+    def test_ten_percent(self):',
      '+        self.assertEqual(apply_discount(1000, 10), 900)',
    ].join('\n'),
  },
  {
    path: 'EXPECTED_SPEC.md',
    change: 'unchanged',
    verified: true,
    sha256Before: '9b44ef120c7a',
    sha256After: '9b44ef120c7a',
    diff: '@@ -1,2 +1,2 @@\n # Qualification Spec\n apply_discount divides by 100 (integer percent).',
  },
];

const SYNTHETIC_CHECKS: FixtureVerificationCheck[] = [
  {
    label: 'Snapshot SHA-256 integrity',
    detail: 'Declared vs. actual workspace hashes match',
    status: 'pass',
  },
  {
    label: 'Symlink / junction / hardlink guard',
    detail: 'Zero reparse points or multi-link files detected',
    status: 'pass',
  },
  {
    label: 'Protected .git / .env isolation',
    detail: 'No mutations outside allowed_paths',
    status: 'pass',
  },
  {
    label: 'Secret leak scan on diff & summary',
    detail: 'No credential patterns observed',
    status: 'pass',
  },
  {
    label: 'No auto-apply / no Git mutation',
    detail: 'allow_git_mutations=false, allow_auto_apply=false',
    status: 'info',
  },
];

const SYNTHETIC_TELEMETRY: FixtureTelemetry = {
  workspaceName: 'synthetic-pricing-sandbox (fixture)',
  revision: 'HEAD~0 (disposable temp copy)',
  agentLabel: 'MockCodingAgentAdapter (simulated=true)',
  durationSeconds: 1.42,
  exitCode: 0,
  activePidsAfter: 0,
  testsPassed: 4,
  testsTotal: 4,
  costMicroUsd: 0,
};

@Injectable({ providedIn: 'root' })
export class CodingStore {
  private readonly api = inject(ApiClientService);
  private streamAbort: AbortController | null = null;

  private readonly _agents = signal<CodingAgentView[]>([]);
  private readonly _attestation = signal<CodingAttestationView | null>(null);
  private readonly _workspaces = signal<CodingWorkspaceView[]>([]);
  private readonly _realExecutionPermitted = signal(false);
  private readonly _isolationSummary = signal<string>(
    'Loading live coding-agent discovery from backend…',
  );
  private readonly _proposals = signal<CodingProposalsResponse | null>(null);
  private readonly _prepareResult = signal<CodingPrepareResponse | null>(null);
  private readonly _workflowStages = signal<CodingWorkflowStageView[]>([]);
  private readonly _tasks = signal<CodingTaskSummary[]>([]);
  private readonly _activeTask = signal<CodingTaskDetail | null>(null);
  private readonly _selectedChangePath = signal<string | null>(null);
  private readonly _loading = signal(false);
  private readonly _preparing = signal(false);
  private readonly _submitting = signal(false);
  private readonly _acting = signal(false);
  private readonly _streaming = signal(false);
  private readonly _error = signal<string | null>(null);
  private readonly _notice = signal<string | null>(null);

  readonly agents = this._agents.asReadonly();
  readonly attestation = this._attestation.asReadonly();
  readonly workspaces = this._workspaces.asReadonly();
  readonly realExecutionPermitted = this._realExecutionPermitted.asReadonly();
  readonly isolationSummary = this._isolationSummary.asReadonly();
  readonly proposals = this._proposals.asReadonly();
  readonly prepareResult = this._prepareResult.asReadonly();
  readonly workflowStages = this._workflowStages.asReadonly();
  readonly tasks = this._tasks.asReadonly();
  readonly activeTask = this._activeTask.asReadonly();
  readonly selectedChangePath = this._selectedChangePath.asReadonly();
  readonly loading = this._loading.asReadonly();
  readonly preparing = this._preparing.asReadonly();
  readonly submitting = this._submitting.asReadonly();
  readonly acting = this._acting.asReadonly();
  readonly streaming = this._streaming.asReadonly();
  readonly error = this._error.asReadonly();
  readonly notice = this._notice.asReadonly();

  readonly activeStages = computed<CodingWorkflowStageView[]>(() => {
    const task = this._activeTask();
    if (task && task.workflow_stages.length > 0) {
      return task.workflow_stages;
    }
    return this._workflowStages();
  });

  readonly selectedChange = computed<CodingFileChangeView | null>(() => {
    const task = this._activeTask();
    if (!task || task.proposed_changes.length === 0) return null;
    const path = this._selectedChangePath();
    return (
      task.proposed_changes.find((c) => c.path === path) ?? task.proposed_changes[0]
    );
  });

  readonly fixtureFiles = signal<FixtureFileEntry[]>(SYNTHETIC_FIXTURE_FILES).asReadonly();
  readonly fixtureChecks = signal<FixtureVerificationCheck[]>(SYNTHETIC_CHECKS).asReadonly();
  readonly fixtureTelemetry = signal<FixtureTelemetry>(SYNTHETIC_TELEMETRY).asReadonly();

  private readonly _fixturePreviewEnabled = signal(false);
  private readonly _selectedFilePath = signal('pricing_calc.py');

  readonly fixturePreviewEnabled = this._fixturePreviewEnabled.asReadonly();
  readonly selectedFilePath = this._selectedFilePath.asReadonly();

  readonly selectedFile = computed(
    () =>
      SYNTHETIC_FIXTURE_FILES.find((f) => f.path === this._selectedFilePath()) ??
      SYNTHETIC_FIXTURE_FILES[0],
  );

  async refresh(): Promise<void> {
    this._loading.set(true);
    this._error.set(null);
    try {
      const [agentsRes, proposalsRes, tasksRes] = await Promise.all([
        this.api.getCodingAgents(),
        this.api.getCodingProposals(),
        this.api.listCodingTasks().catch(() => [] as CodingTaskSummary[]),
      ]);
      this._agents.set(agentsRes.agents);
      this._attestation.set(agentsRes.attestation ?? null);
      this._workspaces.set(agentsRes.workspaces ?? []);
      this._realExecutionPermitted.set(agentsRes.real_execution_permitted);
      this._isolationSummary.set(agentsRes.isolation_summary);
      this._workflowStages.set(agentsRes.workflow_stages ?? []);
      this._proposals.set(proposalsRes);
      this._tasks.set(tasksRes);
      const current = this._activeTask();
      if (current) {
        const refreshed = await this.api.getCodingTask(current.task_id).catch(() => null);
        if (refreshed) {
          this.setActiveTask(refreshed);
        }
      }
    } catch (err) {
      this._error.set(
        err instanceof ApiError ? err.message : 'Unable to load coding-agent discovery status.',
      );
    } finally {
      this._loading.set(false);
    }
  }

  async prepareTask(req: CodingPrepareRequest): Promise<CodingPrepareResponse | null> {
    this._preparing.set(true);
    this._error.set(null);
    this._notice.set(null);
    try {
      const res = await this.api.prepareCodingTask(req);
      this._prepareResult.set(res);
      if (res.workflow_stages?.length) {
        this._workflowStages.set(res.workflow_stages);
      }
      return res;
    } catch (err) {
      this._error.set(
        err instanceof ApiError ? err.message : 'Unable to prepare coding task policy preview.',
      );
      return null;
    } finally {
      this._preparing.set(false);
    }
  }

  async createTask(req: CodingTaskCreateRequest, workflow?: string): Promise<CodingTaskDetail | null> {
    this._submitting.set(true);
    this._error.set(null);
    this._notice.set(null);
    try {
      const detail = await withActionKey((key) =>
        this.api.createCodingTask(req, workflow, key),
      );
      this.setActiveTask(detail);
      this._notice.set('R3 execution proposal created. Review bounds and approve or reject.');
      await this.refreshTaskList();
      return detail;
    } catch (err) {
      this._error.set(
        err instanceof ApiError ? err.message : 'Unable to create coding task proposal.',
      );
      return null;
    } finally {
      this._submitting.set(false);
    }
  }

  async selectTask(taskId: string): Promise<void> {
    this._error.set(null);
    this.stopStream();
    try {
      const detail = await this.api.getCodingTask(taskId);
      this.setActiveTask(detail);
      if (detail.status === 'running') {
        void this.streamTaskEvents(detail.task_id);
      }
    } catch (err) {
      this._error.set(
        err instanceof ApiError ? err.message : 'Unable to load coding task details.',
      );
    }
  }

  async decideExecution(decision: 'approve' | 'reject'): Promise<CodingTaskDetail | null> {
    const task = this._activeTask();
    if (!task) return null;
    this._acting.set(true);
    this._error.set(null);
    this._notice.set(null);
    try {
      const updated = await this.api.decideCodingExecution(task.task_id, {
        approval_id: task.execution_approval.approval_id,
        fingerprint: task.execution_approval.fingerprint,
        decision,
      });
      this.setActiveTask(updated);
      await this.refreshTaskList();
      if (decision === 'approve' && updated.status === 'running') {
        this._notice.set('Execution approved; streaming isolated sandbox progress…');
        void this.streamTaskEvents(updated.task_id);
      } else {
        this._notice.set('Execution proposal rejected.');
      }
      return updated;
    } catch (err) {
      this._error.set(
        err instanceof ApiError ? err.message : 'Unable to record execution approval decision.',
      );
      return null;
    } finally {
      this._acting.set(false);
    }
  }

  async cancelActiveTask(): Promise<void> {
    const task = this._activeTask();
    if (!task) return;
    this._acting.set(true);
    this._error.set(null);
    try {
      const updated = await this.api.cancelCodingTask(task.task_id);
      this.stopStream();
      this.setActiveTask(updated);
      await this.refreshTaskList();
      this._notice.set('Coding task cancelled.');
    } catch (err) {
      this._error.set(err instanceof ApiError ? err.message : 'Unable to cancel coding task.');
    } finally {
      this._acting.set(false);
    }
  }

  async applyPatch(decision: 'apply' | 'reject'): Promise<CodingTaskDetail | null> {
    const task = this._activeTask();
    if (!task || !task.apply_approval) return null;
    this._acting.set(true);
    this._error.set(null);
    this._notice.set(null);
    try {
      const updated = await this.api.applyCodingPatch(task.task_id, {
        approval_id: task.apply_approval.approval_id,
        fingerprint: task.apply_approval.fingerprint,
        decision,
      });
      this.setActiveTask(updated);
      await this.refreshTaskList();
      this._notice.set(
        decision === 'apply'
          ? 'Verified patch applied with backup. Rollback is available.'
          : 'Verified patch rejected; original workspace untouched.',
      );
      return updated;
    } catch (err) {
      this._error.set(
        err instanceof ApiError ? err.message : 'Unable to complete patch application decision.',
      );
      return null;
    } finally {
      this._acting.set(false);
    }
  }

  async rollbackPatch(): Promise<CodingTaskDetail | null> {
    const task = this._activeTask();
    if (!task) return null;
    this._acting.set(true);
    this._error.set(null);
    this._notice.set(null);
    try {
      const updated = await this.api.rollbackCodingPatch(task.task_id);
      this.setActiveTask(updated);
      await this.refreshTaskList();
      this._notice.set('Patch rolled back to exact original file digests.');
      return updated;
    } catch (err) {
      this._error.set(err instanceof ApiError ? err.message : 'Unable to roll back applied patch.');
      return null;
    } finally {
      this._acting.set(false);
    }
  }

  selectChange(path: string): void {
    this._selectedChangePath.set(path);
  }

  setFixturePreviewEnabled(enabled: boolean): void {
    this._fixturePreviewEnabled.set(enabled);
  }

  selectFile(path: string): void {
    this._selectedFilePath.set(path);
  }

  stopStream(): void {
    if (this.streamAbort) {
      this.streamAbort.abort();
      this.streamAbort = null;
    }
    this._streaming.set(false);
  }

  private setActiveTask(task: CodingTaskDetail): void {
    this._activeTask.set(task);
    if (task.proposed_changes.length > 0) {
      const currentPath = this._selectedChangePath();
      if (!task.proposed_changes.some((c) => c.path === currentPath)) {
        this._selectedChangePath.set(task.proposed_changes[0].path);
      }
    } else {
      this._selectedChangePath.set(null);
    }
  }

  private async refreshTaskList(): Promise<void> {
    const [tasksRes, proposalsRes] = await Promise.all([
      this.api.listCodingTasks().catch(() => null),
      this.api.getCodingProposals().catch(() => null),
    ]);
    if (tasksRes) this._tasks.set(tasksRes);
    if (proposalsRes) this._proposals.set(proposalsRes);
  }

  private async streamTaskEvents(taskId: string): Promise<void> {
    this.stopStream();
    const controller = new AbortController();
    this.streamAbort = controller;
    this._streaming.set(true);
    try {
      let position: string | null = null;
      let running = true;
      while (running) {
        try {
          position = await this.readTaskEvents(taskId, position, controller.signal);
        } catch (err) {
          if (!(err instanceof ApiError) || err.code !== 'STREAM_RESYNC_REQUIRED') throw err;
          position = null;
        }
        const detail = await this.api.getCodingTask(taskId);
        if (controller.signal.aborted) return;
        // The owner may have opened another task meanwhile.
        if (this._activeTask()?.task_id === taskId) this.setActiveTask(detail);
        // The laptop also ends a stream after its maximum time. Continue where it stopped.
        running = detail.status === 'running';
        if (running) await new Promise((resolve) => setTimeout(resolve, 500));
        if (controller.signal.aborted) return;
      }
      await this.refreshTaskList();
    } catch (err) {
      if (!controller.signal.aborted) {
        this._error.set(
          err instanceof ApiError ? err.message : 'Live execution stream disconnected.',
        );
      }
    } finally {
      if (this.streamAbort === controller) {
        this.streamAbort = null;
        this._streaming.set(false);
      }
    }
  }

  /** Reads one stream to its end. Returns the last event ID, or null when events were missed. */
  private async readTaskEvents(
    taskId: string,
    after: string | null,
    signal: AbortSignal,
  ): Promise<string | null> {
    const response = await this.api.openCodingTaskStream(taskId, signal, after);
    if (!response.body) return after;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let position = after;
    let buffer = '';
    while (true) {
      const { done, value } = await reader.read();
      if (done) return position;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() ?? '';
      for (const block of blocks) {
        const lines = block.split('\n');
        const field = (name: string) =>
          lines.find((ln) => ln.startsWith(name))?.slice(name.length).trim();
        if (field('event:') === 'error') return null;
        const data = field('data:');
        if (!data) continue;
        try {
          this.addProgress(taskId, JSON.parse(data) as CodingProgressEventView);
          position = field('id:') ?? position;
        } catch {
          // Ignore malformed keepalive fragments.
        }
      }
    }
  }

  private addProgress(taskId: string, ev: CodingProgressEventView): void {
    const current = this._activeTask();
    if (!current || current.task_id !== taskId) return;
    const already = current.events.some(
      (e) => e.timestamp === ev.timestamp && e.stage === ev.stage && e.message === ev.message,
    );
    if (!already) {
      this._activeTask.set({ ...current, events: [...current.events, ev] });
    }
  }
}
