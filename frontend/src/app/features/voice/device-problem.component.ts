import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { DeviceProblem } from './voice.models';

const HELP: Record<DeviceProblem, string> = {
  removed: 'The microphone was removed. Connect the same one again.',
  changed: 'The microphone has changed. It must be set up again before voice can be used.',
  busy: 'Another program is using the microphone. Close it and try again.',
  stalled: 'The microphone sends no sound. Check it and try again.',
  muted: 'The microphone is muted or broken. It gives no sound at all.',
  unavailable: 'The microphone cannot be used at the moment.',
};

/** Explains a microphone problem. It offers no other microphone and never retries by itself. */
@Component({
  selector: 'ai-device-problem',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (problem(); as current) {
      <div class="ai-alert ai-alert--warning" role="alert">
        <div class="ai-field ai-flex-1">
          <strong>{{ help() }}</strong>
          <span class="ai-hint">Voice is stopped. No other microphone is used.</span>
        </div>
        @if (current !== 'changed') {
          <button
            type="button"
            class="ai-btn ai-btn--sm"
            [disabled]="current === 'removed' || retryBlocked()"
            (click)="retry.emit()"
          >
            Try again
          </button>
        }
      </div>
    }
  `,
})
export class DeviceProblemComponent {
  readonly problem = input.required<DeviceProblem | null>();
  readonly retryBlocked = input(false);
  readonly retry = output<void>();
  protected readonly help = computed(() => {
    const problem = this.problem();
    return problem ? HELP[problem] : '';
  });
}
