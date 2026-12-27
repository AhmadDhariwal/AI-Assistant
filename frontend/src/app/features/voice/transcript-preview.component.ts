import { ChangeDetectionStrategy, Component, computed, input, linkedSignal, output } from '@angular/core';

/** Shows what was understood. The owner can correct it, and only a press sends it. */
@Component({
  selector: 'ai-transcript-preview',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-field">
      <label class="ai-label" [attr.for]="fieldId()">This is what I understood</label>
      <textarea
        class="ai-textarea"
        rows="3"
        maxlength="4000"
        [id]="fieldId()"
        [value]="edited()"
        [disabled]="busy()"
        (input)="change($event)"
      ></textarea>
      @if (cut()) {
        <strong role="alert">The recording was cut at its time limit. The end may be missing.</strong>
      }
      @if (looksLikeCommand()) {
        <span class="ai-hint">This is sent as ordinary text. Spoken commands are not carried out.</span>
      }
      @if (paid()) {
        <span class="ai-hint">This model costs money. You see the price before anything is sent.</span>
      }
      <div class="ai-row">
        <button
          type="button"
          class="ai-btn ai-btn--sm ai-btn--primary"
          data-action="confirm"
          [disabled]="busy() || !edited().trim()"
          (click)="confirm.emit(edited().trim())"
        >
          {{ paid() ? 'Review the price' : 'Send' }}
        </button>
        <button
          type="button"
          class="ai-btn ai-btn--sm"
          data-action="discard"
          [disabled]="busy()"
          (click)="discard.emit()"
        >
          Delete
        </button>
      </div>
    </div>
  `,
})
export class TranscriptPreviewComponent {
  readonly transcript = input.required<string>();
  /** An unknown price counts as paid. */
  readonly paid = input(true);
  readonly busy = input(false);
  readonly cut = input(false);
  readonly fieldId = input('ai-voice-transcript');
  readonly confirm = output<string>();
  readonly discard = output<void>();
  protected readonly edited = linkedSignal(() => this.transcript());
  protected readonly looksLikeCommand = computed(() => this.edited().trimStart().startsWith('/'));

  protected change(event: Event): void {
    this.edited.set((event.target as HTMLTextAreaElement).value);
  }
}
