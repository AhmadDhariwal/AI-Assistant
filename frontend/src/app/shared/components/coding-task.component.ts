import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, inject } from '@angular/core';
import { CodingStore } from '../../core/state/coding.store';
import { formatMicroUsd, formatShortSha, parseUnifiedDiff } from '../../core/utils/format.util';
import { BadgeVariant, UiBadgeComponent } from './ui-badge.component';
import { UiIconComponent } from './ui-icon.component';

export function taskBadgeVariant(status: string): BadgeVariant {
  if (status === 'applied' || status === 'ready_for_review') return 'success';
  if (status === 'running' || status === 'awaiting_execution_approval') return 'info';
  if (status === 'rolled_back' || status === 'rejected' || status === 'cancelled') return 'warning';
  return 'danger';
}

/** Execution approval, recorded progress, verification and patch decisions for the active task. */
@Component({
  selector: 'ai-coding-task',
  imports: [UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- Active Coding Task Review & Execution Controls -->
    @if (coding.activeTask(); as task) {
      <section class="ai-card" id="ai-coding-active-task" aria-label="Active coding task">
        <header class="ai-card__header">
          <div>
            <h3 class="ai-card__title">
              <ai-icon name="code" /> {{ task.workspace_name }} — {{ title(task.goal) }}
            </h3>
            <p class="ai-card__subtitle ai-mono">
              Task {{ shortSha(task.task_id, 12) }} · {{ task.display_name }} · targets: {{ task.target_paths.join(', ') }}
            </p>
            @if (title(task.goal) !== task.goal) {
              <details>
                <summary class="ai-hint">Full goal sent to the specialist</summary>
                <p class="ai-plan-text ai-text-xs">{{ task.goal }}</p>
              </details>
            }
          </div>
          <div class="ai-row">
            @if (task.simulated_provider) {
              <ai-badge variant="simulated">SIMULATED PROVIDER</ai-badge>
            }
            <ai-badge [variant]="taskBadgeVariant(task.status)">
              {{ task.status.toUpperCase() }}
            </ai-badge>
            @if (task.status === 'running' || task.status === 'awaiting_execution_approval') {
              <button
                id="ai-coding-cancel-btn"
                type="button"
                class="ai-btn ai-btn--sm ai-btn--danger-outline"
                [disabled]="coding.acting()"
                (click)="coding.cancelActiveTask()"
              >
                <ai-icon name="stop" /> Cancel
              </button>
            }
          </div>
        </header>

        @if (task.error_message) {
          <div class="ai-alert ai-alert--danger" role="alert">
            <ai-icon name="alert" />
            <span><strong>{{ task.error_code || 'ERROR' }}:</strong> {{ task.error_message }}</span>
          </div>
        }

        <!-- Stage 3: Single-use R3 execution approval -->
        @if (task.status === 'awaiting_execution_approval' && task.execution_approval.status === 'PENDING') {
          <div class="ai-source-card" id="ai-coding-exec-approval-card">
            <div class="ai-between">
              <strong>Stage 3 · Single-Use R3 Execution Approval</strong>
              <ai-badge variant="warning">APPROVAL REQUIRED</ai-badge>
            </div>
            <div class="ai-kv-grid">
              <div class="ai-kv">
                <span class="ai-kv__k">Model</span>
                <span class="ai-kv__v ai-mono">{{ task.execution_approval.summary['model'] || 'gpt-6-luna' }}</span>
              </div>
              <div class="ai-kv">
                <span class="ai-kv__k">Spend cap</span>
                <span class="ai-kv__v ai-mono">{{ fmtUsd(task.spend_cap_micro_usd) }}</span>
              </div>
              <div class="ai-kv">
                <span class="ai-kv__k">Max requests / deadline</span>
                <span class="ai-kv__v ai-mono">{{ task.execution_approval.summary['max_requests'] }} requests / {{ task.execution_approval.summary['timeout_seconds'] }}s / 0 retries</span>
              </div>
              <div class="ai-kv">
                <span class="ai-kv__k">Input tokens for the run</span>
                <span class="ai-kv__v ai-mono">{{ fmtCount(task.execution_approval.summary['max_actual_input_tokens']) }} used / {{ fmtCount(task.execution_approval.summary['max_admitted_input_tokens']) }} with estimates</span>
              </div>
              <div class="ai-kv">
                <span class="ai-kv__k">Output tokens for the run</span>
                <span class="ai-kv__v ai-mono">{{ fmtCount(task.execution_approval.summary['max_total_output_tokens']) }}</span>
              </div>
              <div class="ai-kv">
                <span class="ai-kv__k">Approval fingerprint</span>
                <span class="ai-kv__v ai-mono">{{ shortSha(task.execution_approval.fingerprint, 16) }}</span>
              </div>
            </div>
            <div class="ai-row">
              <button
                id="ai-coding-approve-exec-btn"
                type="button"
                class="ai-btn ai-btn--sm ai-btn--primary"
                [disabled]="coding.acting()"
                (click)="coding.decideExecution('approve')"
              >
                <ai-icon name="check" /> Approve &amp; Run Isolated Codex
              </button>
              <button
                id="ai-coding-reject-exec-btn"
                type="button"
                class="ai-btn ai-btn--sm ai-btn--danger-outline"
                [disabled]="coding.acting()"
                (click)="coding.decideExecution('reject')"
              >
                Reject
              </button>
            </div>
          </div>
        }

        <!-- Stage 4: Live SSE execution timeline -->
        @if (task.events.length > 0) {
          <div class="ai-field">
            <div class="ai-between">
              <span class="ai-label">Execution timeline</span>
              @if (coding.streaming()) {
                <ai-badge variant="info">STREAMING</ai-badge>
              }
            </div>
            <div class="ai-timeline">
              @for (ev of task.events; track $index) {
                <div class="ai-timeline__step">
                  <span
                    class="ai-timeline__dot"
                    [class.ai-timeline__dot--done]="ev.stage === 'ready_for_review' || ev.stage === 'patch_applied' || ev.stage === 'patch_rolled_back'"
                    [class.ai-timeline__dot--error]="ev.stage === 'failed' || ev.stage === 'timed_out' || ev.stage === 'cancelled'"
                    [class.ai-timeline__dot--active]="ev.stage === 'codex_started' || ev.stage === 'running_tests'"
                  ></span>
                  <div class="ai-row ai-gap-sm">
                    <strong class="ai-mono ai-strong-xs">{{ ev.stage }}</strong>
                    <span class="ai-hint">{{ ev.message }}</span>
                  </div>
                </div>
              }
            </div>
          </div>
        }

        <!-- Stage 5 & 6: Diff review, verification & telemetry -->
        @if (task.proposed_changes.length > 0 || task.verification) {
          <section class="ai-coding-workbench" aria-label="Coding task diff and verification">
            <div class="ai-card">
              <h4 class="ai-card__title ai-text-card-sm"><ai-icon name="folder" /> Changed Files</h4>
              <div class="ai-file-tree" role="list">
                @for (ch of task.proposed_changes; track ch.path) {
                  <button
                    type="button"
                    role="listitem"
                    class="ai-file-tree__item"
                    [class.is-active]="coding.selectedChange()?.path === ch.path"
                    (click)="coding.selectChange(ch.path)"
                  >
                    <span class="ai-row ai-gap-sm"><ai-icon name="file" /> {{ ch.path }}</span>
                    <ai-badge [variant]="ch.kind === 'modify' ? 'warning' : ch.kind === 'add' ? 'success' : 'danger'">
                      {{ ch.kind }}
                    </ai-badge>
                  </button>
                } @empty {
                  <p class="ai-hint">No file changes produced.</p>
                }
              </div>
              @if (task.telemetry; as tel) {
                <div class="ai-field ai-pt-divider">
                  <span class="ai-label">Execution Telemetry</span>
                  <span class="ai-hint ai-mono">Exit: {{ tel.exit_code }} · Quiesced: {{ tel.process_tree_quiesced }}</span>
                  <span class="ai-hint ai-mono">Duration: {{ tel.duration_ms }} ms</span>
                  <span class="ai-hint ai-mono">Requests: {{ tel.requests_forwarded }} · Denied: {{ tel.requests_denied }}</span>
                  <span class="ai-hint ai-mono">Incomplete: {{ tel.incomplete_responses }} · Uncertain: {{ tel.uncertain_holds }}</span>
                  <span class="ai-hint ai-mono">Tokens: {{ tel.input_tokens }} in ({{ tel.cached_input_tokens }} cached) / {{ tel.output_tokens }} out</span>
                  <span class="ai-hint ai-mono">Settled: {{ fmtUsd(tel.settled_micro_usd) }}</span>
                </div>
              }
            </div>

            <div class="ai-card">
              @if (coding.selectedChange(); as ch) {
                <header class="ai-card__header">
                  <div class="ai-row">
                    <strong class="ai-mono">{{ ch.path }}</strong>
                    <ai-badge variant="warning">Untrusted Diff</ai-badge>
                  </div>
                  <span class="ai-hint ai-mono">
                    {{ ch.before_sha256 ? shortSha(ch.before_sha256, 10) : '∅' }} → {{ ch.after_sha256 ? shortSha(ch.after_sha256, 10) : '∅' }}
                  </span>
                </header>
                <div class="ai-diff" role="region" aria-label="Verified unified diff viewer">
                  @for (line of activeDiffLines(); track $index) {
                    <div
                      class="ai-diff__line"
                      [class.ai-diff__line--add]="line.kind === 'add'"
                      [class.ai-diff__line--del]="line.kind === 'del'"
                      [class.ai-diff__line--hunk]="line.kind === 'hunk'"
                    >
                      <span class="ai-diff__num">{{ line.oldNum }}</span>
                      <span class="ai-diff__num">{{ line.newNum }}</span>
                      <span class="ai-diff__sign">{{ line.sign }}</span>
                      <span>{{ line.text }}</span>
                    </div>
                  }
                </div>
              } @else {
                <p class="ai-hint">No unified diff available.</p>
              }
              @if (task.summary) {
                <p class="ai-hint ai-pt-divider">Agent summary (untrusted): {{ task.summary }}</p>
              }
            </div>

            <div class="ai-card">
              @if (task.verification; as ver) {
                <header class="ai-card__header">
                  <h4 class="ai-card__title ai-text-card-sm"><ai-icon name="shield" /> Verification</h4>
                  <ai-badge [variant]="ver.passed ? 'success' : 'danger'">
                    {{ ver.passed ? 'PASSED' : 'FAILED' }}
                  </ai-badge>
                </header>
                @for (chk of ver.checks; track chk.label) {
                  <div class="ai-source-card ai-p-card-sm">
                    <div class="ai-between">
                      <strong class="ai-strong-xs">{{ chk.label }}</strong>
                      <ai-badge [variant]="chk.passed ? 'success' : 'danger'">
                        {{ chk.passed ? 'PASS' : 'FAIL' }}
                      </ai-badge>
                    </div>
                    <span class="ai-hint">{{ chk.detail }}</span>
                  </div>
                }
                @if (ver.test_output_excerpt) {
                  <pre class="ai-hint ai-mono ai-pt-divider">{{ ver.test_output_excerpt }}</pre>
                }
              }
            </div>
          </section>
        }

        <!-- Stage 7: Separate explicit patch application approval & rollback -->
        @if (task.status === 'ready_for_review' && task.apply_approval && task.apply_approval.status === 'PENDING') {
          <div class="ai-source-card" id="ai-coding-apply-approval-card">
            <div class="ai-between">
              <strong>Stage 7 · Explicit Patch Application Approval (R3)</strong>
              <ai-badge variant="warning">NO AUTO-APPLY</ai-badge>
            </div>
            <span class="ai-hint ai-mono">
              Patch digest: {{ task.patch_digest ? shortSha(task.patch_digest, 16) : '—' }}
              · Approval fingerprint: {{ shortSha(task.apply_approval.fingerprint, 16) }}
            </span>
            <p class="ai-hint">
              Applies the verified file changes to <strong>{{ task.workspace_name }}</strong> after re-checking original SHA-256 digests and creating a rollback backup. No Git commit or push occurs.
            </p>
            <div class="ai-row">
              <button
                id="ai-coding-apply-btn"
                type="button"
                class="ai-btn ai-btn--sm ai-btn--primary"
                [disabled]="coding.acting()"
                (click)="coding.applyPatch('apply')"
              >
                <ai-icon name="check" /> Approve &amp; Apply Patch
              </button>
              <button
                id="ai-coding-reject-patch-btn"
                type="button"
                class="ai-btn ai-btn--sm ai-btn--danger-outline"
                [disabled]="coding.acting()"
                (click)="coding.applyPatch('reject')"
              >
                Reject Patch
              </button>
            </div>
          </div>
        }

        @if (task.status === 'applied' && task.can_rollback) {
          <div class="ai-alert ai-alert--success" role="status">
            <ai-icon name="check" />
            <div class="ai-between">
              <span>Patch applied to <strong>{{ task.workspace_name }}</strong> (backup {{ task.backup_id ? shortSha(task.backup_id, 8) : '' }}).</span>
              <button
                id="ai-coding-rollback-btn"
                type="button"
                class="ai-btn ai-btn--sm ai-btn--danger-outline"
                [disabled]="coding.acting()"
                (click)="coding.rollbackPatch()"
              >
                Rollback Patch
              </button>
            </div>
          </div>
        }
      </section>
    }
  `,
})
export class CodingTaskComponent {
  protected readonly coding = inject(CodingStore);
  protected readonly taskBadgeVariant = taskBadgeVariant;
  protected readonly activeDiffLines = computed(() => {
    const ch = this.coding.selectedChange();
    return ch ? parseUnifiedDiff(ch.unified_diff) : [];
  });

  protected title(goal: string): string {
    return goal.split('\n', 1)[0];
  }

  protected shortSha(value: string, length: number): string {
    return formatShortSha(value, length);
  }

  protected fmtUsd(microUsd: number): string {
    return formatMicroUsd(microUsd, 4);
  }

  protected fmtCount(value: unknown): string {
    return typeof value === 'number' ? value.toLocaleString('en-US') : 'not stated';
  }
}
