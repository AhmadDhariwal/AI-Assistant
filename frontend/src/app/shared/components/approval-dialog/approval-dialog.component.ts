import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApprovalView } from '../../../core/api/api.models';
import { formatTimestamp } from '../../../core/utils/format.util';
import { UI_DIALOG_DATA, UiDialogRef } from '../../services/ui-dialog.service';
import { UiBadgeComponent } from '../ui-badge/ui-badge.component';
import { UiIconComponent } from '../ui-icon/ui-icon.component';

export interface ApprovalDialogResult {
  decision: 'approve' | 'reject';
  reason: string;
}

@Component({
  selector: 'ai-approval-dialog',
  standalone: true,
  imports: [FormsModule, UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './approval-dialog.component.html',
})
export class ApprovalDialogComponent {
  protected readonly dialogRef = inject<UiDialogRef<ApprovalDialogResult>>(UiDialogRef);
  protected readonly approval = inject<ApprovalView>(UI_DIALOG_DATA);
  protected readonly reason = signal('');

  protected readonly formattedArgs = computed(() =>
    JSON.stringify(this.approval.reviewed_args, null, 2),
  );
  protected readonly expiresText = computed(() => formatTimestamp(this.approval.expires_at));
}
