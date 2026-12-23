import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ResearchStore } from '../../core/state/research.store';
import { SystemStore } from '../../core/state/system.store';
import { formatBytes, formatMicroUsd, formatShortSha } from '../../core/utils/format.util';
import { isSafeHttpsUrl } from '../../core/utils/markdown.util';
import { UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiEmptyStateComponent } from '../../shared/components/ui-empty-state.component';
import { UiIconComponent } from '../../shared/components/ui-icon.component';
import { UiMarkdownComponent } from '../../shared/components/ui-markdown.component';
import { UiModuleInfoComponent } from '../../shared/components/ui-module-info.component';

import { ActivatedRoute } from '@angular/router';
import { ApiClientService } from '../../core/api/api-client.service';
import { Workflow, WorkflowHandoff, workflowPath } from '../../core/api/workflows';
import { ConversationStore } from '../../core/state/conversation.store';

@Component({
  selector: 'ai-research',
  standalone: true,
  imports: [
    FormsModule,
    UiBadgeComponent,
    UiEmptyStateComponent,
    UiIconComponent,
    UiMarkdownComponent,
    UiModuleInfoComponent,
  ],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <header class="ai-page-head">
        <div class="ai-page-head__text">
          <span class="ai-page-head__eyebrow">Scoped Retrieval</span>
          <h2 class="ai-page-head__title">Public Research &amp; Synthesis</h2>
          <p class="ai-page-head__lede">Minimized queries only — zero conversation history is sent to Tavily or fetched HTTPS origins.</p>
        </div>
      </header>

      <ai-module-info
        icon="info"
        title="How single-use research consent works"
        description="External lookups require explicit pre-dispatch authorization and stay bounded to the Tavily free tier."
        [bullets]="[
          'Only the minimized search query leaves this machine — chat history is never attached.',
          'Each fetch is restricted to authorized HTTPS origins with zero retries and a 60s deadline.',
          'Grounded synthesis uses a separate, unchecked consent step bound to verified excerpt SHA-256 digests.',
          'Retrieved web content is treated strictly as untrusted data and can never authorize actions.'
        ]"
      />

      <div class="ai-kpi-grid" aria-label="Research quota summary">
        <div class="ai-kpi-card">
          <span class="ai-icon-well" aria-hidden="true"><ai-icon name="shield" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Free Tier Credits</span>
            <span class="ai-kpi-card__value">
              @if (system.tavilyAccount(); as tav) {
                {{ tav.remaining_credits }} / {{ tav.plan_limit }}
              } @else {
                —
              }
            </span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--info" aria-hidden="true"><ai-icon name="search" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Verified Sources</span>
            <span class="ai-kpi-card__value">{{ research.evidence()?.citations?.length ?? 0 }}</span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--warning" aria-hidden="true"><ai-icon name="activity" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">HTTPS Requests</span>
            <span class="ai-kpi-card__value">{{ research.evidence()?.httpsRequestsUsed ?? 0 }} / {{ research.maxHttpsRequests() }}</span>
          </div>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-icon-well ai-icon-well--neutral" aria-hidden="true"><ai-icon name="cpu" /></span>
          <div class="ai-kpi-card__body">
            <span class="ai-kpi-card__label">Monetary Spend</span>
            <span class="ai-kpi-card__value">$0.00</span>
          </div>
        </div>
      </div>

      @if (workflow) {
        <p class="ai-hint">{{ handoff() }}</p>
      }
      <!-- Tavily Query & Pre-Dispatch Authorization -->
      <section class="ai-card ai-card--sectioned" aria-labelledby="ai-research-heading">
        <header class="ai-card__header">
          <div class="ai-card__title-group">
            <span class="ai-icon-well" aria-hidden="true"><ai-icon name="search" /></span>
            <div>
              <h3 id="ai-research-heading" class="ai-card__title">
                Research Query &amp; Pre-Dispatch Authorization
              </h3>
              <p class="ai-card__subtitle">
                Minimized search query only — zero conversation history is sent to Tavily or fetched HTTPS origins.
              </p>
            </div>
          </div>
          <div class="ai-row">
            @if (system.tavilyAccount(); as tav) {
              <ai-badge [variant]="tav.free_tier_eligible ? 'local' : 'danger'">
                {{ tav.plan }} · {{ tav.remaining_credits }}/{{ tav.plan_limit }} left ·
                {{ tav.paygo_limit === 0 && tav.paygo_usage === 0 ? 'PAYG off ($0.00)' : 'PAYG BLOCKED' }}
              </ai-badge>
            } @else {
              <ai-badge [variant]="system.publicResearchConfigured() ? 'warning' : 'blocked'">
                {{ system.publicResearchConfigured() ? 'Not verified' : 'Tavily not configured' }}
              </ai-badge>
            }
            <button
              id="ai-verify-tavily-btn"
              type="button"
              class="ai-btn ai-btn--sm"
              [disabled]="!system.publicResearchConfigured() || system.stopActive() || research.verifying()"
              (click)="research.verifyTavily()"
            >
              <ai-icon name="shield" />
              {{ research.verifying() ? 'Verifying…' : 'Verify Free Tier' }}
            </button>
          </div>
        </header>
        <div class="ai-card__body">
        @if (!system.publicResearchConfigured()) {
          <div class="ai-alert ai-alert--blocked">
            <ai-icon name="lock" />
            <span>Public web research is unavailable in this runtime because <code>TAVILY_API_KEY</code> is not configured. Use Workspace Retrieval for offline local document citations.</span>
          </div>
        }

        <div class="ai-form-grid">
          <div class="ai-field">
            <label class="ai-label" for="ai-research-query">Public research query</label>
            <input
              id="ai-research-query"
              class="ai-input"
              type="text"
              maxlength="256"
              placeholder="e.g. PEP 695 type parameter syntax Python"
              [disabled]="system.stopActive() || research.runningResearch()"
              [ngModel]="research.query()"
              (ngModelChange)="research.setQuery($event)"
            />
          </div>

          <div class="ai-field">
            <label class="ai-label" for="ai-research-pages">Pages to fetch</label>
            <select
              id="ai-research-pages"
              class="ai-select"
              [disabled]="system.stopActive() || research.runningResearch()"
              [ngModel]="research.maxPages()"
              (ngModelChange)="setPages($event)"
            >
              <option [ngValue]="1">1 page (max 2 HTTPS req)</option>
              <option [ngValue]="0">0 pages (search snippets only)</option>
              <option [ngValue]="2">2 pages (max 3 HTTPS req)</option>
            </select>
          </div>

          <div class="ai-field">
            <label class="ai-label" for="ai-research-origins">Authorized HTTPS origins (comma-separated)</label>
            <input
              id="ai-research-origins"
              class="ai-input ai-mono"
              type="text"
              maxlength="512"
              placeholder="https://docs.python.org, https://peps.python.org"
              [disabled]="system.stopActive() || research.runningResearch()"
              [ngModel]="research.originsText()"
              (ngModelChange)="research.setOriginsText($event)"
            />
          </div>

          <div class="ai-field">
            <label class="ai-label" for="ai-research-domains">Search domain filter (optional)</label>
            <input
              id="ai-research-domains"
              class="ai-input ai-mono"
              type="text"
              maxlength="256"
              placeholder="e.g. docs.python.org"
              [disabled]="system.stopActive() || research.runningResearch()"
              [ngModel]="research.domainsText()"
              (ngModelChange)="research.setDomainsText($event)"
            />
          </div>
        </div>

        <div class="ai-code-box" aria-label="Pre-dispatch scope preview">
Proposed query: {{ research.query().trim() || '(enter a query above)' }}
Authorized HTTPS origins: {{ research.parsedOrigins().length ? research.parsedOrigins().join(', ') : '(none — valid https:// required)' }}
Domain filter: {{ research.parsedDomains().length ? research.parsedDomains().join(', ') : '(all domains within search)' }}
Bounds: 1 basic Tavily credit ($0.00) · max {{ research.maxPages() }} page fetch(es) ({{ research.maxHttpsRequests() }} HTTPS req incl. redirects) · 0 retries · 60s deadline
Paid synthesis: NOT dispatched automatically after search.</div>

        @if (research.lastError()) {
          <div class="ai-alert ai-alert--danger" role="alert">
            <ai-icon name="alert" />
            <span>{{ research.lastError() }}</span>
          </div>
        }

        <div class="ai-between">
          <label class="ai-checkbox-row ai-flex-1-min">
            <input
              id="ai-research-consent"
              type="checkbox"
              [disabled]="!system.publicResearchConfigured() || !research.tavilyEligible() || !research.query().trim() || research.parsedOrigins().length === 0 || system.stopActive() || research.runningResearch()"
              [ngModel]="research.researchConsent()"
              (ngModelChange)="research.setResearchConsent($event)"
            />
            <span>Authorize one single-use Tavily free-tier search and static HTTPS fetch for this exact scope ($0.00 monetary spend).</span>
          </label>
          <button
            id="ai-run-research-btn"
            type="button"
            class="ai-btn ai-btn--primary"
            [disabled]="!research.canAuthorizeResearch()"
            (click)="research.runPublicResearch(workflow)"
          >
            <ai-icon name="search" />
            {{ research.runningResearch() ? 'Searching…' : 'Run Research' }}
          </button>
        </div>
        </div>
      </section>

      <!-- Verified Sources -->
      <section class="ai-card" aria-labelledby="ai-sources-heading">
        <header class="ai-card__header">
          <h2 id="ai-sources-heading" class="ai-card__title">
            <ai-icon name="shield" />
            Verified Sources
            @if (research.evidence(); as ev) {
              <ai-badge variant="local">{{ ev.citations.length }}</ai-badge>
            }
          </h2>
          @if (research.evidence(); as ev) {
            <div class="ai-row">
              <button type="button" class="ai-btn ai-btn--sm" (click)="research.selectAllCitations(true)">Select all</button>
              <button type="button" class="ai-btn ai-btn--sm" (click)="research.selectAllCitations(false)">Clear</button>
            </div>
          }
        </header>

        @if (research.evidence(); as ev) {
          @if (ev.injectionSignalsObserved) {
            <div class="ai-alert ai-alert--warning" role="alert">
              <ai-icon name="alert" />
              <span>Untrusted prompt-injection signals were detected in retrieved content. Excerpts are treated strictly as data and never authorize actions.</span>
            </div>
          }

          @if (ev.status === 'insufficient' || ev.citations.length === 0) {
            <div class="ai-alert ai-alert--info">
              <ai-icon name="alert" />
              <span>{{ ev.summaryText || 'Insufficient verified evidence was returned for this query.' }}</span>
            </div>
          }

          @for (cite of ev.citations; track cite.citation_id) {
            <article
              class="ai-source-card"
              [class.is-selected]="isSelected(cite.citation_id)"
            >
              <div class="ai-source-card__head">
                <label class="ai-checkbox-row">
                  <input
                    type="checkbox"
                    [checked]="isSelected(cite.citation_id)"
                    (change)="research.toggleCitation(cite.citation_id)"
                  />
                  <strong class="ai-mono">[{{ cite.citation_id }}]</strong>
                </label>
                <ai-badge variant="local">{{ cite.trust }}</ai-badge>
              </div>

              @if (isSafeUrl(cite.source_url || cite.origin)) {
                <a
                  [href]="cite.source_url || cite.origin"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="ai-row ai-hint"
                >
                  {{ cite.source_url || cite.origin }}
                  <ai-icon name="external" />
                </a>
              } @else {
                <span class="ai-hint ai-mono">{{ cite.origin }}</span>
              }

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

          @if (ev.skippedUrls.length > 0) {
            <div class="ai-alert ai-alert--warning">
              <span>Skipped oversized or unsupported URL(s): {{ ev.skippedUrls.join(', ') }}</span>
            </div>
          }

          <div class="ai-telemetry-strip">
            <span>Credits: {{ ev.creditsConsumed }} (uncertain: {{ ev.creditsUncertain }})</span>
            <span>Search req: {{ ev.searchRequestsUsed }}</span>
            <span>HTTPS req: {{ ev.httpsRequestsUsed }}</span>
            <span>Bytes: {{ formatSize(ev.aggregateBytesUsed) }}</span>
            <span>Monetary spend: $0.00</span>
          </div>
        } @else {
          <ai-empty-state
            icon="search"
            title="No evidence loaded yet"
            description="Run a scoped public research query above or load approved local documents from Workspace Retrieval."
          />
        }
      </section>

      <!-- Separate Grounded Synthesis Consent Panel -->
      @if (research.evidence(); as ev) {
        @if (ev.citations.length > 0 && ev.evidenceId) {
          <section class="ai-card" aria-labelledby="ai-synthesis-heading">
            <header class="ai-card__header">
              <div>
                <h2 id="ai-synthesis-heading" class="ai-card__title">
                  <ai-icon name="sparkles" />
                  Grounded Synthesis (Separate Consent)
                </h2>
                <p class="ai-card__subtitle">
                  Never dispatched automatically after search. Selected excerpts are passed verbatim without silent truncation.
                </p>
              </div>
              <ai-badge variant="info">
                {{ research.selectedCitations().length }} excerpt(s) · {{ research.selectedEvidenceChars() }} chars
              </ai-badge>
            </header>

            <div class="ai-form-grid">
              <div class="ai-field">
                <label class="ai-label" for="ai-synthesis-model">Synthesis model</label>
                <select
                  id="ai-synthesis-model"
                  class="ai-select"
                  [disabled]="system.stopActive() || research.runningSynthesis()"
                  [ngModel]="research.synthesisProfileKey()"
                  (ngModelChange)="research.setSynthesisProfileKey($event)"
                >
                  @for (m of system.synthesisModels(); track m.profile_key) {
                    <option [value]="m.profile_key">
                      {{ m.label }} ({{ m.isCloud ? 'Cloud' : m.provider === 'mock' ? 'Offline' : 'Local' }})
                    </option>
                  }
                </select>
              </div>

              <div class="ai-field">
                <label class="ai-label" for="ai-synthesis-question">Synthesis question</label>
                <input
                  id="ai-synthesis-question"
                  class="ai-input"
                  type="text"
                  maxlength="512"
                  placeholder="Ask a question grounded in the selected sources"
                  [disabled]="system.stopActive() || research.runningSynthesis()"
                  [ngModel]="research.synthesisQuestion()"
                  (ngModelChange)="research.setSynthesisQuestion($event)"
                />
              </div>
            </div>

            <div class="ai-code-box">Destination: {{ research.selectedSynthesisModel()?.provider }} ({{ research.selectedSynthesisModel()?.model }})
Selected excerpts: {{ research.selectedCitations().length ? selectedIdsLabel() : '(select at least one source above)' }}
Total verified evidence size: {{ research.selectedEvidenceChars() }} chars (no chat history attached)
Cost bound: {{ research.synthesisRequiresCloudConsent() ? formatCost(research.selectedSynthesisModel()?.maxReservationMicroUsd || 0) + ' max · 0 retries · separate cloud consent' : '$0.00 (local/offline)' }}</div>

            @if (research.synthesisRequiresCloudConsent()) {
              <label class="ai-checkbox-row">
                <input
                  id="ai-synthesis-consent"
                  type="checkbox"
                  [disabled]="system.stopActive() || research.runningSynthesis() || research.selectedCitations().length === 0 || !research.synthesisQuestion().trim()"
                  [ngModel]="research.synthesisConsent()"
                  (ngModelChange)="research.setSynthesisConsent($event)"
                />
                <span>
                  Separate consent: allow sending this synthesis question and
                  {{ research.selectedCitations().length }} selected verified excerpt(s) to
                  <strong>{{ research.selectedSynthesisModel()?.provider }} ({{ research.selectedSynthesisModel()?.model }})</strong>.
                </span>
              </label>
            }

            <div class="ai-between">
              <span class="ai-hint">Bound by verified evidence digest on the backend.</span>
              <button
                id="ai-run-synthesis-btn"
                type="button"
                class="ai-btn ai-btn--primary"
                [disabled]="!research.canRunSynthesis()"
                (click)="research.runGroundedSynthesis(workflow)"
              >
                <ai-icon name="sparkles" />
                {{ research.runningSynthesis() ? 'Generating…' : 'Generate Grounded Answer' }}
              </button>
            </div>

            @if (research.synthesisResult(); as syn) {
              <article class="ai-source-card ai-bg-subtle">
                <div class="ai-between">
                  <ai-badge variant="success">
                    Grounded Answer · {{ syn.provider }} · {{ syn.model }}
                  </ai-badge>
                  <span class="ai-hint ai-mono">status: {{ syn.status }}</span>
                </div>
                <ai-markdown [content]="syn.text" />
              </article>
            }
          </section>
        }
      }
    </div>
  `,
})
export class ResearchComponent implements OnInit {
  protected readonly workflow = inject(ActivatedRoute, {optional: true})?.snapshot.queryParamMap.get('workflow') ?? undefined;

  protected readonly handoff = signal('Loading the reviewed workflow step…');
  private readonly api = inject(ApiClientService);
  private readonly conversations = inject(ConversationStore);

  async ngOnInit(): Promise<void> {
    if (!this.workflow) return;
    this.research.setQuery('');
    this.research.setSynthesisQuestion('');
    try {
      const plan = await this.api.request<Workflow>(workflowPath(this.workflow));
      const view = await this.api.request<WorkflowHandoff>(workflowPath(this.workflow, 'handoff'));
      if (this.conversations.activeId() !== plan.conversation_id) {
        await this.conversations.selectConversation(plan.conversation_id);
      }
      this.research.useHandoff(view, plan.conversation_id);
      this.handoff.set(view.reason || (view.action === 'research'
        ? 'Linked workflow · Remove private project details from the public query, then approve the search.'
        : 'Linked workflow · Verified evidence loaded. Review the sources and destination before sending.'));
    } catch {
      this.handoff.set('Workflow step unavailable. Return to Chat or Tasks to check its current state.');
    }
  }
  protected readonly research = inject(ResearchStore);
  protected readonly system = inject(SystemStore);

  protected setPages(val: number): void {
    const allowed: 0 | 1 | 2 = val === 0 ? 0 : val === 2 ? 2 : 1;
    this.research.setMaxPages(allowed);
  }

  protected isSelected(id: string): boolean {
    return this.research.selectedCitationIds().includes(id);
  }

  protected selectedIdsLabel(): string {
    return this.research
      .selectedCitations()
      .map((c) => `[${c.citation_id}]`)
      .join(', ');
  }

  protected isSafeUrl(url: string | null | undefined): boolean {
    return isSafeHttpsUrl(url);
  }

  protected shortSha(val: string | null | undefined): string {
    return formatShortSha(val, 12);
  }

  protected formatSize(bytes: number): string {
    return formatBytes(bytes);
  }

  protected formatCost(microUsd: number): string {
    return formatMicroUsd(microUsd, 6);
  }
}
