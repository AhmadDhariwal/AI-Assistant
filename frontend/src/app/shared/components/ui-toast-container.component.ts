import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject } from '@angular/core';
import { ToastStore } from '../../core/state/toast.store';
import { UiIconComponent } from './ui-icon.component';

@Component({
  selector: 'ai-toast-container',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-toast-stack" role="region" aria-label="Notifications" aria-live="polite">
      @for (item of toasts.items(); track item.id) {
        <div [class]="'ai-toast ai-toast--' + item.level" role="status">
          <span>{{ item.message }}</span>
          <button
            type="button"
            class="ai-btn ai-btn--ghost ai-btn--sm ai-btn--icon"
            aria-label="Dismiss notification"
            (click)="toasts.dismiss(item.id)"
          >
            <ai-icon name="x" />
          </button>
        </div>
      }
    </div>
  `,
})
export class UiToastContainerComponent {
  protected readonly toasts = inject(ToastStore);
}

