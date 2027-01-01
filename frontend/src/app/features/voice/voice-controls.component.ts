import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { VoiceAction, VoiceState } from './voice.models';

const LABELS: Record<VoiceAction, string> = {
  start: 'Start listening',
  finish: 'Finish',
  pause: 'Pause',
  resume: 'Resume listening',
  interrupt: 'Interrupt and speak',
  stop_speaking: 'Stop speaking',
  turn_off: 'Turn voice off',
};

const ACTIONS: Record<VoiceState, readonly VoiceAction[]> = {
  off: ['start'],
  listening: ['pause', 'turn_off'],
  hearing: ['finish', 'pause', 'turn_off'],
  recognising: ['pause', 'turn_off'],
  confirming: ['turn_off'],
  replying: ['pause', 'turn_off'],
  speaking: ['interrupt', 'stop_speaking', 'pause', 'turn_off'],
  interrupted: ['turn_off'],
  paused: ['resume', 'turn_off'],
  failed: ['start', 'turn_off'],
};

/** Buttons only. Every action needs a press, and nothing is repeated by itself. */
@Component({
  selector: 'ai-voice-controls',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-row" role="group" aria-label="Voice controls">
      @for (action of actions(); track action) {
        <button
          type="button"
          class="ai-btn ai-btn--sm"
          [class.ai-btn--primary]="$first"
          [attr.data-action]="action"
          [disabled]="blocked(action)"
          (click)="act.emit(action)"
        >
          {{ labels[action] }}
        </button>
      }
      @if (!available()) {
        <span class="ai-hint">Voice is unavailable.</span>
      }
    </div>
  `,
})
export class VoiceControlsComponent {
  readonly state = input.required<VoiceState>();
  readonly available = input(false);
  /** Emergency Stop is active, or the last audio job has not ended. */
  readonly startBlocked = input(false);
  readonly canInterrupt = input(false);
  readonly act = output<VoiceAction>();
  protected readonly labels = LABELS;
  protected readonly actions = computed(() =>
    ACTIONS[this.state()].filter((action) => action !== 'interrupt' || this.canInterrupt()),
  );

  /** Stopping is never blocked. */
  protected blocked(action: VoiceAction): boolean {
    return (action === 'start' || action === 'resume') && (!this.available() || this.startBlocked());
  }
}
