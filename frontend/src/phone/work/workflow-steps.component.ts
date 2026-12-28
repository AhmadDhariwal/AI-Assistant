import { Component, input, output } from '@angular/core';
import { formatMicroUsd } from '../safe-text';

export interface WorkflowView {
  id: string;
  revision: number;
  status: string;
  objective: string;
  steps: ReadonlyArray<{action: string; permission: string; verification: string; status: string;
    result?: string; instruction?: string; limits: {max_cost_micro_usd: number}}>;
}

@Component({
  selector: 'ph-workflow-steps',
  standalone: true,
  styles: ':host { display:block; min-width:0; overflow-wrap:anywhere }',
  template: `
    <section class="ph-card">
      <h2 class="ph-title">{{ plan().objective }}</h2>
      <p>{{ plan().status }} · Revision {{ plan().revision }}</p>
      <ol class="ph-list">
        @for (step of plan().steps; track $index) {
          <li class="ph-item">
            <h3 class="ph-item__title">{{ step.action }} · {{ step.status }}</h3>
            <p>{{ step.instruction }}</p>
            <p>{{ step.permission }} · Limit {{ money(step.limits.max_cost_micro_usd) }}</p>
            <p>{{ step.verification }}</p><p>{{ step.result }}</p>
          </li>
        }
      </ol>
      <div class="ph-row">
        @if (plan().status === 'preview') {
          <button class="ai-btn" type="button" (click)="advance.emit({id: plan().id,
            revision: plan().revision})">Start reviewed plan</button>
        }
        @if (plan().status === 'waiting') {
          <button class="ai-btn" type="button" (click)="handoff.emit(plan().id)">Review next step</button>
        }
        @if (['preview','waiting','running'].includes(plan().status)) {
          <button class="ai-btn" type="button" (click)="cancel.emit(plan().id)">Cancel plan</button>
        }
      </div>
    </section>
  `,
})
export class WorkflowStepsComponent {
  readonly plan = input.required<WorkflowView>();
  readonly advance = output<{id: string; revision: number}>();
  readonly handoff = output<string>();
  readonly cancel = output<string>();
  readonly money = formatMicroUsd;
}
