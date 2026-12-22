import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  ViewEncapsulation,
  computed,
  inject,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { CodingStore } from '../../core/state/coding.store';
import { formatMicroUsd, formatShortSha, parseUnifiedDiff } from '../../core/utils/format.util';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiIconComponent } from '../../shared/components/ui-icon.component';

@Component({
  selector: 'ai-coding',
  standalone: true,
  imports: [FormsModule, UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <section class="ai-card">
        <header class="ai-card__header">
          <div>
            <h2 class="ai-card__title"><ai-icon name="code" /> Specialist Coding Agents (ADR-0013)</h2>
            <p class="ai-card__subtitle">{{ coding.isolationSummary() }}</p>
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

        @if (coding.error(); as err) {
          <div class="ai-alert ai-alert--warning" role="alert">
            <ai-icon name="alert" />
            <span>{{ err }}</span>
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
                [disabled]="!agent.execution_permitted"
              >
                <ai-icon name="lock" />
                {{ agent.execution_permitted ? 'Run coding task' : 'Execution blocked' }}
              </button>
            </article>
          } @empty {
            <p class="ai-hint">
              {{ coding.loading() ? 'Discovering host coding-agent CLIs…' : 'No coding-agent discovery data returned yet.' }}
            </p>
          }
        </div>
      </section>

      @if (coding.workflowStages().length > 0) {
        <section class="ai-card" aria-label="P3-04C execution workflow contract">
          <header class="ai-card__header">
            <div>
              <h3 class="ai-card__title"><ai-icon name="shield" /> P3-04C Execution Workflow Contract</h3>
              <p class="ai-card__subtitle">
                Read-only pipeline contract: real execution remains disabled until backend commissioning attests isolation and broker-only egress.
              </p>
            </div>
            <ai-badge variant="blocked">Commissioning Required</ai-badge>
          </header>
          <div class="ai-kv-grid">
            @for (stage of coding.workflowStages(); track stage.stage_id; let idx = $index) {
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

      <!-- Real backend policy dry-run preparation -->
      <section class="ai-card">
        <header class="ai-card__header">
          <div>
            <h3 class="ai-card__title"><ai-icon name="shield" /> Policy Dry-Run &amp; Task Preparation</h3>
            <p class="ai-card__subtitle">
              Validates workspace paths, Emergency Stop, budget bounds, and unmet commissioning gates on the backend without executing any coding agent.
            </p>
          </div>
          <ai-badge variant="blocked">Execution Disabled</ai-badge>
        </header>

        <form class="ai-field" (ngSubmit)="submitPrepare()">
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
              <span class="ai-label">Target relative path(s)</span>
              <input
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
              <select class="ai-input" name="verification" [ngModel]="prepVerification()" (ngModelChange)="prepVerification.set($event)">
                <option value="unittest">unittest</option>
                <option value="pytest">pytest</option>
                <option value="none">none</option>
              </select>
            </label>
          </div>
          <label class="ai-field">
            <span class="ai-label">Task goal</span>
            <input
              class="ai-input"
              name="goal"
              type="text"
              placeholder="Describe the bounded edit to evaluate against policy"
              [ngModel]="prepGoal()"
              (ngModelChange)="prepGoal.set($event)"
            />
          </label>
          <div class="ai-row">
            <button
              id="ai-coding-prepare-btn"
              type="submit"
              class="ai-btn ai-btn--sm"
              [disabled]="coding.preparing() || !prepGoal().trim() || !prepPaths().trim()"
            >
              <ai-icon name="shield" /> Evaluate policy (dry-run)
            </button>
          </div>
        </form>

        @if (coding.prepareResult(); as prep) {
          <div class="ai-alert ai-alert--blocked" role="status">
            <ai-icon name="lock" />
            <span>
              <strong>{{ prep.blocked_code }} · Real execution remains blocked.</strong>
              {{ prep.blocked_reason }}
            </span>
          </div>
          <div class="ai-kv-grid">
            <div class="ai-kv">
              <span class="ai-kv__k">Requested cap</span>
              <span class="ai-kv__v ai-mono">{{ fmtUsd(prep.budget_preview['requested_spend_cap_micro_usd'] || 0) }}</span>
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

      @if (coding.proposals(); as prop) {
        <section class="ai-card">
          <header class="ai-card__header">
            <h3 class="ai-card__title"><ai-icon name="file" /> Proposed Changes &amp; Verifications</h3>
            <ai-badge variant="neutral">{{ prop.proposals.length }} live</ai-badge>
          </header>
          <p class="ai-hint">{{ prop.blocked_reason }}</p>
        </section>
      }

      @if (!coding.fixturePreviewEnabled()) {
        <section class="ai-alert ai-alert--blocked" role="status">
          <ai-icon name="lock" />
          <span>
            <strong>Real coding-agent execution is disabled.</strong>
            No specialist CLI has been enabled or invoked from this UI. Toggle
            <em>Development Fixture Preview</em> above to inspect the simulated offline review workbench (clearly labeled synthetic fixture only).
          </span>
        </section>
      } @else {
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
            <div class="ai-field ai-pt-divider">
              <span class="ai-label">Execution Policy</span>
              <span class="ai-hint ai-mono">allow_git_mutations=false</span>
              <span class="ai-hint ai-mono">allow_auto_apply=false</span>
              <span class="ai-hint ai-mono">allow_shell_interpolation=false</span>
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
              @for (line of diffLines(); track $index) {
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

            <div class="ai-field ai-pt-divider">
              <span class="ai-label">Fixture Telemetry</span>
              <span class="ai-hint ai-mono">Tests: {{ coding.fixtureTelemetry().testsPassed }}/{{ coding.fixtureTelemetry().testsTotal }} passed (exit {{ coding.fixtureTelemetry().exitCode }})</span>
              <span class="ai-hint ai-mono">Active PIDs after: {{ coding.fixtureTelemetry().activePidsAfter }}</span>
              <span class="ai-hint ai-mono">Duration: {{ coding.fixtureTelemetry().durationSeconds }}s</span>
              <span class="ai-hint ai-mono">Cost: {{ costText() }} simulated</span>
            </div>
          </div>
        </section>
      }
    </div>
  `,
})
export class CodingComponent implements OnInit {
  protected readonly coding = inject(CodingStore);

  protected readonly prepAgentId = signal('codex');
  protected readonly prepPaths = signal('pricing_calc.py');
  protected readonly prepVerification = signal<'none' | 'pytest' | 'unittest'>('unittest');
  protected readonly prepGoal = signal('');

  protected readonly diffLines = computed(() => parseUnifiedDiff(this.coding.selectedFile().diff));
  protected readonly costText = computed(() =>
    formatMicroUsd(this.coding.fixtureTelemetry().costMicroUsd, 2),
  );

  ngOnInit(): void {
    void this.coding.refresh();
  }

  protected agentBadgeVariant(state: string): BadgeVariant {
    if (state === 'not_installed') return 'neutral';
    if (state === 'detected_untrusted') return 'warning';
    return 'blocked';
  }

  protected agentStateLabel(state: string): string {
    if (state === 'not_installed') return 'NOT INSTALLED · BLOCKED';
    if (state === 'detected_untrusted') return 'UNTRUSTED · BLOCKED';
    return 'BLOCKED';
  }

  protected workflowBadgeVariant(status: string): BadgeVariant {
    if (status === 'ready') return 'success';
    if (status === 'blocked') return 'blocked';
    return 'neutral';
  }

  protected workflowStatusLabel(status: string): string {
    if (status === 'ready') return 'READY';
    if (status === 'blocked') return 'BLOCKED';
    return 'PENDING';
  }

  protected shortSha(value: string, length: number): string {
    return formatShortSha(value, length);
  }

  protected fmtUsd(microUsd: number): string {
    return formatMicroUsd(microUsd, 4);
  }

  protected submitPrepare(): void {
    const paths = this.prepPaths()
      .split(',')
      .map((p) => p.trim())
      .filter((p) => p.length > 0);
    if (!this.prepGoal().trim() || paths.length === 0) return;
    void this.coding.prepareTask({
      agent_id: this.prepAgentId(),
      goal: this.prepGoal().trim(),
      target_paths: paths,
      verification_profile: this.prepVerification(),
      requested_spend_cap_micro_usd: 50_000,
    });
  }

  protected togglePreview(event: Event): void {
    const checked = (event.target as HTMLInputElement).checked;
    this.coding.setFixturePreviewEnabled(checked);
  }
}
