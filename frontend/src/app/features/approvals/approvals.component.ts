import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, computed, inject } from '@angular/core';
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
import { UiModuleInfoComponent } from '../../shared/components/ui-module-info.component';

import { WorkflowComponent } from '../../shared/components/workflow.component';

@Component({
  selector: 'ai-approvals',
  standalone: true,
  imports: [WorkflowComponent, FormsModule, UiBadgeComponent, UiEmptyStateComponent, UiIconComponent, UiModuleInfoComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <header class="ai-page-head">
        <div class="ai-page-head__text">
          <span class="ai-page-head__eyebrow">Governance</span>
          <h2 class="ai-page-head__title">Approvals Queue</h2>
          <p class="ai-page-head__lede">Explicit, single-use owner authorization bound to exact arguments, expiry, and SHA-256 fingerprint.</p>
        </div>
      </header>

      <ai-module-info
        icon="shield"
        title="How single-use R2/R3 approval binding works"
        description="High-impact actions pause until you inspect the exact arguments and approve or reject them."
        [bullets]="[
          'Every approval is cryptographically bound to the tool version, reviewed arguments, and SHA-256 fingerprint.',
          'Approvals are strictly single-use and expire automatically if unconsumed.',
          'Arguments shown in the review modal are untrusted data — verify paths and scope before approving.',
          'Emergency Stop immediately halts dispatch even if prior approvals exist.'
        ]"
      />

      <div class="ai-kpi-grid" aria-label="Approval metrics">
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--warning" aria-hidden="true"><ai-icon name="shield" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Pending</span>
            <span class="ai-kpi-card__value">{{ pendingCount() }}</span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well" aria-hidden="true"><ai-icon name="check" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Approved / Used</span>
            <span class="ai-kpi-card__value">{{ approvedCount() }}</span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--danger" aria-hidden="true"><ai-icon name="x" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Rejected / Revoked</span>
            <span class="ai-kpi-card__value">{{ rejectedCount() }}</span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--neutral" aria-hidden="true"><ai-icon name="file" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Shown Records</span>
            <span class="ai-kpi-card__value">{{ tasks.approvals().length }}</span>
          </div>
        </div>
      </div>

      <ai-workflow scope="approvals" />
      <section class="ai-card ai-card--sectioned">
        <header class="ai-card__header">
          <div class="ai-card__title-group">
            <span class="ai-icon-well" aria-hidden="true"><ai-icon name="shield" /></span>
            <div>
              <h3 class="ai-card__title">Single-Use Approvals Queue</h3>
              <p class="ai-card__subtitle">
                Every high-impact action requires explicit approval bound to exact arguments, version, expiry, and SHA-256 fingerprint.
              </p>
            </div>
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
        <div class="ai-card__body">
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
        </div>
      </section>
    </div>
  `,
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
