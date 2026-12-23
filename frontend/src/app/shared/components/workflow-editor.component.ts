import { ChangeDetectionStrategy, Component, computed, inject, input, linkedSignal, output } from '@angular/core';
import { Workflow, WorkflowCapability, WorkflowEdit, stepLabel } from '../../core/api/workflows';
import { SystemStore } from '../../core/state/system.store';

interface Draft {
  action: WorkflowCapability;
  instruction: string;
  depends_on: number[];
}

const LIMIT: Partial<Record<WorkflowCapability, number>> = { retrieve: 512, research: 256, synthesize: 512, code: 1200 };
const EVIDENCE = ['retrieve', 'research', 'synthesize'];

/** Edits a plan that has not started. The server validates the result with the same plan rules. */
@Component({
  selector: 'ai-workflow-editor',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <form class="ai-plan-block" id="ai-plan-editor" (submit)="$event.preventDefault(); submit()">
      @for (step of steps(); track $index; let i = $index) {
        <fieldset class="ai-field">
          <legend class="ai-between">
            <strong>{{ i + 1 }}. {{ label(step.action) }}</strong>
          </legend>
          @if (limit(step.action); as max) {
            <label class="ai-sr-only" [attr.for]="'ai-plan-step-' + i">Instruction for step {{ i + 1 }}</label>
            <textarea class="ai-textarea" rows="2" [id]="'ai-plan-step-' + i" [attr.maxlength]="max"
              [value]="step.instruction" (input)="write(i, $event)"></textarea>
          }
          @for (source of sources(i); track source) {
            <label class="ai-checkbox-row ai-text-xs">
              <input type="checkbox" [checked]="step.depends_on.includes(source)" (change)="depend(i, source)" />
              <span>Uses step {{ source + 1 }} · {{ label(steps()[source].action) }}</span>
            </label>
          }
          <div>
            <button type="button" class="ai-btn ai-btn--sm" [disabled]="steps().length === 1"
              [attr.aria-label]="'Remove step ' + (i + 1)" (click)="remove(i)">Remove step</button>
          </div>
        </fieldset>
      }
      <div class="ai-row">
        @for (action of addable(); track action) {
          <button type="button" class="ai-btn ai-btn--sm" (click)="add(action)">Add: {{ label(action) }}</button>
        }
      </div>
      @if (usesModel() && system.availableModels().length) {
        <label class="ai-field">
          <span class="ai-label">Model for the cited summary</span>
          <select class="ai-select" id="ai-plan-model" (change)="choose($event)">
            <option value="" [selected]="!profile()">Choose a model…</option>
            @for (model of system.availableModels(); track model.profile_key) {
              <option [value]="model.profile_key" [selected]="model.profile_key === profile()">
                {{ model.label }} ({{ model.isCloud ? 'Cloud' : 'Local' }})
              </option>
            }
          </select>
        </label>
      }
      <div class="ai-row">
        <button type="submit" id="ai-plan-save" class="ai-btn ai-btn--primary" [disabled]="!valid()">Save plan</button>
        <button type="button" class="ai-btn" (click)="closed.emit()">Discard edits</button>
      </div>
    </form>
  `,
})
export class WorkflowEditorComponent {
  readonly plan = input.required<Workflow>();
  readonly saved = output<WorkflowEdit>();
  readonly closed = output<void>();
  protected readonly system = inject(SystemStore);
  protected readonly label = stepLabel;

  readonly steps = linkedSignal<Draft[]>(() => this.plan().steps.map(s => ({
    action: s.action as WorkflowCapability, instruction: s.instruction, depends_on: [...s.depends_on],
  })));
  protected readonly profile = linkedSignal(() => this.system.availableModels()
    .find(m => m.provider === this.plan().provider && m.model === this.plan().model)?.profile_key ?? '');
  protected readonly usesModel = computed(() => this.steps().some(s => s.action === 'synthesize'));
  protected readonly addable = computed(() => {
    const used = this.steps().map(s => s.action);
    if (used.length >= 6) return [];
    return (['retrieve', 'research', 'synthesize', 'code'] as const)
      .filter(a => this.plan().allowed.includes(a) && !used.includes(a))
      .filter(a => a !== 'synthesize' || used.some(u => u === 'retrieve' || u === 'research'));
  });
  protected readonly valid = computed(() => this.steps().every(s => !LIMIT[s.action] || s.instruction.trim()));

  protected limit(action: WorkflowCapability): number | undefined {
    return LIMIT[action];
  }

  protected sources(index: number): number[] {
    const action = this.steps()[index].action;
    if (action !== 'synthesize' && action !== 'code') return [];
    return this.steps().slice(0, index).flatMap((s, i) => EVIDENCE.includes(s.action) ? [i] : []);
  }

  protected write(index: number, event: Event): void {
    const instruction = (event.target as HTMLTextAreaElement).value;
    this.steps.update(items => items.map((s, i) => i === index ? { ...s, instruction } : s));
  }

  protected depend(index: number, source: number): void {
    this.steps.update(items => items.map((s, i) => i !== index ? s : {
      ...s, depends_on: s.depends_on.includes(source)
        ? s.depends_on.filter(d => d !== source) : [...s.depends_on, source].sort(),
    }));
  }

  remove(index: number): void {
    this.steps.update(items => items.filter((_, i) => i !== index).map(s => ({
      ...s, depends_on: s.depends_on.filter(d => d !== index).map(d => d > index ? d - 1 : d),
    })));
  }

  add(action: WorkflowCapability): void {
    this.steps.update(items => {
      // Evidence comes before its consumers and the coding step stays last.
      const order = ['health', 'tasks', 'retrieve', 'research', 'synthesize', 'code'];
      const at = items.filter(s => order.indexOf(s.action) <= order.indexOf(action)).length;
      const shifted = items.map(s => ({ ...s, depends_on: s.depends_on.map(d => d >= at ? d + 1 : d) }));
      const parents = action === 'synthesize' || action === 'code'
        ? shifted.slice(0, at).flatMap((s, i) => EVIDENCE.includes(s.action) ? [i] : []) : [];
      const next = [...shifted.slice(0, at), { action, instruction: '', depends_on: parents }, ...shifted.slice(at)];
      return next.map((s, i) => i > at && EVIDENCE.includes(action) && (s.action === 'synthesize' || s.action === 'code')
        ? { ...s, depends_on: [...new Set([...s.depends_on, at])].sort() } : s);
    });
  }

  protected choose(event: Event): void {
    this.profile.set((event.target as HTMLSelectElement).value);
  }

  protected submit(): void {
    if (!this.valid()) return;
    const model = this.system.availableModels().find(m => m.profile_key === this.profile());
    this.saved.emit({
      revision: this.plan().revision,
      steps: this.steps().map(s => ({ ...s, instruction: s.instruction.trim() })),
      ...(this.usesModel() && model ? { provider: model.provider, model: model.model } : {}),
    });
  }
}
