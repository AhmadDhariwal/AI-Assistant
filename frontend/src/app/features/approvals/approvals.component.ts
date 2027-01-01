import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, computed, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApprovalStatus, ApprovalView } from '../../core/api/api.models';
import { TasksStore } from '../../core/state/tasks.store';
import { formatShortSha, formatTimestamp } from '../../core/utils/format.util';
import {
  ApprovalDialogComponent,
  ApprovalDialogResult,
} from '../../shared/components/approval-dialog/approval-dialog.component';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiEmptyStateComponent } from '../../shared/components/ui-empty-state/ui-empty-state.component';
import { UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';
import { UiModuleInfoComponent } from '../../shared/components/ui-module-info/ui-module-info.component';

import { WorkflowComponent } from '../../shared/components/workflow/workflow.component';

@Component({
  selector: 'ai-approvals',
  standalone: true,
  imports: [WorkflowComponent, FormsModule, UiBadgeComponent, UiEmptyStateComponent, UiIconComponent, UiModuleInfoComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './approvals.component.html',
})
export class ApprovalsComponent implements OnInit {
  protected readonly tasks = inject(TasksStore);
  private readonly dialog = inject(UiDialogService);
  protected readonly pendingCount = computed(() => this.tasks.approvals().filter((a) => a.status === 'PENDING').length);
  protected readonly approvedCount = computed(() =>
    this.tasks.approvals().filter((a) => a.status === 'APPROVED' || a.status === 'CONSUMED').length,
  );
  protected readonly rejectedCount = computed(() =>
    this.tasks.approvals().filter((a) => a.status === 'REJECTED' || a.status === 'REVOKED').length,
  );

  ngOnInit(): void {
    void this.tasks.loadApprovals();
  }

  protected review(approval: ApprovalView): void {
    const ref = this.dialog.open<ApprovalDialogResult, ApprovalView>(ApprovalDialogComponent, {
      data: approval,
    });
    ref.closed.subscribe((result) => {
      if (result) {
        void this.tasks.decideApproval(approval, result.decision, result.reason);
      }
    });
  }

  protected statusVariant(status: ApprovalStatus): BadgeVariant {
    if (status === 'APPROVED' || status === 'CONSUMED') return 'success';
    if (status === 'PENDING') return 'warning';
    if (status === 'REJECTED' || status === 'REVOKED') return 'danger';
    return 'neutral';
  }

  protected shortSha(v: string): string {
    return formatShortSha(v, 14);
  }

  protected formatTime(iso: string): string {
    return formatTimestamp(iso);
  }
}
