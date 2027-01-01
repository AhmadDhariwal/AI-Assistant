import { Component, input, linkedSignal, output } from '@angular/core';
import { formatMicroUsd } from '../safe-text';

export interface Proposal {
  workspace_id: string;
  agent_id: string;
  target_paths: readonly string[];
  verification_profile: 'unittest' | 'pytest' | 'none';
  requested_spend_cap_micro_usd: number;
}

@Component({
  selector: 'ph-coding-proposal',
  standalone: true,
  template: `
    <section class="ph-card">
      <h2 class="ph-title">Propose coding work</h2>
      <p>{{ proposal().agent_id }} · {{ workspace() }} · {{ proposal().verification_profile }}</p>
      <p>Spending limit {{ money(proposal().requested_spend_cap_micro_usd) }}
        ({{ proposal().requested_spend_cap_micro_usd }} micro-USD)</p>
      <ul class="ph-list">
        @for (file of proposal().target_paths; track $index) { <li>{{ file }}</li> }
      </ul>
      <label>Goal
        <textarea class="ai-input ph-textarea" #text [value]="goal()" maxlength="2000"
          (input)="goal.set(text.value)"></textarea>
      </label>
      <p class="ph-subtitle">Creating a proposal runs no code. Execution needs separate approval.</p>
      <button type="button" class="ai-btn" [disabled]="busy() || !goal().trim() ||
        !proposal().target_paths.length || !workspace()" (click)="submit()">Create proposal</button>
    </section>
  `,
})
export class CodingProposalComponent {
  readonly proposal = input.required<Proposal>();
  readonly workspace = input.required<string>();
  readonly busy = input(false);
  /** The words of a reviewed plan, if there are any. */
  readonly suggested = input('');
  readonly goal = linkedSignal(() => this.suggested());
  readonly propose = output<Proposal & {goal: string}>();
  readonly money = formatMicroUsd;
  submit(): void {
    this.propose.emit({...this.proposal(), goal: this.goal()});
  }
}
