import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject } from '@angular/core';
import { ToastStore } from '../../../core/state/toast.store';
import { UiIconComponent } from '../ui-icon/ui-icon.component';

@Component({
  selector: 'ai-toast-container',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ui-toast-container.component.html',
})
export class UiToastContainerComponent {
  protected readonly toasts = inject(ToastStore);
}

