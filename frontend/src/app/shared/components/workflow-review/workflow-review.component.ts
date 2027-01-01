import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { DatePipe } from '@angular/common';
import { ApiClientService } from '../../../core/api/api-client.service';
import { ApiError } from '../../../core/api/api.models';
import { Workflow, WorkflowHandoff, reviewedStep, workflowPath } from '../../../core/api/workflows';
import { CodingStore } from '../../../core/state/coding.store';
import { ConversationStore } from '../../../core/state/conversation.store';
import { ResearchStore } from '../../../core/state/research.store';
import { SystemStore } from '../../../core/state/system.store';
import { formatMicroUsd } from '../../../core/utils/format.util';
import { isSafeHttpsUrl } from '../../../core/utils/markdown.util';
import { CodingTaskComponent } from '../coding-task/coding-task.component';

/** Reviews and dispatches one waiting step in place, through the existing gated services. */
@Component({
  selector: 'ai-workflow-review',
  imports: [CodingTaskComponent, DatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './workflow-review.component.html',
})
export class WorkflowReviewComponent {
  readonly plan = input.required<Workflow>();
  /** The step changed on the server. The parent reloads the plan and never infers progress. */
  readonly changed = output<void>();
  readonly updated = output<Workflow>();
  protected readonly research = inject(ResearchStore);
  protected readonly coding = inject(CodingStore);
  protected readonly system = inject(SystemStore);
  private readonly conversations = inject(ConversationStore);
  private readonly api = inject(ApiClientService);

  readonly view = signal<WorkflowHandoff | null>(null);
  readonly error = signal('');
  protected readonly goal = signal('');
  protected readonly paths = signal('');
  protected readonly tests = signal<'unittest' | 'pytest'>('unittest');
  private readonly refreshing = signal(false);
  protected readonly working = computed(() => this.refreshing() || this.research.runningResearch() ||
    this.research.runningSynthesis() || this.coding.submitting());
  protected readonly taskId = computed(() => this.plan().steps.find(s => s.action === 'code')?.reference ?? null);
  private readonly key = computed(() => {
    const plan = this.plan();
    const step = reviewedStep(plan);
    return step && !(step.action === 'code' && step.reference) && plan.status === 'waiting' && !this.system.stopActive()
      ? JSON.stringify([plan.id, plan.revision]) : '';
  });
  private readonly taskState = computed(() => {
    const task = this.coding.activeTask();
    return task && task.task_id === this.taskId() ? task.status : '';
  });
  private ticket = 0;
  private shown = '';
  protected readonly usd = formatMicroUsd;
  protected readonly safe = isSafeHttpsUrl;

  constructor() {
    effect(() => {
      // Every plan reload revalidates the evidence, even when the revision did not change.
      this.plan();
      const key = this.key();
      untracked(() => void this.load(key));
    });
    effect(() => {
      const id = this.taskId();
      untracked(() => {
        if (id && this.coding.activeTask()?.task_id !== id) void this.coding.selectTask(id);
      });
    });
    let known = '';
    effect(() => {
      const state = this.taskState();
      if (state && known && state !== known) untracked(() => this.changed.emit());
      known = state;
    });
    inject(DestroyRef).onDestroy(() => ++this.ticket);
  }

  private async load(key: string): Promise<void> {
    const ticket = ++this.ticket;
    this.view.set(null);
    this.error.set('');
    if (!key) return;
    try {
      const view = await this.api.request<WorkflowHandoff>(workflowPath(this.plan().id, 'handoff'));
      if (ticket !== this.ticket) return;
      this.research.useHandoff(view, this.plan().conversation_id);
      this.goal.set(view.goal);
      this.paths.set(view.target_paths.join(', '));
      this.tests.set(view.verification_profile);
      this.view.set(view);
      const shown = view.workflow_id + view.action;
      if (shown !== this.shown) {
        this.shown = shown;
        requestAnimationFrame(() => document.getElementById('ai-step-review')?.scrollIntoView({ block: 'nearest' }));
      }
    } catch (err) {
      if (ticket === this.ticket) this.error.set(err instanceof ApiError ? err.message : 'The next step could not be loaded.');
    }
  }

  protected value(event: Event): string {
    return (event.target as HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement).value;
  }

  protected setTests(event: Event): void {
    this.tests.set(this.value(event) === 'pytest' ? 'pytest' : 'unittest');
  }

  private finish(ok: boolean, reason: string | null): void {
    if (!ok) this.error.set(reason ?? 'The step did not complete. Nothing was retried.');
    this.changed.emit();
  }

  async search(): Promise<void> {
    if (this.working()) return;
    this.error.set('');
    // Reads free-tier account status first. A paid plan stops here, before any search.
    if (!this.research.tavilyEligible() && !await this.research.verifyTavily()) {
      this.error.set(this.research.lastError() ?? 'Only the free Tavily plan is allowed. No search was sent.');
      return;
    }
    this.research.setResearchConsent(true);
    const result = await this.research.runPublicResearch(this.plan().id);
    this.finish(result !== null, this.research.lastError());
  }

  async synthesize(): Promise<void> {
    if (this.working()) return;
    this.error.set('');
    this.research.setSynthesisConsent(true);
    const result = await this.research.runGroundedSynthesis(this.plan().id);
    this.finish(result !== null, this.research.lastError());
  }

  async propose(): Promise<void> {
    const view = this.view();
    if (this.working() || !view?.agent_id || !view.workspace_id) return;
    this.error.set('');
    const task = await this.coding.createTask({
      agent_id: view.agent_id,
      workspace_id: view.workspace_id,
      goal: this.goal().trim(),
      target_paths: this.paths().split(',').map(p => p.trim()).filter(Boolean),
      verification_profile: this.tests(),
      requested_spend_cap_micro_usd: view.max_cost_micro_usd,
    }, this.plan().id);
    this.finish(task !== null, this.coding.error());
  }

  async refreshEvidence(): Promise<void> {
    if (this.working()) return;
    this.refreshing.set(true);
    this.error.set('');
    try {
      this.updated.emit(await this.api.request<Workflow>(workflowPath(this.plan().id, 'evidence/refresh'),
        { method: 'POST', body: {} }));
    } catch (err) {
      this.error.set(err instanceof ApiError ? err.message : 'Evidence could not be refreshed.');
    } finally {
      this.refreshing.set(false);
    }
  }

  protected async stop(): Promise<void> {
    await this.conversations.refreshActive(this.plan().conversation_id).catch(() => null);
    await this.conversations.stopActiveTurn();
  }
}
