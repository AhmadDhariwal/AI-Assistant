import { Component, input, output, signal } from '@angular/core';

@Component({
  selector: 'ph-task-start',
  standalone: true,
  template: `
    <section class="ph-card">
      <label for="task-instruction" class="ph-title">Start an offline task</label>
      <textarea id="task-instruction" class="ai-input ph-textarea" #instruction
        [disabled]="busy()" [value]="draft()" (input)="draft.set(instruction.value)"
        placeholder="Describe what to check"></textarea>
      <button type="button" class="ai-btn ai-btn--primary" [disabled]="busy() || !draft().trim()"
        (click)="start.emit({instruction: draft(), routing_profile: 'offline'})">Start task</button>
    </section>
  `,
})
export class TaskStartComponent {
  readonly busy = input(false);
  readonly draft = signal('');
  readonly start = output<{instruction: string; routing_profile: 'offline'}>();
}
