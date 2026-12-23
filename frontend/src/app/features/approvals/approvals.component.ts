import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApprovalStatus, ApprovalView } from '../../core/api/api.models';
import { TasksStore } from '../../core/state/tasks.store';
import { formatShortSha, formatTimestamp } from '../../core/utils/format.util';
import {
  ApprovalDialogComponent,
  ApprovalDialogResult,
} from '../../shared/components/approval-dialog.component';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiEmptyStateComponent } from '../../shared/components/ui-empty-state.component';
import { UiIconComponent } from '../../shared/components/ui-icon.component';

import { WorkflowComponent } from '../../shared/components/workflow.component';

@Component({
  selector: 'ai-approvals',
  standalone: true,
  imports: [WorkflowComponent, FormsModule, UiBadgeComponent, UiEmptyStateComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <ai-workflow scope="approvals" />
      <section class="ai-card">
        <header class="ai-card__header">
          <div>
            <h2 class="ai-card__title"><ai-icon name="shield" /> Single-Use Approvals Queue</h2>
            <p class="ai-card__subtitle">
              Every high-impact action requires explicit approval bound to exact arguments, version, expiry, and SHA-256 fingerprint.
            </p>
          </div>
          <div class="ai-row">
            <select
              class="ai-select ai-w-auto"
              aria-label="Filter approvals by status"
              [ngModel]="tasks.approvalFilter()"
              (ngModelChange)="tasks.setApprovalFilter($event)"
            >
              <option value="PENDING">Pending</option>
              <option value="">All statuses</option>
              <option value="APPROVED">Approved</option>
              <option value="REJECTED">Rejected</option>
              <option value="CONSUMED">Consumed</option>
              <option value="EXPIRED">Expired</option>
              <option value="REVOKED">Revoked</option>
            </select>
            <button type="button" class="ai-btn ai-btn--sm" (click)="tasks.loadApprovals()">
              <ai-icon name="refresh" /> Refresh
            </button>
          </div>
        </header>

        @if (tasks.approvals().length > 0) {
          <div class="ai-table-wrap">
            <table class="ai-table">
              <thead>
                <tr>
                  <th>Tool</th>
                  <th>Risk</th>
                  <th>Status</th>
                  <th>Fingerprint</th>
                  <th>Expires</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                @for (item of tasks.approvals(); track item.approval_id) {
                  <tr>
                    <td class="ai-mono">{{ item.tool_id }} v{{ item.tool_version }}</td>
                    <td>
                      <ai-badge [variant]="item.risk === 'R3' ? 'danger' : 'warning'">
                        {{ item.risk }}
                      </ai-badge>
                    </td>
                    <td>
                      <ai-badge [variant]="statusVariant(item.status)">{{ item.status }}</ai-badge>
                    </td>
                    <td class="ai-mono ai-hint">{{ shortSha(item.fingerprint) }}</td>
                    <td class="ai-mono ai-hint">{{ formatTime(item.expires_at) }}</td>
                    <td>
                      @if (item.status === 'PENDING') {
                        <button type="button" class="ai-btn ai-btn--primary ai-btn--sm" (click)="review(item)">
                          Review
                        </button>
                      } @else {
                        <span class="ai-hint">—</span>
                      }
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        } @else {
          <ai-empty-state
            icon="shield"
            title="No approvals match this filter"
            description="Pending single-use approval requests for R2/R3 operations will appear here."
          />
        }
      </section>
    </div>
  `,
})
export class ApprovalsComponent implements OnInit {
  protected readonly tasks = inject(TasksStore);
  private readonly dialog = inject(UiDialogService);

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
