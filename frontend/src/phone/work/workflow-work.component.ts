import { Component, DestroyRef, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import {
  ChatConsentReview, ConversationDetail, ConversationSummary, PhoneModelOption, WorkflowView as Workflow,
} from '../models';
import { formatMicroUsd } from '../safe-text';
import { JsonObject } from '../signing';
import { CodingProposalComponent, Proposal } from './coding-proposal.component';
import { ResearchHandoff, ResearchWorkComponent } from './research-work.component';
import { WorkflowStepsComponent, WorkflowView } from './workflow-steps.component';
import { WorkClient } from './work-client';

interface Handoff extends ResearchHandoff {
  ready: boolean;
  workspace_id: string | null;
  workspace_name: string | null;
  goal: string;
  agent_id: string | null;
  verification_profile: 'unittest' | 'pytest';
  max_cost_micro_usd: number;
  files: string[];
  task: { task_id: string } | null;
}

interface Choice {
  target: string;
  provider: string;
  model: string | null;
  profile_key: string | null;
  label: string;
  eligible: boolean;
}

interface PlanningReview {
  body: { revision: number; conversation_revision: number; profile_key: string };
  shown: ChatConsentReview;
}

const WITH_TEXT = new Set(['retrieve', 'research', 'synthesize', 'code']);

/** Prepare, change, start and continue a plan. Every step with an effect has its own review. */
@Component({
  selector: 'ph-workflow-work',
  standalone: true,
  imports: [CodingProposalComponent, ResearchWorkComponent, WorkflowStepsComponent],
  template: `
    @if (plan(); as flow) {
      @if (complete(); as whole) {
        <ph-workflow-steps [plan]="whole" (advance)="advance($event)" (handoff)="next()" (cancel)="cancel()" />
        @if (flow.status === 'preview') {
          @if (!editing()) {
            <button type="button" class="ai-btn" (click)="edit(flow)">Change the plan</button>
          } @else {
            <section class="ph-review">
              @for (step of flow.steps; track $index) {
                @if (texts()[$index] !== null) {
                  <label class="ai-label" [for]="'ph-step-' + $index">{{ step.action }}</label>
                  <textarea class="ai-textarea" [id]="'ph-step-' + $index" maxlength="1200" #text
                    [value]="texts()[$index]" (input)="write($index, text.value)"></textarea>
                }
              }
              @if (writers().length) {
                <label class="ai-label" for="ph-writer">Model for the summary</label>
                <select id="ph-writer" class="ai-select" #writer (change)="summaryModel.set(writer.value)">
                  <option value="">Do not change</option>
                  @for (item of writers(); track $index) { <option [value]="$index">{{ item.label }}</option> }
                </select>
              }
              <div class="ph-stop-actions">
                <button type="button" class="ai-btn" [disabled]="work.busy()" (click)="save(flow)">Save changes</button>
                <button type="button" class="ai-btn" (click)="editing.set(false)">Keep the plan</button>
              </div>
            </section>
          }
        }
      } @else {
        <p role="status">Review on the laptop.</p>
        @if (['preview', 'waiting', 'running'].includes(flow.status)) {
          <button type="button" class="ai-btn" [disabled]="work.busy()" (click)="cancel()">Cancel plan</button>
        }
      }
      @if (planners().length && ['preview', 'clarify'].includes(flow.status)) {
        <section class="ph-review">
          @if (planning(); as asked) {
            <h3 class="ai-card__title">Review the planning request</h3>
            <p>{{ asked.shown.provider }} · {{ asked.shown.model }}</p>
            <p>Limit {{ money(asked.shown.max_reservation_micro_usd) }}
              ({{ asked.shown.max_reservation_micro_usd }} micro-USD)</p>
            <div class="ph-review__msgs">
              @for (item of asked.shown.messages; track $index) {
                <div class="ph-review__msg"><strong>{{ item.role }}:</strong> {{ item.text }}</div>
              }
            </div>
            <div class="ph-stop-actions">
              <button type="button" class="ai-btn" [disabled]="work.busy()" (click)="ask(asked)">
                Confirm with fingerprint</button>
              <button type="button" class="ai-btn" (click)="dismiss()">Cancel</button>
            </div>
          } @else {
            <label class="ai-label" for="ph-planner">Let a model suggest the plan</label>
            <select id="ph-planner" class="ai-select" #planner (change)="chosen.set(planner.value)">
              <option value="" [selected]="!chosen()">Choose a model</option>
              @for (item of planners(); track item.profile_key) {
                <option [value]="item.profile_key" [selected]="item.profile_key === chosen()">{{ item.label }}</option>
              }
            </select>
            <button type="button" class="ai-btn" [disabled]="work.busy() || !chosen()" (click)="reviewPlanning(flow)">
              Review request</button>
          }
        </section>
      }
      @if (handoff(); as step) {
        @if (!step.ready) {
          <p role="status">This step is not ready. Refresh the evidence, or continue on the laptop.</p>
          <button type="button" class="ai-btn" [disabled]="work.busy()" (click)="refresh()">Refresh evidence</button>
        } @else if (step.action === 'code') {
          @if (step.task; as task) {
            <button type="button" class="ai-btn" (click)="coding.emit(task.task_id)">Open the coding task</button>
          } @else if (proposal(); as asked) {
            <ph-coding-proposal [proposal]="asked" [workspace]="step.workspace_name ?? ''" [suggested]="step.goal"
              [busy]="work.busy()" (propose)="propose($event)" />
          }
        } @else {
          <ph-research-work [chat]="flow.conversation_id" [workflow]="flow.id" [handoff]="step" [models]="models()"
            [mock]="mock()" (changed)="done()" />
        }
      }
    } @else {
      <section class="ph-review">
        <h3 class="ai-card__title">New plan</h3>
        <label class="ai-label" for="ph-plan-chat">Chat</label>
        <select id="ph-plan-chat" class="ai-select" #room (change)="chat.set(room.value)">
          <option value="" [selected]="!chat()">Choose a chat</option>
          @for (item of chats(); track item.id) {
            <option [value]="item.id" [selected]="item.id === chat()">{{ item.title || 'Untitled chat' }}</option>
          }
        </select>
        <label class="ai-label" for="ph-goal">What should be done?</label>
        <textarea id="ph-goal" class="ai-textarea ph-textarea" maxlength="2000" #goal
          [value]="objective()" (input)="objective.set(goal.value)"></textarea>
        <button type="button" class="ai-btn" [disabled]="work.busy() || !chat() || !objective().trim()"
          (click)="create()">Prepare plan</button>
        <p class="ai-hint">Nothing starts before you have reviewed the plan.</p>
      </section>
    }
  `,
})
export class WorkflowWorkComponent {
  protected readonly work = inject(WorkClient);
  private readonly gone = inject(DestroyRef);
  readonly plan = input<Workflow | null>(null);
  readonly chats = input<readonly ConversationSummary[]>([]);
  readonly models = input<readonly PhoneModelOption[]>([]);
  readonly mock = input(false);
  readonly opened = output<string>();
  readonly changed = output<string>();
  readonly coding = output<string>();

  readonly money = formatMicroUsd;
  readonly chat = signal('');
  readonly objective = signal('');
  readonly editing = signal(false);
  readonly texts = signal<(string | null)[]>([]);
  readonly summaryModel = signal('');
  readonly choices = signal<Choice[]>([]);
  readonly chosen = signal('');
  readonly planning = signal<PlanningReview | null>(null);
  readonly handoff = signal<Handoff | null>(null);

  readonly planners = computed(() => this.choices().filter((item) => item.target === 'planning' && item.profile_key));
  readonly writers = computed(() => this.choices().filter((item) => item.target === 'synthesize' && item.model));
  /** Only a plan that arrived with every instruction and limit can be started from here. */
  readonly complete = computed<WorkflowView | null>(() => {
    const plan = this.plan();
    if (!plan || plan.laptop_only) return null;
    return plan.steps.every((step) => step.limits && step.depends_on) ? (plan as WorkflowView) : null;
  });
  readonly proposal = computed<Proposal | null>(() => {
    const step = this.handoff();
    if (step?.action !== 'code' || !step.agent_id || !step.workspace_id) return null;
    return {
      agent_id: step.agent_id, workspace_id: step.workspace_id, target_paths: step.files,
      verification_profile: step.verification_profile, requested_spend_cap_micro_usd: step.max_cost_micro_usd || 50_000,
    };
  });

  constructor() {
    // What was shown for an older state of the plan must be reviewed again.
    effect(() => {
      const plan = this.plan();
      untracked(() => {
        this.editing.set(false);
        this.planning.set(null);
        this.handoff.set(null);
        this.choices.set([]);
        if (plan && ['preview', 'clarify'].includes(plan.status)) void this.loadChoices(plan);
      });
    });
    effect((onCleanup) => {
      if (!this.planning() && !this.editing()) return;
      onCleanup(untracked(() => this.work.layer(() => this.dismiss())));
    });
  }

  /** Closes the review of the planning request, or else the changes. Nothing is sent. */
  protected dismiss(): void {
    this.work.abandon();
    if (this.planning()) this.planning.set(null);
    else this.editing.set(false);
  }

  private async loadChoices(plan: Workflow): Promise<void> {
    const found = await this.work.read<{ items: Choice[] }>('workflows.recommendations', { identifier: plan.id });
    if (!found || this.plan() !== plan) return;
    // The laptop offers model planning only for some plans.
    this.choices.set(found.items.filter((item) => item.eligible && (item.target !== 'planning' || !!plan.planning)));
  }

  protected done(): void {
    const plan = this.plan();
    if (plan && !this.gone.destroyed) this.changed.emit(plan.id);
  }

  /** Whatever the answer was, the page then shows the state that the laptop reports. */
  private async act(operation: string, body: JsonObject, scan = false): Promise<void> {
    const params = { identifier: this.plan()!.id };
    await this.work.act(async (steps) => {
      await steps.send(operation, params, body, scan ? await steps.scan(operation, params, body) : undefined);
    });
    this.done();
  }

  async create(): Promise<void> {
    let made = '';
    await this.work.act(async (steps) => {
      const body = { conversation_id: this.chat(), objective: this.objective().trim(), mode: 'action' };
      made = (await steps.send<{ id: string }>('workflows.create', {}, body)).id;
    });
    if (made && !this.gone.destroyed) this.opened.emit(made);
  }

  advance({ revision }: { revision: number }): Promise<void> {
    return this.act('workflows.advance', { revision });
  }

  cancel(): Promise<void> {
    return this.act('workflows.cancel', {});
  }

  refresh(): Promise<void> {
    return this.act('workflows.refresh', {});
  }

  async next(): Promise<void> {
    const plan = this.plan()!;
    const step = await this.work.read<Handoff>('workflows.handoff', { identifier: plan.id });
    if (step && this.plan() === plan) this.handoff.set(step);
  }

  edit(plan: Workflow): void {
    this.texts.set(plan.steps.map((step) => (WITH_TEXT.has(step.action) ? (step.instruction ?? '') : null)));
    this.summaryModel.set('');
    this.editing.set(true);
  }

  write(index: number, text: string): void {
    this.texts.update((all) => all.map((old, at) => (at === index ? text : old)));
  }

  save(plan: Workflow): Promise<void> {
    const writer = this.summaryModel() ? this.writers()[Number(this.summaryModel())] : null;
    return this.act('workflows.edit', {
      revision: plan.revision,
      steps: plan.steps.map((step, index) => ({
        action: step.action, instruction: this.texts()[index] ?? '', depends_on: [...step.depends_on!],
      })),
      ...(writer ? { provider: writer.provider, model: writer.model } : {}),
    });
  }

  async reviewPlanning(plan: Workflow): Promise<void> {
    const profile_key = this.chosen();
    await this.work.act(async (steps) => {
      const chat = await steps.read<ConversationDetail>('chats.read', { conversation_id: plan.conversation_id, limit: 1 });
      const body = { revision: plan.revision, conversation_revision: chat.revision, profile_key };
      const shown = await steps.send<ChatConsentReview>('workflows.plan_review', { identifier: plan.id }, body);
      if (this.plan() === plan) this.planning.set({ body, shown });
    });
  }

  ask({ body, shown }: PlanningReview): Promise<void> {
    return this.act('workflows.plan', { ...body, confirmed: true, review_digest: shown.context_digest }, true);
  }

  async propose(asked: Proposal & { goal: string }): Promise<void> {
    let made = '';
    const params = { workflow_id: this.plan()!.id };
    await this.work.act(async (steps) => {
      made = (await steps.send<{ task_id: string }>(
        'coding.create', params, { ...asked, target_paths: [...asked.target_paths] })).task_id;
    });
    if (this.gone.destroyed) return;
    if (made) this.coding.emit(made);
    else this.done();
  }
}
