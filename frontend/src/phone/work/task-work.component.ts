import { Component, DestroyRef, effect, inject, input, output, signal, untracked } from '@angular/core';
import { Page, TaskDetail } from '../models';
import { JsonObject } from '../signing';
import { ApprovalComponent, Decision, Review } from './approval.component';
import { ProgressComponent } from './progress.component';
import { TaskStartComponent } from './task-start.component';
import { WorkClient } from './work-client';

const ENDED = new Set(['SUCCEEDED', 'FAILED', 'CANCELLED', 'BLOCKED', 'CANCEL_REQUESTED', 'UNKNOWN_OUTCOME']);

/** Start, follow, decide, answer and cancel planner tasks. Reconciling stays on the laptop. */
@Component({
  selector: 'ph-task-work',
  standalone: true,
  imports: [ApprovalComponent, ProgressComponent, TaskStartComponent],
  template: `
    @if (task(); as item) {
      <ph-work-progress [task]="item" [canCancel]="!ended(item) && !work.busy()" (cancel)="cancel($event)" />
      @for (review of approvals(); track review.approval_id) {
        <ph-approval [item]="review" (decision)="decide($event)" />
      }
      @if (item.status === 'NEEDS_USER_INPUT' && item.input_question; as question) {
        <section class="ph-review">
          <h3 class="ai-card__title">The task has a question</h3>
          <p>{{ question.text }}</p>
          <label class="ai-label" for="ph-answer">Answer</label>
          <textarea id="ph-answer" class="ai-textarea ph-textarea" maxlength="4000" #text
            [value]="answer()" (input)="answer.set(text.value)"></textarea>
          <button type="button" class="ai-btn" [disabled]="work.busy() || !answer().trim()"
            (click)="resume(item, question.question_id)">Answer with fingerprint</button>
        </section>
      }
      @if (item.status === 'INTERRUPTED' || item.status === 'WAITING_BUDGET') {
        <button type="button" class="ai-btn" [disabled]="work.busy()" (click)="resume(item)">
          Continue with fingerprint</button>
      }
    } @else {
      <ph-task-start [busy]="work.busy()" (start)="start($event)" />
    }
  `,
})
export class TaskWorkComponent {
  protected readonly work = inject(WorkClient);
  private readonly gone = inject(DestroyRef);
  readonly task = input<TaskDetail | null>(null);
  readonly opened = output<string>();
  readonly changed = output<string>();
  readonly approvals = signal<Review[]>([]);
  readonly answer = signal('');

  constructor() {
    effect(() => {
      const task = this.task();
      untracked(() => void this.load(task));
    });
  }

  ended(task: TaskDetail): boolean {
    return ENDED.has(task.status);
  }

  /** A review is never kept beyond the state of the task that it was loaded for. */
  private async load(task: TaskDetail | null): Promise<void> {
    this.approvals.set([]);
    if (!task?.pending_approval_ids.length) return;
    const page = await this.work.read<Page<Review>>('approvals.list', {
      task_id: task.task_id, status: 'PENDING', limit: 20, offset: 0,
    });
    if (page && this.task() === task) this.approvals.set(page.items);
  }

  async start(body: { instruction: string; routing_profile: string }): Promise<void> {
    let made = '';
    await this.work.act(async (steps) => {
      made = (await steps.send<{ task_id: string }>('tasks.create', {}, body)).task_id;
    });
    if (made && !this.gone.destroyed) this.opened.emit(made);
  }

  async decide({ approval_id, ...body }: Decision): Promise<void> {
    const params = { approval_id };
    await this.act(body.task_id, 'approvals.decide', params, body, body.decision === 'approve');
  }

  async cancel(id: string): Promise<void> {
    await this.act(id, 'tasks.cancel', { task_id: id }, {});
  }

  async resume(task: TaskDetail, question?: string): Promise<void> {
    const body: JsonObject = question
      ? { action: 'answer', expected_version: task.version, question_id: question, answer: this.answer() }
      : { action: 'retry', expected_version: task.version };
    if (await this.act(task.task_id, 'tasks.resume', { task_id: task.task_id }, body, true)) this.answer.set('');
  }

  /** Whatever the answer was, the page then shows the state that the laptop reports. */
  private async act(id: string, operation: string, params: JsonObject, body: JsonObject, scan = false): Promise<boolean> {
    const worked = await this.work.act(async (steps) => {
      await steps.send(operation, params, body, scan ? await steps.scan(operation, params, body) : undefined);
    });
    if (!this.gone.destroyed) this.changed.emit(id);
    return worked;
  }
}
