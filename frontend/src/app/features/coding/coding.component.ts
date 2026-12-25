import {
  ChangeDetectionStrategy,
  Component,
  OnDestroy,
  OnInit,
  ViewEncapsulation,
  computed,
  effect,
  inject,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { CodingStore } from '../../core/state/coding.store';
import { formatMicroUsd, formatShortSha, parseUnifiedDiff } from '../../core/utils/format.util';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';
import { CodingTaskComponent, goalTitle, taskBadgeVariant } from '../../shared/components/coding-task/coding-task.component';
import { ContextFilesComponent } from '../../shared/components/coding-task/context-files.component';

import { ActivatedRoute } from '@angular/router';
import { Workflow, WorkflowHandoff, waitingRoute, workflowPath } from '../../core/api/workflows';
import { ApiClientService } from '../../core/api/api-client.service';

@Component({
  selector: 'ai-coding',
  standalone: true,
  imports: [FormsModule, CodingTaskComponent, ContextFilesComponent, UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './coding.component.html',
})
export class CodingComponent implements OnInit, OnDestroy {
  private readonly api = inject(ApiClientService);
  protected readonly workflow = inject(ActivatedRoute, {optional: true})?.snapshot.queryParamMap.get('workflow') ?? undefined;
  protected readonly handoff = signal('Checking workflow scope…');
  protected readonly linked = signal(false);
  protected readonly coding = inject(CodingStore);
  protected readonly taskBadgeVariant = taskBadgeVariant;
  protected readonly title = goalTitle;

  protected readonly prepAgentId = signal('codex');
  protected readonly prepWorkspaceId = signal('');
  protected readonly prepPaths = signal('pricing_calc.py');
  protected readonly prepVerification = signal<'none' | 'pytest' | 'unittest'>('unittest');
  protected readonly prepSpendCap = signal(50_000);
  protected readonly prepGoal = signal('');

  protected readonly selectedAgentPermitted = computed(() => {
    const found = this.coding.agents().find((a) => a.agent_id === this.prepAgentId());
    return Boolean(found?.execution_permitted);
  });

  protected readonly canCreateTask = computed(
    () => (!this.workflow || this.linked()) &&
      this.selectedAgentPermitted() &&
      !this.coding.submitting() &&
      this.prepWorkspaceId().length > 0 &&
      this.prepGoal().trim().length > 0 &&
      this.prepPaths().trim().length > 0 &&
      this.prepSpendCap() >= 1 &&
      this.prepSpendCap() <= 50_000,
  );

  protected readonly fixtureDiffLines = computed(() =>
    parseUnifiedDiff(this.coding.selectedFile().diff),
  );

  constructor() {
    effect(() => {
      const list = this.coding.workspaces();
      if (!this.prepWorkspaceId() && list.length > 0) {
        this.prepWorkspaceId.set(list[0].workspace_id);
      }
    });
  }

  async ngOnInit(): Promise<void> {
    await this.coding.refresh();
    if (!this.workflow) return;
    try {
      const plan = await this.api.request<Workflow>(workflowPath(this.workflow));
      const task = plan.steps.find(s => s.action === 'code')?.reference;
      if (task) {
        await this.coding.selectTask(task);
        this.handoff.set('Linked coding task. Check its verification and approval state below.');
        return;
      }
      if (waitingRoute(plan) !== '/coding') throw new Error();
      const view = await this.api.request<WorkflowHandoff>(workflowPath(plan.id, 'handoff'));
      this.prepGoal.set(view.goal || plan.objective);
      const workspace = view.workspace_id ?? plan.workspace_id;
      if (workspace) this.prepWorkspaceId.set(workspace);
      if (view.target_paths.length) this.prepPaths.set(view.target_paths.join(', '));
      if (view.agent_id) this.prepAgentId.set(view.agent_id);
      this.linked.set(true);
      this.handoff.set(view.reason ||
        'Workflow goal and files loaded. Review the workspace, exact files, verification and spending limit before proceeding.');
    } catch {
      this.handoff.set('Workflow unavailable. Return to Tasks to check the current decision.');
    }
  }

  ngOnDestroy(): void {
    this.coding.stopStream();
  }

  protected selectEligibleAgent(agentId: string): void {
    this.prepAgentId.set(agentId);
  }

  protected agentBadgeVariant(state: string): BadgeVariant {
    if (state === 'available') return 'success';
    if (state === 'not_installed') return 'neutral';
    if (state === 'detected_untrusted') return 'warning';
    return 'blocked';
  }

  protected agentStateLabel(state: string): string {
    if (state === 'available') return 'AVAILABLE · ATTESTED';
    if (state === 'not_installed') return 'NOT INSTALLED · BLOCKED';
    if (state === 'detected_untrusted') return 'UNTRUSTED · BLOCKED';
    return 'BLOCKED';
  }

  protected workflowBadgeVariant(status: string): BadgeVariant {
    if (status === 'completed' || status === 'ready') return 'success';
    if (status === 'active') return 'info';
    if (status === 'failed') return 'danger';
    if (status === 'blocked') return 'blocked';
    return 'neutral';
  }

  protected workflowStatusLabel(status: string): string {
    if (status === 'completed') return 'DONE';
    if (status === 'active') return 'ACTIVE';
    if (status === 'ready') return 'READY';
    if (status === 'failed') return 'FAILED';
    if (status === 'blocked') return 'BLOCKED';
    return 'PENDING';
  }

  protected shortSha(value: string, length: number): string {
    return formatShortSha(value, length);
  }

  protected fmtUsd(microUsd: number): string {
    return formatMicroUsd(microUsd, 4);
  }

  protected submitPrepare(): void {
    const paths = this.parseTargetPaths();
    if (!this.prepGoal().trim() || paths.length === 0) return;
    void this.coding.prepareTask({
      agent_id: this.prepAgentId(),
      goal: this.prepGoal().trim(),
      target_paths: paths,
      verification_profile: this.prepVerification(),
      requested_spend_cap_micro_usd: Number(this.prepSpendCap()) || 50_000,
      workspace_id: this.prepWorkspaceId() || null,
    });
  }

  protected submitCreateTask(): void {
    if (!this.canCreateTask()) return;
    const paths = this.parseTargetPaths();
    void this.coding.createTask({
      agent_id: this.prepAgentId(),
      workspace_id: this.prepWorkspaceId(),
      goal: this.prepGoal().trim(),
      target_paths: paths,
      verification_profile: this.prepVerification(),
      requested_spend_cap_micro_usd: Number(this.prepSpendCap()) || 50_000,
    }, this.workflow).then(task => {
      if (task && this.workflow) {
        this.linked.set(false);
        this.handoff.set('Proposal linked. Execution and application need separate approval.');
      }
    });
  }

  protected togglePreview(event: Event): void {
    const checked = (event.target as HTMLInputElement).checked;
    this.coding.setFixturePreviewEnabled(checked);
  }

  private parseTargetPaths(): string[] {
    return this.prepPaths()
      .split(',')
      .map((p) => p.trim())
      .filter((p) => p.length > 0);
  }
}
