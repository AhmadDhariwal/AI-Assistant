import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, inject } from '@angular/core';
import { CodingStore } from '../../core/state/coding.store';
import { formatMicroUsd, parseUnifiedDiff } from '../../core/utils/format.util';
import { UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiIconComponent } from '../../shared/components/ui-icon.component';

@Component({
  selector: 'ai-coding',
  standalone: true,
  imports: [UiBadgeComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <section class="ai-card">
        <header class="ai-card__header">
          <div>
            <h2 class="ai-card__title"><ai-icon name="code" /> Specialist Coding Agents (ADR-0013)</h2>
            <p class="ai-card__subtitle">
              Real execution remains blocked until OS-enforced filesystem/secret isolation (AGENT-ISO-01) and egress isolation (AGENT-ISO-02) are commissioned and exposed via authorized API endpoints.
            </p>
          </div>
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
        </header>

        <div class="ai-agent-strip">
          @for (agent of coding.realAgents(); track agent.agentId) {
            <article class="ai-source-card">
              <div class="ai-between">
                <strong>{{ agent.displayName }}</strong>
                <ai-badge variant="blocked">BLOCKED</ai-badge>
              </div>
              <span class="ai-hint ai-mono">cmd: {{ agent.command }}</span>
              <p class="ai-hint">{{ agent.reason }}</p>
              <button type="button" class="ai-btn ai-btn--sm" disabled>
                <ai-icon name="lock" /> Execution blocked
              </button>
            </article>
          }
        </div>
      </section>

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
          <!-- File Tree -->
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

          <!-- Safe Unified Diff Viewer -->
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

          <!-- Verification & Telemetry -->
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
export class CodingComponent {
  protected readonly coding = inject(CodingStore);

  protected readonly diffLines = computed(() => parseUnifiedDiff(this.coding.selectedFile().diff));
  protected readonly costText = computed(() =>
    formatMicroUsd(this.coding.fixtureTelemetry().costMicroUsd, 2),
  );

  protected togglePreview(event: Event): void {
    const checked = (event.target as HTMLInputElement).checked;
    this.coding.setFixturePreviewEnabled(checked);
  }
}
