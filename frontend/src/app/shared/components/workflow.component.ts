import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, input, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { ApiClientService } from '../../core/api/api-client.service';
import { ApiError } from '../../core/api/api.models';
import { Workflow, isChatOnly, waitingRoute } from '../../core/api/workflows';
import { ConversationStore } from '../../core/state/conversation.store';
import { SystemStore } from '../../core/state/system.store';
import { formatMicroUsd } from '../../core/utils/format.util';

const base = '/api/v1/workflows';

@Component({
  selector: 'ai-workflow',
  imports: [DatePipe, RouterLink],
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
          @if (plan.workspace_id) { <span>Workspace · {{ plan.workspace_id }}</span> }
          <span>Workflow budget ceiling · {{ plan.cost_cap_micro_usd === null ? 'Review before dispatch' : usd(plan.cost_cap_micro_usd) }}</span>
          <span>Updated {{ plan.updated_at | date:'short' }}</span>
          <span>Elapsed {{ duration(plan) }}s</span>
        </div>
        <ol class="ai-plan-list">
          @for (step of plan.steps; track $index) {
            <li>
              <div class="ai-between"><strong>{{ step.action }}</strong><span>{{ step.status }}</span></div>
              <p class="ai-hint">{{ step.permission }} · {{ step.verification }}</p>
              @if (step.result) { <p class="ai-plan-text">{{ step.result }}</p> }
              @if (step.reference) { <small class="ai-mono">{{ step.reference }}</small> }
            </li>
          }
        </ol>
        @if (plan.reason) { <p role="status">{{ plan.reason }}</p> }
        <div class="ai-row">
          @if (plan.status === 'preview' && !chatOnly(plan)) {
            <button type="button" id="ai-plan-start" class="ai-btn ai-btn--primary"
              [disabled]="!!busy() || system.stopActive()" (click)="act('advance')">Start reviewed steps</button>
          }
          @if (route(plan); as path) {
            <a id="ai-plan-open" class="ai-btn ai-btn--primary" [routerLink]="path"
              [queryParams]="{workflow: plan.id}">Review {{ path.slice(1) }} scope</a>
          }
          @if (['preview', 'running', 'waiting'].includes(plan.status)) {
            <button type="button" id="ai-plan-cancel" class="ai-btn ai-btn--danger-outline"
              [disabled]="!!busy() && busy() !== 'Running reviewed steps…'" (click)="act('cancel')">
              {{ plan.status === 'preview' ? 'Reject plan' : 'Cancel workflow' }}
            </button>
          }
          @if (scope() === 'chat' && plan.status === 'preview' && plan.planning_prompt) {
            <button type="button" class="ai-btn" [disabled]="!!busy() || conversations.busy() || !!conversations.draft()"
              (click)="draftSuggestion(plan.planning_prompt)">Draft model review · no history</button>
            <button type="button" class="ai-btn" [disabled]="!!busy() || conversations.busy() || system.stopActive()"
              (click)="act('suggestion')">Validate latest reply</button>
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

  private show(plan: Workflow): void {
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
        await this.api.request(base + '/' + plan.id + '/cancel', { method: 'POST', body: {} });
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

  draftSuggestion(prompt: string): void {
    this.conversations.setMode('conversation');
    this.conversations.setIncludeHistory(false);
    this.conversations.setDraft(prompt);
  }

  async act(action: 'advance' | 'cancel' | 'refresh' | 'suggestion'): Promise<void> {
    const plan = this.selected();
    if (!plan || (action === 'advance' && this.system.stopActive())) return;
    const ticket = ++this.ticket;
    this.error.set('');
    this.busy.set(action === 'advance' ? 'Running reviewed steps…' : action === 'cancel' ?
      'Requesting cancellation…' : action === 'suggestion' ? 'Checking suggested steps…' : '');
    try {
      const url = base + '/' + encodeURIComponent(plan.id);
      const next = action === 'refresh' ? await this.api.request<Workflow>(url)
        : await this.api.request<Workflow>(url + '/' + action, { method: 'POST', body: {} });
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
