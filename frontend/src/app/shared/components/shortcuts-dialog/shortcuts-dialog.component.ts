import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject } from '@angular/core';
import { UiDialogRef } from '../../services/ui-dialog.service';
import { UiIconComponent } from '../ui-icon/ui-icon.component';

@Component({
  selector: 'ai-shortcuts-dialog',
  standalone: true,
  imports: [UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './shortcuts-dialog.component.html',
})
export class ShortcutsDialogComponent {
  protected readonly dialogRef = inject<UiDialogRef<void>>(UiDialogRef);
}
