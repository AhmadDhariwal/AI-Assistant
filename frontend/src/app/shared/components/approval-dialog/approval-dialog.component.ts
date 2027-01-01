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

const FILE_CHANGES = [
  'computer_create_folder', 'computer_move', 'computer_rename', 'computer_copy', 'computer_undo',
];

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
  /** A change of the owner's files, or a message, in plain words. The complete arguments stay visible below. */
  protected readonly change = computed(() => {
    const args = this.approval.reviewed_args as Record<string, unknown>;
    if (this.approval.tool_id === 'computer_whatsapp') {
      return [
        { label: 'What', value: args['operation'] },
        { label: 'Person', value: args['person'] },
        { label: 'Number', value: args['number'] },
        { label: 'Text', value: args['text'] },
      ];
    }
    if (!FILE_CHANGES.includes(this.approval.tool_id)) return null;
    const inside = args['kind'] === 'folder' ? `${args['entries']} files and folders inside, ` : '';
    return [
      { label: 'What', value: args['operation'] },
      { label: 'From', value: args['source'] },
      { label: 'To', value: args['target'] },
      { label: 'Size', value: args['kind'] && `${inside}${args['bytes']} bytes, changed ${args['modified']}` },
      { label: 'Identity', value: args['item_identity'] },
      { label: 'Identity of the target folder', value: args['target_folder_identity'] },
    ].filter((row) => row.value !== undefined);
  });
  protected readonly expiresText = computed(() => formatTimestamp(this.approval.expires_at));
}
