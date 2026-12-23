import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { DatePipe } from '@angular/common';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { ApiClientService } from '../../core/api/api-client.service';
import { ApiError } from '../../core/api/api.models';
import {
  WORKFLOWS as base,
  Workflow,
  WorkflowEdit,
  WorkflowRecommendation,
  canContinue,
  isChatOnly,
  reviewedStep,
  stepLabel,
  waitingRoute,
  workflowPath,
} from '../../core/api/workflows';
import { ConversationStore } from '../../core/state/conversation.store';
import { SystemStore } from '../../core/state/system.store';
import { formatMicroUsd } from '../../core/utils/format.util';
import { isSafeHttpsUrl } from '../../core/utils/markdown.util';
import { UiDialogService } from '../services/ui-dialog.service';
import { ConfirmDialogData, UiConfirmDialogComponent } from './ui-confirm-dialog.component';
import { WorkflowEditorComponent } from './workflow-editor.component';
import { WorkflowReviewComponent } from './workflow-review.component';
import { firstValueFrom } from 'rxjs';

const RUNNING = 'Running reviewed steps…';
const PLANNING = 'Waiting for the selected model…';

@Component({
  selector: 'ai-workflow',
  imports: [DatePipe, RouterLink, WorkflowEditorComponent, WorkflowReviewComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (error()) { <p role="alert" class="ai-alert ai-alert--danger">{{ error() }}</p> }
    @if (busy()) { <p class="ai-hint" role="status">{{ busy() }}</p> }
    @if (selected(); as plan) {
      <section id="ai-plan" class="ai-card" aria-label="Workflow plan">
        <header class="ai-between">
          <h3 class="ai-card__title">Workflow · {{ plan.intent.replaceAll('_', ' ') }}</h3>
          <strong id="ai-plan-state" role="status">{{ plan.status }}</strong>
        </header>
        @if (plans().length > 1 || scope() !== 'chat') {
          <select class="ai-select" id="ai-plan-history" aria-label="Workflow history"
            [disabled]="!!busy()" [value]="plan.id" (change)="choose($event)">
            @for (item of plans(); track item.id) {
              <option [value]="item.id">{{ item.status }} · {{ item.objective.slice(0, 70) }}</option>
            }
          </select>
        }
        <p class="ai-plan-text">{{ plan.objective }}</p>
        <div class="ai-hint ai-row">
          <span>{{ plan.provider || 'Local coordination' }} {{ plan.model }}</span>
          <span>{{ done(plan) }} of {{ plan.steps.length }} steps completed</span>
          @if (plan.workspace_id) { <span>Workspace · {{ plan.workspace_id }}</span> }
          <span>Workflow budget ceiling · {{ plan.cost_cap_micro_usd === null ? 'Review before dispatch' : usd(plan.cost_cap_micro_usd) }}</span>
          <span>Updated {{ plan.updated_at | date:'short' }}</span>
          <span>Elapsed {{ duration(plan) }}s</span>
        </div>
        <ol class="ai-plan-list">
          @for (step of plan.steps; track $index) {
            <li>
              <div class="ai-between"><strong>{{ label(step.action) }}</strong><span>{{ step.status }}</span></div>
              @if (step.purpose) { <p>{{ step.purpose }}</p> }
              @if (step.instruction && step.instruction !== plan.objective) { <p class="ai-plan-text">“{{ step.instruction }}”</p> }
              <p class="ai-hint">{{ step.permission }} · {{ step.verification }}</p>
              <p class="ai-hint">
                @if (step.depends_on.length) { After step {{ after(step.depends_on) }} · }
                @if (step.limits.max_requests) { Up to {{ step.limits.max_requests }} {{ step.limits.max_requests === 1 ? 'request' : 'requests' }} · }
                @if (step.limits.max_credits) { {{ step.limits.max_credits }} free credit · }
                Cost at most {{ usd(step.limits.max_cost_micro_usd) }} · {{ step.limits.timeout_seconds }} s limit
                @if (step.settled_micro_usd) { · Settled {{ usd(step.settled_micro_usd) }} }
              </p>
              @if (step.result) { <p class="ai-plan-text">{{ step.result }}</p> }
              @if (step.evidence.length) {
                <details>
                  <summary class="ai-hint">{{ step.evidence.length }} verified {{ step.evidence.length === 1 ? 'source' : 'sources' }}</summary>
                  <ul class="ai-plan-sources">
                    @for (item of step.evidence; track item.citation_id) {
                      <li>
                        @if (safe(item.url)) {
                          <a [href]="item.url" target="_blank" rel="noopener noreferrer">{{ item.url }}</a>
                        } @else { {{ item.origin }} }
                        lines {{ item.start_line }}–{{ item.end_line }}
                        <span class="ai-mono">{{ item.content_sha256.slice(0, 12) }}</span>
                      </li>
                    }
                  </ul>
                </details>
              }
            </li>
          }
        </ol>
        @if (plan.reason) { <p role="status" id="ai-plan-reason">{{ plan.reason }}</p> }
        @if (plan.planning; as planning) {
          @if (planning.detail) {
            <p class="ai-hint" id="ai-planning-state">Model plan {{ planning.state }} · {{ planning.detail }}
              @if (planning.settled_micro_usd) { Settled {{ usd(planning.settled_micro_usd) }}. }</p>
          }
        }
        @if (plan.candidates.length) {
          <div class="ai-plan-block" role="group" aria-label="Matching workflows">
            @for (item of plan.candidates; track item.id) {
              <button type="button" class="ai-btn" data-candidate [disabled]="!!busy() || system.stopActive()"
                (click)="request(plan.objective, item.id)">{{ item.status }} · {{ item.objective.slice(0, 90) }}</button>
            }
          </div>
        }
        @if (editing()) {
          <ai-workflow-editor [plan]="plan" (saved)="save($event)" (closed)="editing.set(false)" />
        }
        @if (scope() === 'chat' && (reviewing(plan) || hasTask(plan))) {
          <ai-workflow-review [plan]="plan" (changed)="refresh()" (updated)="show($event)" />
        }
        @if (advice().length && ['preview', 'clarify'].includes(plan.status)) {
          <details class="ai-plan-block" id="ai-plan-advice">
            <summary>Models and specialists · recommendations with reasons</summary>
            <ul class="ai-plan-sources">
              @for (item of advice(); track item.target + item.provider + item.profile_key) {
                <li>
                  <strong>{{ item.label }}</strong> for {{ item.target === 'planning' ? 'planning' : label(item.target) }} ·
                  {{ item.recommended ? 'recommended' : item.eligible ? 'available' : 'unavailable' }} ·
                  {{ item.kind === 'specialist' ? 'specialist agent' : item.kind.replaceAll('_', ' ') }}.
                  {{ item.reasons.join(' ') }}
                </li>
              }
            </ul>
          </details>
        }
        @if (scope() === 'chat' && canPlan(plan)) {
          <div class="ai-plan-block" id="ai-plan-model-review">
            <label class="ai-field">
              <span class="ai-label">Optional: ask a model to propose better steps</span>
              <select class="ai-select" id="ai-planner-select" [disabled]="!!busy()" (change)="planner.set(selectValue($event))">
                <option value="" [selected]="!planner()">Choose a model…</option>
                @for (item of planners(); track item.profile_key) {
                  <option [value]="item.profile_key" [disabled]="!item.eligible" [selected]="item.profile_key === planner()">
                    {{ item.label }}{{ item.recommended ? ' · recommended' : item.eligible ? '' : ' · unavailable' }}
                  </option>
                }
              </select>
            </label>
            @if (chosenPlanner(); as item) { <p class="ai-hint">{{ item.reasons.join(' ') }}</p> }
            <div><button type="button" class="ai-btn" id="ai-planner-review"
              [disabled]="!chosenPlanner()?.eligible || !!busy() || conversations.busy() || system.stopActive()"
              (click)="propose()">Review planning request</button></div>
          </div>
        }
        <div class="ai-row">
          @if (plan.status === 'preview' && !chatOnly(plan) && !editing()) {
            <button type="button" id="ai-plan-start" class="ai-btn ai-btn--primary"
              [disabled]="!!busy() || system.stopActive()" (click)="act('advance')">Start reviewed steps</button>
          }
          @if (editable(plan) && !editing()) {
            <button type="button" id="ai-plan-edit" class="ai-btn" [disabled]="!!busy()" (click)="editing.set(true)">Edit steps</button>
          }
          @if (scope() === 'chat' && resumable(plan)) {
            <button type="button" id="ai-plan-continue" class="ai-btn ai-btn--primary" [disabled]="!!busy() || system.stopActive()"
              (click)="request('Continue the previous task.', plan.id)">Continue as a new plan</button>
          }
          @if (route(plan); as path) {
            <a id="ai-plan-open" class="ai-btn" [class.ai-btn--primary]="scope() !== 'chat'" [routerLink]="path"
              [queryParams]="{workflow: plan.id}">{{ scope() === 'chat' ? 'Open in' : 'Review in' }} {{ path === '/coding' ? 'Coding' : 'Research' }}</a>
          }
          @if (['preview', 'running', 'waiting', 'clarify'].includes(plan.status)) {
            <button type="button" id="ai-plan-cancel" class="ai-btn ai-btn--danger-outline"
              [disabled]="!!busy() && busy() !== running && busy() !== planning" (click)="act('cancel')">
              {{ plan.status === 'preview' ? 'Reject plan' : 'Cancel workflow' }}
            </button>
          }
          @if (scope() === 'chat') {
            <button type="button" class="ai-btn" [disabled]="!!busy() || conversations.busy()"
              (click)="conversations.setDraft(plan.objective)">Edit as new request</button>
            <a routerLink="/tasks" [queryParams]="{workflow: plan.id}" class="ai-btn">Task details</a>
            <label class="ai-row ai-hint">
              <input type="checkbox" [checked]="linked()" (change)="linked.set(!linked())" />
              Reference this workflow in my next request
            </label>
          }
          <button id="ai-plan-refresh" type="button" class="ai-btn" [disabled]="!!busy()" (click)="refresh()">Refresh</button>
        </div>
      </section>
    }
  `,
})
export class WorkflowComponent {
  private readonly initial = inject(ActivatedRoute, { optional: true })?.snapshot.queryParamMap.get('workflow');
  readonly linked = signal(false);
  readonly scope = input<'chat' | 'tasks' | 'approvals'>('tasks');
  readonly conversations = inject(ConversationStore);
  readonly system = inject(SystemStore);
  private readonly api = inject(ApiClientService);
  private readonly destroy = inject(DestroyRef);
  readonly plans = signal<Workflow[]>([]);
  readonly selected = signal<Workflow | null>(null);
  readonly error = signal('');
  readonly busy = signal('');
  readonly route = waitingRoute;
  readonly chatOnly = isChatOnly;
  readonly usd = formatMicroUsd;
  readonly label = stepLabel;
  readonly safe = isSafeHttpsUrl;
  readonly reviewing = reviewedStep;
  readonly resumable = canContinue;
  readonly running = RUNNING;
  readonly planning = PLANNING;
  readonly editing = signal(false);
  readonly advice = signal<WorkflowRecommendation[]>([]);
  readonly planners = computed(() => this.advice().filter(a => a.target === 'planning' && a.kind !== 'fixture'));
  readonly planner = signal('');
  readonly chosenPlanner = computed(() => this.planners().find(p => p.profile_key === this.planner()) ?? null);
  private readonly dialogs = inject(UiDialogService);
  private ticket = 0;
  private pending?: { key: string; id: string };
  private readonly conversation = computed(() => this.scope() === 'chat' ? this.conversations.activeId() : null);

  constructor() {
    effect(() => {
      const id = this.conversation();
      const scope = this.scope();
      const ticket = ++this.ticket;
      this.linked.set(false);
      this.plans.set([]);
      this.selected.set(null);
      this.busy.set('');
      this.error.set('');
      if (!id && scope === 'chat') return;
      const url = id ? base + '?conversation_id=' + encodeURIComponent(id) : base;
      void this.api.request<Workflow[]>(url).then(items => {
        if (ticket !== this.ticket) return;
        const visible = items.filter(p => !isChatOnly(p) && (scope !== 'approvals' || p.status === 'waiting'));
        this.plans.set(visible);
        this.selected.set(visible.find(p => p.id === this.initial) ?? visible[0] ?? null);
      }).catch(() => {
        if (ticket === this.ticket) this.error.set('Unable to load workflow history.');
      });
    });
    // Advice is read once per plan revision. It never changes the selected destination.
    const advised = computed(() => {
      const plan = this.selected();
      return this.scope() === 'chat' && plan && ['preview', 'clarify'].includes(plan.status) && !isChatOnly(plan)
        ? plan.id + '#' + plan.revision : '';
    });
    effect(() => {
      const key = advised();
      this.advice.set([]);
      this.planner.set('');
      this.editing.set(false);
      if (!key) return;
      void this.api.request<WorkflowRecommendation[]>(workflowPath(key.split('#')[0], 'recommendations'))
        .then(items => { if (key === advised() && Array.isArray(items)) this.advice.set(items); })
        .catch(() => undefined);
    });
    // Emergency Stop ends open workflows on the server. Show the recorded result at once.
    effect(() => {
      if (!this.system.stopActive()) return;
      untracked(() => {
        if (['preview', 'running', 'waiting'].includes(this.selected()?.status ?? '')) void this.refresh();
      });
    });
    effect(onCleanup => {
      const plan = this.selected();
      if (plan?.status !== 'running' || this.busy() || this.error()) return;
      const timer = setTimeout(() => void this.refresh(), 4000);
      onCleanup(() => clearTimeout(timer));
    });
    this.destroy.onDestroy(() => ++this.ticket);
  }

  duration(plan: Workflow): number {
    return Math.max(0, (Date.parse(plan.updated_at) - Date.parse(plan.created_at)) / 1000);
  }

  choose(event: Event): void {
    const id = (event.target as HTMLSelectElement).value;
    this.linked.set(false);
    this.selected.set(this.plans().find(p => p.id === id) ?? null);
    this.error.set('');
  }

  done(plan: Workflow): number {
    return plan.steps.filter(s => s.status === 'completed').length;
  }

  after(parents: number[]): string {
    return parents.map(p => p + 1).join(', ');
  }

  hasTask(plan: Workflow): boolean {
    return plan.steps.some(s => s.action === 'code' && !!s.reference);
  }

  editable(plan: Workflow): boolean {
    return ['preview', 'clarify'].includes(plan.status) && plan.planning?.state !== 'running' &&
      plan.steps.every(s => plan.allowed.includes(s.action) &&
        ['health', 'tasks', 'retrieve', 'research', 'synthesize', 'code'].includes(s.action));
  }

  canPlan(plan: Workflow): boolean {
    return ['preview', 'clarify'].includes(plan.status) && !!plan.planning && plan.planning.state !== 'running' &&
      !this.editing() && this.planners().length > 0;
  }

  selectValue(event: Event): string {
    return (event.target as HTMLSelectElement).value;
  }

  show(plan: Workflow): void {
    this.plans.update(items => [plan, ...items.filter(item => item.id !== plan.id)].slice(0, 30));
    this.selected.set(plan);
  }

  async preview(): Promise<void> {
    if (this.busy() || this.system.stopActive()) return;
    const chat = this.conversations;
    const objective = chat.draft().trim();
    const id = chat.activeId();
    if (!id || !objective) return;
    const model = chat.selectedModel();
    const selection = JSON.stringify([chat.mode(), chat.includeHistory(), this.linked(), this.selected()?.id]);

    const ticket = ++this.ticket;
    const key = JSON.stringify([id, objective, model?.profile_key, chat.mode(),
      chat.includeHistory(), this.linked() ? this.selected()?.id : null]);
    if (this.pending?.key !== key) this.pending = { key, id: crypto.randomUUID() };
    const requestId = this.pending.id;
    const discardOwnPreview = async (plan: Workflow) => {
      if (plan.id === requestId && plan.status === 'preview' && !isChatOnly(plan)) {
        await this.api.request(workflowPath(plan.id, 'cancel'), { method: 'POST', body: {} });
      }
    };
    this.busy.set('Preparing local plan…');
    this.error.set('');
    try {
      const plan = await this.api.request<Workflow>(base, {
        method: 'POST',
        body: {
          previous_id: this.linked() ? this.selected()?.id : undefined,
          request_id: requestId, conversation_id: id, objective,
          mode: chat.mode() === 'action' ? 'action' : 'auto',
          provider: model?.provider ?? (this.system.mockMode() ? 'mock' : undefined),
          model: model?.model ?? (this.system.mockMode() ? 'fixture' : undefined),
        },
      });
      if (ticket !== this.ticket || chat.activeId() !== id) {
        await discardOwnPreview(plan);
        return;
      }
      if (chat.draft().trim() !== objective || chat.selectedModel()?.profile_key !== model?.profile_key ||
          JSON.stringify([chat.mode(), chat.includeHistory(), this.linked(), this.selected()?.id]) !== selection) {
        await discardOwnPreview(plan);
        this.error.set('The request changed. Review your selections and submit again.');
        return;
      }
      this.pending = undefined;
      const explicitReference = this.linked();
      this.linked.set(false);
      if (explicitReference && isChatOnly(plan)) {
        this.error.set('This follow-up could not be linked. Specify the task and requested action.');
        return;
      }
      if (isChatOnly(plan)) {
        if (chat.canSend()) await chat.sendMessage(undefined, false, true);
        else this.error.set(chat.admissionReason());
        return;
      }
      this.show(plan);
      chat.setDraft('');
      requestAnimationFrame(() => document.getElementById('ai-plan')?.scrollIntoView({ block: 'nearest' }));
    } catch (err) {
      if (ticket === this.ticket) this.error.set(err instanceof ApiError ? err.message : 'Plan unavailable. Check Tasks before retrying.');
    } finally {
      if (ticket === this.ticket) this.busy.set('');
    }
  }

  async refresh(): Promise<void> {
    await this.act('refresh');
  }

  /** Continue or disambiguate earlier work. The result is a fresh proposal, not a resumed run. */
  async request(objective: string, previous: string): Promise<void> {
    const id = this.conversations.activeId();
    if (this.busy() || this.system.stopActive() || !id) return;
    const model = this.conversations.selectedModel();
    await this.run('Preparing local plan…', () => this.api.request<Workflow>(base, {
      method: 'POST',
      body: {
        request_id: crypto.randomUUID(), conversation_id: id, objective, previous_id: previous,
        mode: 'action', provider: model?.provider, model: model?.model,
      },
    }));
  }

  async save(edit: WorkflowEdit): Promise<void> {
    const plan = this.selected();
    if (!plan || this.busy()) return;
    await this.run('Checking edited steps…', () => this.api.request<Workflow>(workflowPath(plan.id, 'edit'),
      { method: 'POST', body: edit }));
  }

  /** One exact review, then one request. The reply is only a proposal until it passes every check. */
  async propose(): Promise<void> {
    const plan = this.selected();
    const profile = this.planner();
    if (!plan || !profile || this.busy() || this.system.stopActive()) return;
    this.busy.set('Preparing planning review…');
    this.error.set('');
    const ticket = ++this.ticket;
    let body: Record<string, unknown>;
    try {
      const chat = await this.conversations.refreshActive(plan.conversation_id);
      if (!chat) throw new Error();
      body = { revision: plan.revision, conversation_revision: chat.revision, profile_key: profile };
      const review = await this.api.request<{
        provider: string; model: string; context_digest: string; max_reservation_micro_usd: number;
        messages: { role: string; text: string }[];
      }>(workflowPath(plan.id, 'planning/review'), { method: 'POST', body });
      if (ticket !== this.ticket) return;
      const local = review.max_reservation_micro_usd === 0;
      const confirmed = await firstValueFrom(this.dialogs.open<boolean, ConfirmDialogData>(UiConfirmDialogComponent, {
        data: {
          title: 'Review planning request', confirmLabel: 'Confirm & Send', cancelLabel: 'Cancel',
          message: `Send to ${review.provider} / ${review.model}. This message only. ` + (local
            ? 'It runs on this computer at no charge. '
            : `Maximum reservation ${formatMicroUsd(review.max_reservation_micro_usd)}. One request, no retry. `) +
            'The reply is checked and shown as a proposal. It cannot start any step.',
          context: review.messages,
        },
      }).closed);
      if (ticket !== this.ticket) return;
      if (!confirmed || this.system.stopActive()) {
        this.busy.set('');
        return;
      }
      body = { ...body, confirmed: true, review_digest: review.context_digest };
    } catch (err) {
      if (ticket === this.ticket) {
        this.busy.set('');
        this.error.set(err instanceof ApiError ? err.message : 'The planning request could not be prepared.');
      }
      return;
    }
    await this.run(PLANNING, () => this.api.request<Workflow>(workflowPath(plan.id, 'planning'), { method: 'POST', body }), true);
    void this.conversations.refreshActive(plan.conversation_id).catch(() => null);
    void this.system.refreshStatus();
  }

  private async run(label: string, work: () => Promise<Workflow>, reload = false): Promise<void> {
    const ticket = ++this.ticket;
    const plan = this.selected();
    this.busy.set(label);
    this.error.set('');
    try {
      const next = await work();
      if (ticket === this.ticket) this.show(next);
    } catch (err) {
      if (ticket !== this.ticket) return;
      this.error.set(err instanceof ApiError ? err.message : 'The request did not complete. Check the workflow before retrying.');
      if (reload && plan) {
        const saved = await this.api.request<Workflow>(workflowPath(plan.id)).catch(() => null);
        if (saved && ticket === this.ticket) this.show(saved);
      }
    } finally {
      if (ticket === this.ticket) this.busy.set('');
    }
  }

  async act(action: 'advance' | 'cancel' | 'refresh'): Promise<void> {
    const plan = this.selected();
    if (!plan || (action === 'advance' && this.system.stopActive())) return;
    const ticket = ++this.ticket;
    this.error.set('');
    this.busy.set(action === 'advance' ? RUNNING : action === 'cancel' ? 'Requesting cancellation…' : '');
    try {
      const url = workflowPath(plan.id);
      const next = action === 'refresh' ? await this.api.request<Workflow>(url)
        : await this.api.request<Workflow>(url + '/' + action, {
          method: 'POST', body: action === 'advance' ? { revision: plan.revision } : {},
        });
      if (ticket !== this.ticket || this.selected()?.id !== plan.id) return;
      this.show(next);
      if (action === 'advance' && next.conversation_id === this.conversations.activeId()) {
        await this.conversations.refreshActive(next.conversation_id);
      }
    } catch (err) {
      if (ticket === this.ticket) this.error.set(err instanceof ApiError ? err.message : 'Check workflow status before retrying.');
    } finally {
      if (ticket === this.ticket) this.busy.set('');
    }
  }
}
