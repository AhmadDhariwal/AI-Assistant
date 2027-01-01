import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';
import { VoiceState } from './voice.models';

const TEXT: Record<VoiceState, readonly [string, BadgeVariant]> = {
  off: ['Voice is off', 'neutral'],
  listening: ['Listening', 'danger'],
  hearing: ['Hearing you', 'danger'],
  recognising: ['Turning speech into text', 'info'],
  confirming: ['Check the text below', 'warning'],
  replying: ['Waiting for the reply', 'info'],
  speaking: ['Speaking the reply', 'info'],
  interrupted: ['Stopping speech', 'info'],
  paused: ['Paused', 'neutral'],
  failed: ['Voice stopped because of a problem', 'blocked'],
};

const NOT_LISTENING: readonly [string, BadgeVariant] = ['Not listening yet. Please wait', 'neutral'];

/** Says in words, not only in colour, what voice does and whether the microphone is open. */
@Component({
  selector: 'ai-voice-state',
  standalone: true,
  imports: [UiBadgeComponent, UiIconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-row">
      <span class="ai-row" role="status">
        <ai-icon name="mic" />
        <ai-badge [variant]="shown()[1]">
          {{ microphoneOpen() ? 'Microphone on' : 'Microphone off' }}
        </ai-badge>
        <strong>{{ shown()[0] }}</strong>
      </span>
      @if (state() !== 'off') {
        <span class="ai-hint">Ends by itself in {{ left() }}</span>
      }
      @if (restNotSpoken()) {
        <span class="ai-hint">The rest of the reply is only on the screen.</span>
      }
    </div>
  `,
})
export class VoiceStateComponent {
  readonly state = input.required<VoiceState>();
  /** Must come from the desktop agent, never from the pressed button. */
  readonly microphoneOpen = input.required<boolean>();
  readonly secondsLeft = input(0);
  readonly restNotSpoken = input(false);
  /** Words spoken while the next recording is being prepared are lost, so this is not hidden. */
  protected readonly shown = computed(() =>
    this.state() === 'listening' && !this.microphoneOpen() ? NOT_LISTENING : TEXT[this.state()],
  );
  protected readonly left = computed(() => {
    const seconds = Math.max(0, Math.ceil(this.secondsLeft()));
    return seconds < 60 ? `${seconds} s` : `${Math.ceil(seconds / 60)} min`;
  });
}
