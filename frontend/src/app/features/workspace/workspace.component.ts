import {
  ChangeDetectionStrategy,
  Component,
  ViewEncapsulation,
  computed,
  inject,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ResearchStore } from '../../core/state/research.store';
import { SystemStore } from '../../core/state/system.store';
import { formatShortSha } from '../../core/utils/format.util';
import { UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiEmptyStateComponent } from '../../shared/components/ui-empty-state.component';
import { UiIconComponent } from '../../shared/components/ui-icon.component';

@Component({
  selector: 'ai-workspace',
  standalone: true,
  imports: [
    FormsModule,
    RouterLink,
    UiBadgeComponent,
    UiEmptyStateComponent,
    UiIconComponent,
  ],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <header class="ai-page-head">
        <div class="ai-page-head__text">
          <span class="ai-page-head__eyebrow">Local Context</span>
          <h2 class="ai-page-head__title">Workspace Retrieval</h2>
          <p class="ai-page-head__lede">Read-only search inside approved workspace roots with SHA-256 citation digests and zero external calls.</p>
        </div>
      </header>

      <section class="ai-card ai-card--sectioned" aria-labelledby="ai-workspace-heading">
        <header class="ai-card__header">
          <div class="ai-card__title-group">
            <span class="ai-icon-well" aria-hidden="true"><ai-icon name="folder" /></span>
            <div>
              <h3 id="ai-workspace-heading" class="ai-card__title">Search Approved Workspace</h3>
              <p class="ai-card__subtitle">
                Read-only local document search inside the approved workspace root with SHA-256 citation digests. Zero external requests.
              </p>
            </div>
          </div>
          <ai-badge [variant]="system.workspaceRetrievalEnabled() ? 'local' : 'unavailable'">
            {{ system.workspaceRetrievalEnabled() ? 'Enabled · Offline $0.00' : 'Unavailable' }}
          </ai-badge>
        </header>
        <div class="ai-card__body">

        @if (!system.workspaceRetrievalEnabled()) {
          <div class="ai-alert ai-alert--warning">
            <ai-icon name="alert" />
            <span>Workspace document retrieval is currently unavailable in this runtime.</span>
          </div>
        }

        <form class="ai-form-grid" (ngSubmit)="submit()">
          <div class="ai-field">
            <label class="ai-label" for="ai-workspace-query">Search query</label>
            <input
              id="ai-workspace-query"
              name="query"
              class="ai-input"
              type="text"
              maxlength="256"
              placeholder="e.g. authentication implementation"
              [disabled]="system.stopActive() || research.runningWorkspace() || !system.workspaceRetrievalEnabled()"
              [ngModel]="research.workspaceQuery()"
              (ngModelChange)="research.setWorkspaceQuery($event)"
            />
          </div>

          <div class="ai-field">
            <label class="ai-label" for="ai-workspace-subpath">Subpath filter (optional)</label>
            <input
              id="ai-workspace-subpath"
              name="subpath"
              class="ai-input ai-mono"
              type="text"
              maxlength="256"
              placeholder="e.g. demo-project"
              [disabled]="system.stopActive() || research.runningWorkspace() || !system.workspaceRetrievalEnabled()"
              [ngModel]="research.workspaceSubpath()"
              (ngModelChange)="research.setWorkspaceSubpath($event)"
            />
          </div>

          <div class="ai-field">
            <label class="ai-label" for="ai-workspace-max-results">Max excerpts</label>
            <select
              id="ai-workspace-max-results"
              name="maxResults"
              class="ai-select"
              [disabled]="system.stopActive() || research.runningWorkspace() || !system.workspaceRetrievalEnabled()"
              [ngModel]="research.workspaceMaxResults()"
              (ngModelChange)="setMaxResults($event)"
            >
              <option [ngValue]="1">1 excerpt</option>
              <option [ngValue]="2">2 excerpts</option>
              <option [ngValue]="3">3 excerpts</option>
              <option [ngValue]="4">4 excerpts</option>
              <option [ngValue]="5">5 excerpts</option>
              <option [ngValue]="6">6 excerpts</option>
            </select>
          </div>

          <div class="ai-field">
            <span class="ai-label">Action</span>
            <div class="ai-row">
              <button
                id="ai-run-workspace-btn"
                type="submit"
                class="ai-btn ai-btn--primary"
                [disabled]="system.stopActive() || research.runningWorkspace() || !research.workspaceQuery().trim() || !system.workspaceRetrievalEnabled()"
              >
                <ai-icon name="search" />
                {{ research.runningWorkspace() ? 'Retrieving…' : 'Retrieve Excerpts' }}
              </button>
              <a class="ai-btn" routerLink="/research">
                <ai-icon name="sparkles" />
                Grounded Synthesis
              </a>
            </div>
          </div>
        </form>

        @if (research.lastError()) {
          <div class="ai-alert ai-alert--danger" role="alert">
            <ai-icon name="alert" />
            <span>{{ research.lastError() }}</span>
          </div>
        }
        </div>
      </section>

      <section class="ai-card" aria-labelledby="ai-workspace-results-heading">
        <header class="ai-card__header">
          <h2 id="ai-workspace-results-heading" class="ai-card__title">
            <ai-icon name="file" />
            Retrieved Citations
            @if (workspaceEvidence(); as ev) {
              <ai-badge variant="local">{{ ev.citations.length }}</ai-badge>
            }
          </h2>
          @if (workspaceEvidence()) {
            <a class="ai-btn ai-btn--sm" routerLink="/research">
              <ai-icon name="external" />
              Open in Research
            </a>
          }
        </header>

        @if (workspaceEvidence(); as ev) {
          @if (ev.injectionSignalsObserved) {
            <div class="ai-alert ai-alert--warning" role="alert">
              <ai-icon name="alert" />
              <span>Untrusted prompt-injection signals were detected in workspace content. Excerpts are treated strictly as data and never authorize actions.</span>
            </div>
          }

          @if (ev.status === 'insufficient' || ev.citations.length === 0) {
            <div class="ai-alert ai-alert--info">
              <ai-icon name="alert" />
              <span>{{ ev.summaryText || 'No matching workspace excerpts were found.' }}</span>
            </div>
          }

          @for (cite of ev.citations; track cite.citation_id) {
            <article class="ai-source-card">
              <div class="ai-source-card__head">
                <div class="ai-row">
                  <strong class="ai-mono">[{{ cite.citation_id }}]</strong>
                  <span class="ai-hint ai-mono">{{ cite.origin }}</span>
                </div>
                <ai-badge variant="local">{{ cite.trust }}</ai-badge>
              </div>

              <p class="ai-source-card__excerpt">{{ cite.preview || cite.excerpt }}</p>

              @if (cite.excerpt && cite.preview && cite.excerpt.length > cite.preview.length) {
                <details>
                  <summary class="ai-hint ai-summary-link">
                    Expand full verified excerpt ({{ cite.excerpt.length }} chars)
                  </summary>
                  <p class="ai-source-card__excerpt ai-mt-2">{{ cite.excerpt }}</p>
                </details>
              }

              <div class="ai-source-card__meta">
                <span>content SHA-256: {{ shortSha(cite.content_sha256) }}</span>
                @if (cite.excerpt_sha256) {
                  <span>excerpt: {{ shortSha(cite.excerpt_sha256) }}</span>
                }
                @if (cite.line_start) {
                  <span>lines {{ cite.line_start }}–{{ cite.line_end || cite.line_start }}</span>
                }
              </div>
            </article>
          }

          <div class="ai-telemetry-strip">
            <span>Query: {{ ev.query }}</span>
            <span>Sources: {{ ev.citations.length }}</span>
            <span>External requests: 0</span>
            <span>Monetary spend: $0.00</span>
          </div>
        } @else {
          <ai-empty-state
            icon="folder"
            title="No workspace excerpts loaded"
            description="Search approved documents under your workspace root to inspect verified excerpts and SHA-256 citations offline."
          />
        }
      </section>
    </div>
  `,
})
export class WorkspaceComponent {
  protected readonly research = inject(ResearchStore);
  protected readonly system = inject(SystemStore);

  protected readonly workspaceEvidence = computed(() => {
    const bundle = this.research.evidence();
    return bundle?.sourceKind === 'workspace' ? bundle : null;
  });

  protected setMaxResults(value: number): void {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) {
      this.research.setWorkspaceMaxResults(parsed);
    }
  }

  protected async submit(): Promise<void> {
    if (
      this.system.stopActive() ||
      this.research.runningWorkspace() ||
      !this.research.workspaceQuery().trim() ||
      !this.system.workspaceRetrievalEnabled()
    ) {
      return;
    }
    await this.research.runWorkspaceRetrieval();
  }

  protected shortSha(value: string | null | undefined): string {
    return formatShortSha(value, 12);
  }
}
