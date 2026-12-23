import {
  ChangeDetectionStrategy,
  Component,
  OnDestroy,
  OnInit,
  ViewEncapsulation,
  computed,
  effect,
  inject,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { CodingStore } from '../../core/state/coding.store';
import { formatMicroUsd, formatShortSha, parseUnifiedDiff } from '../../core/utils/format.util';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiIconComponent } from '../../shared/components/ui-icon.component';

import { ActivatedRoute } from '@angular/router';
import { Workflow, waitingRoute } from '../../core/api/workflows';
import { ApiClientService } from '../../core/api/api-client.service';

@Component({
  selector: 'ai-coding',
  standalone: true,
  imports: [FormsModule, UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <header class="ai-page-head">
        <div class="ai-page-head__text">
          <span class="ai-page-head__eyebrow">Isolated Execution</span>
          <h2 class="ai-page-head__title">Coding-Agent Workspace</h2>
          <p class="ai-page-head__lede">Host specialist agent discovery, bounded R3 proposals, independent verification, and explicit patch review.</p>
        </div>
      </header>

      @if (workflow) {
        <p class="ai-hint" role="status">{{ handoff() }}</p>
      }
      <section class="ai-card ai-card--sectioned">
        <header class="ai-card__header">
          <div class="ai-card__title-group">
            <span class="ai-icon-well" aria-hidden="true"><ai-icon name="code" /></span>
            <div>
              <h3 class="ai-card__title">Specialist Coding Agents (ADR-0013)</h3>
              <p class="ai-card__subtitle">{{ coding.isolationSummary() }}</p>
            </div>
          </div>
          <div class="ai-row">
            <button type="button" class="ai-btn ai-btn--sm" (click)="coding.refresh()">
              <ai-icon name="refresh" /> Refresh discovery
            </button>
            <label class="ai-checkbox-row ai-items-center">
              <input
                id="ai-coding-fixture-toggle"
                type="checkbox"
                [checked]="coding.fixturePreviewEnabled()"
                (change)="togglePreview($event)"
              />
              <span>
                <ai-badge variant="simulated">Development Fixture Preview</ai-badge>
              </span>
            </label>
          </div>
        </header>
        <div class="ai-card__body">

        @if (coding.error(); as err) {
          <div class="ai-alert ai-alert--warning" role="alert">
            <ai-icon name="alert" />
            <span>{{ err }}</span>
          </div>
        }
        @if (coding.notice(); as msg) {
          <div class="ai-alert ai-alert--info" role="status">
            <ai-icon name="check" />
            <span>{{ msg }}</span>
          </div>
        }

        <div class="ai-agent-strip">
          @for (agent of coding.agents(); track agent.agent_id) {
            <article class="ai-source-card">
              <div class="ai-between">
                <strong>{{ agent.display_name }}</strong>
                <ai-badge [variant]="agentBadgeVariant(agent.capability_state)">
                  {{ agentStateLabel(agent.capability_state) }}
                </ai-badge>
              </div>
              <span class="ai-hint ai-mono">
                {{ agent.detected ? (agent.executable_name || 'detected') : 'Not installed on host' }}
                @if (agent.executable_sha256) {
                  · sha256:{{ shortSha(agent.executable_sha256, 10) }}
                }
              </span>
              <span class="ai-hint">
                Est. {{ agent.estimated_download_mb }} MB download / {{ agent.estimated_disk_mb }} MB disk
              </span>
              <p class="ai-hint">{{ agent.blocked_reason }}</p>
              <button
                type="button"
                class="ai-btn ai-btn--sm"
                [class.ai-btn--primary]="agent.execution_permitted"
                [disabled]="!agent.execution_permitted"
                (click)="selectEligibleAgent(agent.agent_id)"
              >
                <ai-icon [name]="agent.execution_permitted ? 'shield' : 'lock'" />
                {{ agent.execution_permitted ? 'Select for R3 task' : 'Execution blocked' }}
              </button>
            </article>
          } @empty {
            <p class="ai-hint">
              {{ coding.loading() ? 'Discovering host coding-agent CLIs…' : 'No coding-agent discovery data returned yet.' }}
            </p>
          }
        </div>

        @if (coding.attestation(); as att) {
          <div class="ai-telemetry-strip" aria-label="Runtime attestation status">
            <span>Attestation: {{ att.eligible ? 'ELIGIBLE' : 'BLOCKED' }}</span>
            <span>WFP: {{ att.wfp_verified ? 'VERIFIED' : 'UNVERIFIED' }}</span>
            @if (att.wfp_sublayer_weight !== null) {
              <span>Sublayer: {{ att.wfp_sublayer_weight }}</span>
            }
            <span>Filters: {{ att.wfp_filter_count }}</span>
            @if (att.wfp_policy_digest) {
              <span>Digest: {{ shortSha(att.wfp_policy_digest, 12) }}</span>
            }
            <span>Broker: {{ att.broker_endpoint }}</span>
            @if (att.blockers.length > 0) {
              <span>Blockers: {{ att.blockers.join(', ') }}</span>
            }
          </div>
        }
        </div>
      </section>

      @if (coding.activeStages().length > 0) {
        <section class="ai-card" aria-label="P3-04C execution workflow pipeline">
          <header class="ai-card__header">
            <div>
              <h3 class="ai-card__title"><ai-icon name="shield" /> P3-04C Execution Workflow Pipeline</h3>
              <p class="ai-card__subtitle">
                Every real execution and every patch apply requires a separate single-use R3 owner approval.
              </p>
            </div>
            <ai-badge [variant]="coding.realExecutionPermitted() ? 'success' : 'blocked'">
              {{ coding.realExecutionPermitted() ? 'Attested & Eligible' : 'Commissioning Required' }}
            </ai-badge>
          </header>
          <div class="ai-kv-grid">
            @for (stage of coding.activeStages(); track stage.stage_id; let idx = $index) {
              <div class="ai-kv">
                <div class="ai-between">
                  <span class="ai-kv__k">{{ idx + 1 }}. {{ stage.label }}</span>
                  <ai-badge [variant]="workflowBadgeVariant(stage.status)">
                    {{ workflowStatusLabel(stage.status) }}
                  </ai-badge>
                </div>
                <span class="ai-hint">{{ stage.detail }}</span>
              </div>
            }
          </div>
        </section>
      }

      <!-- Coding Request, Policy Dry-Run & Task Proposal -->
      <section class="ai-card">
        <header class="ai-card__header">
          <div>
            <h3 class="ai-card__title"><ai-icon name="shield" /> Coding Task Request &amp; Policy Proposal</h3>
            <p class="ai-card__subtitle">
              Validates authorized workspace, target paths, Emergency Stop, budget bounds, and fresh attestation before creating an R3 proposal.
            </p>
          </div>
          <ai-badge [variant]="selectedAgentPermitted() ? 'success' : 'blocked'">
            {{ selectedAgentPermitted() ? 'R3 Proposal Ready' : 'Execution Disabled' }}
          </ai-badge>
        </header>

        <form class="ai-field" (ngSubmit)="submitCreateTask()">
          <div class="ai-kv-grid">
            <label class="ai-field">
              <span class="ai-label">Agent</span>
              <select class="ai-input" name="agentId" [ngModel]="prepAgentId()" (ngModelChange)="prepAgentId.set($event)">
                @for (agent of coding.agents(); track agent.agent_id) {
                  <option [value]="agent.agent_id">{{ agent.display_name }}</option>
                } @empty {
                  <option value="codex">OpenAI Codex CLI</option>
                }
              </select>
            </label>
            <label class="ai-field">
              <span class="ai-label">Authorized workspace</span>
              <select
                id="ai-coding-workspace-select"
                class="ai-input"
                name="workspaceId"
                [ngModel]="prepWorkspaceId()"
                (ngModelChange)="prepWorkspaceId.set($event)"
              >
                @for (ws of coding.workspaces(); track ws.workspace_id) {
                  <option [value]="ws.workspace_id">{{ ws.name }} ({{ ws.file_count }} files)</option>
                } @empty {
                  <option value="">No authorized workspace found</option>
                }
              </select>
            </label>
            <label class="ai-field">
              <span class="ai-label">Target relative path(s)</span>
              <input
                id="ai-coding-paths-input"
                class="ai-input ai-mono"
                name="targetPaths"
                type="text"
                placeholder="pricing_calc.py"
                [ngModel]="prepPaths()"
                (ngModelChange)="prepPaths.set($event)"
              />
            </label>
            <label class="ai-field">
              <span class="ai-label">Verification profile</span>
              <select
                id="ai-coding-verification-select"
                class="ai-input"
                name="verification"
                [ngModel]="prepVerification()"
                (ngModelChange)="prepVerification.set($event)"
              >
                <option value="unittest">unittest</option>
                <option value="pytest">pytest</option>
                <option value="none">none</option>
              </select>
            </label>
            <label class="ai-field">
              <span class="ai-label">Spend cap (µUSD, max 50,000 = $0.05)</span>
              <input
                id="ai-coding-cap-input"
                class="ai-input ai-mono"
                name="spendCap"
                type="number"
                min="1"
                max="50000"
                step="1000"
                [ngModel]="prepSpendCap()"
                (ngModelChange)="prepSpendCap.set($event)"
              />
            </label>
          </div>
          <label class="ai-field">
            <span class="ai-label">Task goal</span>
            <input
              id="ai-coding-goal-input"
              class="ai-input"
              name="goal"
              type="text"
              placeholder="Fix the discount calculation bug in pricing_calc.py so 15% off 1000 returns 850."
              [ngModel]="prepGoal()"
              (ngModelChange)="prepGoal.set($event)"
            />
          </label>
          <div class="ai-row">
            <button
              id="ai-coding-prepare-btn"
              type="button"
              class="ai-btn ai-btn--sm"
              [disabled]="coding.preparing() || !prepGoal().trim() || !prepPaths().trim()"
              (click)="submitPrepare()"
            >
              <ai-icon name="shield" /> Evaluate policy (dry-run)
            </button>
            <button
              id="ai-coding-create-btn"
              type="submit"
              class="ai-btn ai-btn--sm ai-btn--primary"
              [disabled]="!canCreateTask()"
            >
              <ai-icon name="code" /> Create R3 coding proposal
            </button>
          </div>
        </form>

        @if (coding.prepareResult(); as prep) {
          <div
            class="ai-alert"
            [class.ai-alert--success]="prep.status === 'ready'"
            [class.ai-alert--blocked]="prep.status !== 'ready'"
            role="status"
          >
            <ai-icon [name]="prep.status === 'ready' ? 'check' : 'lock'" />
            <span>
              <strong>{{ prep.blocked_code || 'ELIGIBLE' }} · {{ prep.status === 'ready' ? 'Ready for R3 proposal.' : 'Real execution remains blocked.' }}</strong>
              {{ prep.blocked_reason }}
            </span>
          </div>
          <div class="ai-kv-grid">
            <div class="ai-kv">
              <span class="ai-kv__k">Requested cap</span>
              <span class="ai-kv__v ai-mono">{{ fmtUsd(prep.budget_preview['requested_spend_cap_micro_usd'] || 0) }}</span>
            </div>
            <div class="ai-kv">
              <span class="ai-kv__k">Worst-case (4 reqs)</span>
              <span class="ai-kv__v ai-mono">{{ fmtUsd(prep.budget_preview['worst_case_four_requests_micro_usd'] || 0) }}</span>
            </div>
            <div class="ai-kv">
              <span class="ai-kv__k">Operational available</span>
              <span class="ai-kv__v ai-mono">{{ fmtUsd(prep.budget_preview['available_micro_usd'] || 0) }}</span>
            </div>
            <div class="ai-kv">
              <span class="ai-kv__k">Protected reserve</span>
              <span class="ai-kv__v ai-mono">{{ fmtUsd(prep.budget_preview['safety_reserve_micro_usd'] || 0) }}</span>
            </div>
            <div class="ai-kv">
              <span class="ai-kv__k">Normalized targets</span>
              <span class="ai-kv__v ai-mono">{{ prep.normalized_target_paths.join(', ') }}</span>
            </div>
          </div>
        }
      </section>

      <!-- Active Coding Task Review & Execution Controls -->
      @if (coding.activeTask(); as task) {
        <section class="ai-card" id="ai-coding-active-task" aria-label="Active coding task">
          <header class="ai-card__header">
            <div>
              <h3 class="ai-card__title">
                <ai-icon name="code" /> {{ task.workspace_name }} — {{ task.goal }}
              </h3>
              <p class="ai-card__subtitle ai-mono">
                Task {{ shortSha(task.task_id, 12) }} · {{ task.display_name }} · targets: {{ task.target_paths.join(', ') }}
              </p>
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
                  <span class="ai-kv__v ai-mono">4 reqs / 60s / 0 retries</span>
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

      <!-- Coding Task History -->
      <section class="ai-card" aria-label="Coding task history">
        <header class="ai-card__header">
          <h3 class="ai-card__title"><ai-icon name="file" /> Coding Task History</h3>
          <ai-badge variant="neutral">{{ coding.tasks().length }} task(s)</ai-badge>
        </header>
        @for (item of coding.tasks(); track item.task_id) {
          <button
            type="button"
            class="ai-file-tree__item"
            [class.is-active]="coding.activeTask()?.task_id === item.task_id"
            (click)="coding.selectTask(item.task_id)"
          >
            <span class="ai-row ai-gap-sm">
              <ai-badge [variant]="taskBadgeVariant(item.status)">{{ item.status.toUpperCase() }}</ai-badge>
              <strong>{{ item.workspace_name }}</strong>
              <span class="ai-hint">{{ item.goal }}</span>
            </span>
            <span class="ai-hint ai-mono">{{ fmtUsd(item.settled_micro_usd) }}</span>
          </button>
        } @empty {
          <p class="ai-hint">{{ coding.proposals()?.blocked_reason || 'No coding tasks recorded in this session yet.' }}</p>
        }
      </section>

      @if (coding.fixturePreviewEnabled()) {
        <div class="ai-alert ai-alert--simulated" role="status">
          <ai-icon name="sparkles" />
          <span>
            <strong>SIMULATED · Offline Development Fixture Preview.</strong>
            All files, diffs, verification checks, and telemetry below are static synthetic fixtures — zero real coding agents executed.
          </span>
        </div>

        <section class="ai-coding-workbench" aria-label="Simulated coding review workbench">
          <div class="ai-card">
            <h3 class="ai-card__title ai-text-card-sm"><ai-icon name="folder" /> Workspace</h3>
            <span class="ai-hint ai-mono">{{ coding.fixtureTelemetry().workspaceName }}</span>
            <div class="ai-file-tree" role="list">
              @for (f of coding.fixtureFiles(); track f.path) {
                <button
                  type="button"
                  role="listitem"
                  class="ai-file-tree__item"
                  [class.is-active]="coding.selectedFilePath() === f.path"
                  (click)="coding.selectFile(f.path)"
                >
                  <span class="ai-row ai-gap-sm"><ai-icon name="file" /> {{ f.path }}</span>
                  <ai-badge [variant]="f.change === 'modified' ? 'warning' : f.change === 'added' ? 'success' : 'neutral'">
                    {{ f.change }}
                  </ai-badge>
                </button>
              }
            </div>
          </div>

          <div class="ai-card">
            <header class="ai-card__header">
              <div class="ai-row">
                <strong class="ai-mono">{{ coding.selectedFile().path }}</strong>
                <ai-badge variant="simulated">Simulated Diff</ai-badge>
              </div>
              <span class="ai-hint ai-mono">
                {{ coding.selectedFile().sha256Before }} → {{ coding.selectedFile().sha256After }}
              </span>
            </header>
            <div class="ai-diff" role="region" aria-label="Unified diff viewer">
              @for (line of fixtureDiffLines(); track $index) {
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
          </div>

          <div class="ai-card">
            <h3 class="ai-card__title ai-text-card-sm"><ai-icon name="shield" /> Verification</h3>
            @for (chk of coding.fixtureChecks(); track chk.label) {
              <div class="ai-source-card ai-p-card-sm">
                <div class="ai-between">
                  <strong class="ai-strong-xs">{{ chk.label }}</strong>
                  <ai-badge [variant]="chk.status === 'pass' ? 'success' : 'neutral'">
                    {{ chk.status.toUpperCase() }}
                  </ai-badge>
                </div>
                <span class="ai-hint">{{ chk.detail }}</span>
              </div>
            }
          </div>
        </section>
      } @else if (!coding.realExecutionPermitted()) {
        <section class="ai-alert ai-alert--blocked" role="status">
          <ai-icon name="lock" />
          <span>
            <strong>Real coding-agent execution is disabled.</strong>
            {{ coding.isolationSummary() }} Toggle <em>Development Fixture Preview</em> above to inspect the simulated offline review workbench.
          </span>
        </section>
      }
    </div>
  `,
})
export class CodingComponent implements OnInit, OnDestroy {
  private readonly api = inject(ApiClientService);
  protected readonly workflow = inject(ActivatedRoute, {optional: true})?.snapshot.queryParamMap.get('workflow') ?? undefined;
  protected readonly handoff = signal('Checking workflow scope…');
  protected readonly linked = signal(false);
  protected readonly coding = inject(CodingStore);

  protected readonly prepAgentId = signal('codex');
  protected readonly prepWorkspaceId = signal('');
  protected readonly prepPaths = signal('pricing_calc.py');
  protected readonly prepVerification = signal<'none' | 'pytest' | 'unittest'>('unittest');
  protected readonly prepSpendCap = signal(50_000);
  protected readonly prepGoal = signal('');

  protected readonly selectedAgentPermitted = computed(() => {
    const found = this.coding.agents().find((a) => a.agent_id === this.prepAgentId());
    return Boolean(found?.execution_permitted);
  });

  protected readonly canCreateTask = computed(
    () => (!this.workflow || this.linked()) &&
      this.selectedAgentPermitted() &&
      !this.coding.submitting() &&
      this.prepWorkspaceId().length > 0 &&
      this.prepGoal().trim().length > 0 &&
      this.prepPaths().trim().length > 0 &&
      this.prepSpendCap() >= 1 &&
      this.prepSpendCap() <= 50_000,
  );

  protected readonly activeDiffLines = computed(() => {
    const ch = this.coding.selectedChange();
    return ch ? parseUnifiedDiff(ch.unified_diff) : [];
  });

  protected readonly fixtureDiffLines = computed(() =>
    parseUnifiedDiff(this.coding.selectedFile().diff),
  );

  constructor() {
    effect(() => {
      const list = this.coding.workspaces();
      if (!this.prepWorkspaceId() && list.length > 0) {
        this.prepWorkspaceId.set(list[0].workspace_id);
      }
    });
  }

  async ngOnInit(): Promise<void> {
    await this.coding.refresh();
    if (!this.workflow) return;
    try {
      const plan = await this.api.request<Workflow>('/api/v1/workflows/' + encodeURIComponent(this.workflow));
      const task = plan.steps.find(s => s.action === 'code')?.reference;
      if (task) {
        await this.coding.selectTask(task);
        this.handoff.set('Linked coding task. Check its verification and approval state below.');
        return;
      }
      if (waitingRoute(plan) !== '/coding') throw new Error();
      this.prepGoal.set(plan.objective);
      if (plan.workspace_id) this.prepWorkspaceId.set(plan.workspace_id);
      this.linked.set(true);
      this.handoff.set('Workflow goal loaded. Review the workspace, exact files, verification and spending limit before proceeding.');
    } catch {
      this.handoff.set('Workflow unavailable. Return to Tasks to check the current decision.');
    }
  }

  ngOnDestroy(): void {
    this.coding.stopStream();
  }

  protected selectEligibleAgent(agentId: string): void {
    this.prepAgentId.set(agentId);
  }

  protected agentBadgeVariant(state: string): BadgeVariant {
    if (state === 'available') return 'success';
    if (state === 'not_installed') return 'neutral';
    if (state === 'detected_untrusted') return 'warning';
    return 'blocked';
  }

  protected agentStateLabel(state: string): string {
    if (state === 'available') return 'AVAILABLE · ATTESTED';
    if (state === 'not_installed') return 'NOT INSTALLED · BLOCKED';
    if (state === 'detected_untrusted') return 'UNTRUSTED · BLOCKED';
    return 'BLOCKED';
  }

  protected workflowBadgeVariant(status: string): BadgeVariant {
    if (status === 'completed' || status === 'ready') return 'success';
    if (status === 'active') return 'info';
    if (status === 'failed') return 'danger';
    if (status === 'blocked') return 'blocked';
    return 'neutral';
  }

  protected workflowStatusLabel(status: string): string {
    if (status === 'completed') return 'DONE';
    if (status === 'active') return 'ACTIVE';
    if (status === 'ready') return 'READY';
    if (status === 'failed') return 'FAILED';
    if (status === 'blocked') return 'BLOCKED';
    return 'PENDING';
  }

  protected taskBadgeVariant(status: string): BadgeVariant {
    if (status === 'applied' || status === 'ready_for_review') return 'success';
    if (status === 'running' || status === 'awaiting_execution_approval') return 'info';
    if (status === 'rolled_back' || status === 'rejected' || status === 'cancelled') return 'warning';
    return 'danger';
  }

  protected shortSha(value: string, length: number): string {
    return formatShortSha(value, length);
  }

  protected fmtUsd(microUsd: number): string {
    return formatMicroUsd(microUsd, 4);
  }

  protected submitPrepare(): void {
    const paths = this.parseTargetPaths();
    if (!this.prepGoal().trim() || paths.length === 0) return;
    void this.coding.prepareTask({
      agent_id: this.prepAgentId(),
      goal: this.prepGoal().trim(),
      target_paths: paths,
      verification_profile: this.prepVerification(),
      requested_spend_cap_micro_usd: Number(this.prepSpendCap()) || 50_000,
      workspace_id: this.prepWorkspaceId() || null,
    });
  }

  protected submitCreateTask(): void {
    if (!this.canCreateTask()) return;
    const paths = this.parseTargetPaths();
    void this.coding.createTask({
      agent_id: this.prepAgentId(),
      workspace_id: this.prepWorkspaceId(),
      goal: this.prepGoal().trim(),
      target_paths: paths,
      verification_profile: this.prepVerification(),
      requested_spend_cap_micro_usd: Number(this.prepSpendCap()) || 50_000,
    }, this.workflow).then(task => {
      if (task && this.workflow) {
        this.linked.set(false);
        this.handoff.set('Proposal linked. Execution and application need separate approval.');
      }
    });
  }

  protected togglePreview(event: Event): void {
    const checked = (event.target as HTMLInputElement).checked;
    this.coding.setFixturePreviewEnabled(checked);
  }

  private parseTargetPaths(): string[] {
    return this.prepPaths()
      .split(',')
      .map((p) => p.trim())
      .filter((p) => p.length > 0);
  }
}
