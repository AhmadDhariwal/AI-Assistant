import { Component, input, output } from '@angular/core';
import { formatMicroUsd } from '../safe-text';

export interface Progress {
  task_id: string;
  status: string;
  settled_micro_usd?: number;
  steps?: ReadonlyArray<{tool_id: string; status: string}>;
  events?: ReadonlyArray<{stage: string; message: string}>;
}

@Component({
  selector: 'ph-work-progress',
  standalone: true,
  styles: ':host { display: block; min-width: 0; overflow-wrap: anywhere; }',
  template: `
    <section class="ph-card">
      <h2 class="ph-title">{{ coding() ? 'Coding progress' : 'Task progress' }}</h2>
      <p role="status">{{ task().status }}</p>
      @if (task().settled_micro_usd != null) {
        <p>Spent {{ money(task().settled_micro_usd ?? 0) }}</p>
      }
      <ol class="ph-list">
        @for (step of task().steps; track $index) {
          <li class="ph-item">{{ step.tool_id }} · {{ step.status }}</li>
        }
        @for (event of task().events; track $index) {
          <li class="ph-item"><strong>{{ event.stage }}</strong> {{ event.message }}</li>
        }
      </ol>
      @if (canCancel()) {
        <button type="button" class="ai-btn" (click)="cancel.emit(task().task_id)">Cancel task</button>
      }
    </section>
  `,
})
export class ProgressComponent {
  readonly task = input.required<Progress>();
  readonly coding = input(false);
  readonly canCancel = input(false);
  readonly cancel = output<string>();
  readonly money = formatMicroUsd;
}
