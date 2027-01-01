import { Injectable, computed, inject, signal } from '@angular/core';
import { withActionKey } from '../api/action-key';
import { ApiClientService } from '../api/api-client.service';
import {
  ApiError,
  CitationView,
  FetchedPageView,
  ModelOption,
  ResearchSynthesisResponse,
  ResearchTurnResponse,
  RetrievalTurnResponse,
} from '../api/api.models';
import { WorkflowHandoff } from '../api/workflows';
import { parseCsv } from '../utils/format.util';
import { isSafeHttpsUrl } from '../utils/markdown.util';
import { ConversationStore } from './conversation.store';
import { SystemStore } from './system.store';
import { ToastStore } from './toast.store';

export interface ActiveEvidenceBundle {
  evidenceId: string;
  conversationId: string;
  sourceKind: 'workspace' | 'research';
  query: string;
  status: 'answered' | 'insufficient' | 'unavailable' | 'cancelled';
  summaryText: string;
  citations: CitationView[];
  fetchedPages: FetchedPageView[];
  skippedUrls: string[];
  injectionSignalsObserved: boolean;
  creditsConsumed: number;
  creditsUncertain: number;
  searchRequestsUsed: number;
  httpsRequestsUsed: number;
  aggregateBytesUsed: number;
  contextDigest: string | null;
}

@Injectable({ providedIn: 'root' })
export class ResearchStore {
  private readonly api = inject(ApiClientService);
  private readonly system = inject(SystemStore);
  private readonly conversations = inject(ConversationStore);
  private readonly toasts = inject(ToastStore);

  // Research form state
  private readonly _query = signal('');
  private readonly _originsText = signal('https://docs.python.org, https://peps.python.org');
  private readonly _domainsText = signal('');
  private readonly _maxPages = signal<0 | 1 | 2>(1);
  private readonly _researchConsent = signal(false);
  private readonly _verifying = signal(false);
  private readonly _runningResearch = signal(false);
  private readonly _runningWorkspace = signal(false);

  // Workspace retrieval form state
  private readonly _workspaceQuery = signal('');
  private readonly _workspaceSubpath = signal('');
  private readonly _workspaceMaxResults = signal(4);

  // Active evidence & separate grounded synthesis state
  private readonly _evidence = signal<ActiveEvidenceBundle | null>(null);
  private readonly _selectedCitationIds = signal<string[]>([]);
  private readonly _synthesisProfileKey = signal('mock');
  private readonly _synthesisQuestion = signal('');
  private readonly _synthesisConsent = signal(false);
  private readonly _runningSynthesis = signal(false);
  private readonly _synthesisResult = signal<ResearchSynthesisResponse | null>(null);
  // Until the owner changes the selection, the server chooses it for the model and question.
  private readonly _automatic = signal(true);
  private readonly _selecting = signal(false);
  private readonly _selectionNote = signal('');
  private readonly _lastError = signal<string | null>(null);

  private activeAbort: AbortController | null = null;
  private selectionTicket = 0;

  readonly query = this._query.asReadonly();
  readonly originsText = this._originsText.asReadonly();
  readonly domainsText = this._domainsText.asReadonly();
  readonly maxPages = this._maxPages.asReadonly();
  readonly researchConsent = this._researchConsent.asReadonly();
  readonly verifying = this._verifying.asReadonly();
  readonly runningResearch = this._runningResearch.asReadonly();
  readonly runningWorkspace = this._runningWorkspace.asReadonly();

  readonly workspaceQuery = this._workspaceQuery.asReadonly();
  readonly workspaceSubpath = this._workspaceSubpath.asReadonly();
  readonly workspaceMaxResults = this._workspaceMaxResults.asReadonly();

  readonly evidence = this._evidence.asReadonly();
  readonly selectedCitationIds = this._selectedCitationIds.asReadonly();
  readonly selecting = this._selecting.asReadonly();
  readonly selectionNote = this._selectionNote.asReadonly();
  readonly synthesisProfileKey = this._synthesisProfileKey.asReadonly();
  readonly synthesisQuestion = this._synthesisQuestion.asReadonly();
  readonly synthesisConsent = this._synthesisConsent.asReadonly();
  readonly runningSynthesis = this._runningSynthesis.asReadonly();
  readonly synthesisResult = this._synthesisResult.asReadonly();
  readonly lastError = this._lastError.asReadonly();

  readonly parsedOrigins = computed(() =>
    parseCsv(this._originsText()).filter((origin) => isSafeHttpsUrl(origin)),
  );

  readonly parsedDomains = computed(() =>
    parseCsv(this._domainsText()).map((d) => d.toLowerCase()),
  );

  readonly maxHttpsRequests = computed(() => {
    const pages = this._maxPages();
    return pages === 0 ? 0 : Math.min(3, pages + 1);
  });

  readonly tavilyEligible = computed(() =>
    Boolean(this.system.tavilyAccount()?.free_tier_eligible),
  );

  readonly canAuthorizeResearch = computed(
    () =>
      !this.system.stopActive() &&
      !this._runningResearch() &&
      this.system.publicResearchConfigured() &&
      this.tavilyEligible() &&
      this._query().trim().length > 0 &&
      this.parsedOrigins().length > 0 &&
      this._researchConsent(),
  );

  readonly selectedCitations = computed(() => {
    const bundle = this._evidence();
    if (!bundle) return [];
    const chosen = new Set(this._selectedCitationIds());
    return bundle.citations.filter((c) => chosen.has(c.citation_id));
  });

  readonly selectedEvidenceChars = computed(() =>
    this.selectedCitations().reduce((sum, c) => sum + String(c.excerpt ?? '').length, 0),
  );

  readonly selectedSynthesisModel = computed<ModelOption | null>(() => {
    const key = this._synthesisProfileKey();
    return this.system.synthesisModels().find((m) => m.profile_key === key) ?? null;
  });

  readonly synthesisRequiresCloudConsent = computed(() =>
    Boolean(this.selectedSynthesisModel()?.isCloud),
  );

  readonly canRunSynthesis = computed(() => {
    const bundle = this._evidence();
    const model = this.selectedSynthesisModel();
    if (this.system.stopActive() || this._runningSynthesis() || !bundle?.evidenceId || !model) {
      return false;
    }
    if (this._selecting() || this.selectedCitations().length === 0 || !this._synthesisQuestion().trim()) return false;
    if (model.isCloud && !this._synthesisConsent()) return false;
    return true;
  });

  setQuery(value: string): void {
    this._query.set(value);
    this._researchConsent.set(false);
  }

  setOriginsText(value: string): void {
    this._originsText.set(value);
    this._researchConsent.set(false);
  }

  setDomainsText(value: string): void {
    this._domainsText.set(value);
    this._researchConsent.set(false);
  }

  setMaxPages(pages: 0 | 1 | 2): void {
    this._maxPages.set(pages);
    this._researchConsent.set(false);
  }

  setResearchConsent(checked: boolean): void {
    this._researchConsent.set(checked);
  }

  setWorkspaceQuery(value: string): void {
    this._workspaceQuery.set(value);
  }

  setWorkspaceSubpath(value: string): void {
    this._workspaceSubpath.set(value);
  }

  setWorkspaceMaxResults(n: number): void {
    const clamped = Math.min(6, Math.max(1, Math.round(n)));
    this._workspaceMaxResults.set(clamped);
  }

  /** Same choice as the workflow. A choice that is out of date can never be sent. */
  async selectAutomatically(delayMs = 0): Promise<void> {
    const ticket = this.cancelSelection();
    this._automatic.set(true);
    const bundle = this._evidence();
    const question = this._synthesisQuestion().trim();
    if (!bundle?.evidenceId || !question) return;
    this._selecting.set(true);
    if (delayMs) await new Promise((done) => setTimeout(done, delayMs));
    if (ticket !== this.selectionTicket) return;
    let ids: string[] = [];
    let note = '';
    try {
      const chosen = await this.api.selectSynthesisSources(bundle.conversationId, {
        evidence_id: bundle.evidenceId,
        profile_key: this._synthesisProfileKey(),
        question,
      });
      ids = chosen.citation_ids;
      note = ids.length ? '' : 'No source fits this model. Shorten the question or choose a larger model.';
    } catch {
      note = 'Sources could not be selected automatically. Select them yourself.';
    }
    if (ticket !== this.selectionTicket) return;
    this._selectedCitationIds.set(ids);
    this._selectionNote.set(note);
    this._synthesisConsent.set(false);
    this._selecting.set(false);
  }

  private cancelSelection(): number {
    this._selecting.set(false);
    this._selectionNote.set('');
    return ++this.selectionTicket;
  }

  private selectManually(): void {
    this.cancelSelection();
    this._automatic.set(false);
  }

  toggleCitation(citationId: string): void {
    this.selectManually();
    this._selectedCitationIds.update((ids) =>
      ids.includes(citationId) ? ids.filter((x) => x !== citationId) : [...ids, citationId],
    );
    // Any change to selected evidence invalidates prior synthesis consent
    this._synthesisConsent.set(false);
  }

  selectAllCitations(selected: boolean): void {
    const bundle = this._evidence();
    if (!bundle) return;
    this.selectManually();
    this._selectedCitationIds.set(selected ? bundle.citations.map((c) => c.citation_id) : []);
    this._synthesisConsent.set(false);
  }

  setSynthesisProfileKey(key: string): void {
    this._synthesisProfileKey.set(key);
    this._synthesisConsent.set(false);
    if (this._automatic()) void this.selectAutomatically();
  }

  setSynthesisQuestion(q: string): void {
    this._synthesisQuestion.set(q);
    this._synthesisConsent.set(false);
    if (this._automatic()) void this.selectAutomatically(300);
  }

  setSynthesisConsent(checked: boolean): void {
    this._synthesisConsent.set(checked);
  }

  async verifyTavily(): Promise<boolean> {
    if (this.system.stopActive() || this._verifying()) return false;
    this._verifying.set(true);
    this._lastError.set(null);
    try {
      const account = await withActionKey((key) => this.api.verifyTavilyAccount(key));
      this.system.setTavilyAccount(account);
      this.toasts.push(
        account.free_tier_eligible
          ? `Tavily free tier verified (${account.remaining_credits} credits left, PAYG off).`
          : `Tavily ineligible: ${account.ineligible_reason ?? 'Researcher free tier required.'}`,
        account.free_tier_eligible ? 'success' : 'warning',
      );
      return account.free_tier_eligible;
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Unable to verify Tavily account.';
      this._lastError.set(msg);
      this.toasts.push(msg, 'error');
      return false;
    } finally {
      this._verifying.set(false);
    }
  }

  async runWorkspaceRetrieval(): Promise<RetrievalTurnResponse | null> {
    const query = this._workspaceQuery().trim();
    if (!query || this.system.stopActive() || this._runningWorkspace()) return null;

    this._runningWorkspace.set(true);
    this._lastError.set(null);
    const controller = new AbortController();
    this.activeAbort = controller;

    try {
      const active = await this.conversations.ensureActiveConversation();
      if (!active) return null;

      const subpath = this._workspaceSubpath().trim();
      const body = {
        query,
        expected_revision: active.revision,
        ...(subpath ? { subpath } : {}),
        max_results: this._workspaceMaxResults(),
      };
      const result = await withActionKey((key) =>
        this.api.retrieveWorkspace(active.id, body, controller.signal, key),
      );

      this.setEvidenceFromWorkspace(active.id, query, result);
      await this.conversations.refreshActive(active.id).catch(() => null);
      this.toasts.push(
        result.status === 'answered'
          ? `Workspace retrieval complete (${result.citations.length} source(s), $0.00).`
          : result.text,
        result.status === 'answered' ? 'success' : 'warning',
      );
      return result;
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Workspace retrieval failed.';
      this._lastError.set(msg);
      this.toasts.push(msg, 'error');
      return null;
    } finally {
      if (this.activeAbort === controller) this.activeAbort = null;
      this._runningWorkspace.set(false);
    }
  }

  /**
   * Executes single-use Tavily free-tier research ONLY.
   * NEVER automatically dispatches paid synthesis afterwards.
   */
  async runPublicResearch(workflow?: string): Promise<ResearchTurnResponse | null> {
    if (!this.canAuthorizeResearch()) return null;

    const query = this._query().trim();
    const origins = this.parsedOrigins();
    const domains = this.parsedDomains();
    const maxPages = this._maxPages();
    const maxHttps = this.maxHttpsRequests();

    this._runningResearch.set(true);
    this._lastError.set(null);
    this._synthesisResult.set(null);
    const controller = new AbortController();
    this.activeAbort = controller;

    try {
      const active = await this.conversations.ensureActiveConversation();
      if (!active) return null;

      const auth = await this.api.authorizeResearch(
        active.id,
        {
          query,
          expected_revision: active.revision,
          allowed_domains: domains,
          allowed_origins: origins,
          max_search_results: 3,
          max_pages_to_fetch: maxPages,
          max_https_requests: maxHttps,
          confirmed: true,
        },
        controller.signal,
      );

      const result = await this.api.executeResearch(
        active.id,
        {
          approval_ref: auth.approval_ref,
          binding_digest: auth.binding_digest,
          query: auth.query,
          expected_revision: active.revision,
          allowed_domains: auth.allowed_domains,
          allowed_origins: origins,
          max_search_results: 3,
          max_pages_to_fetch: maxPages,
        },
        controller.signal,
        workflow,
      );

      if (result.tavily_account) {
        this.system.setTavilyAccount(result.tavily_account);
      }

      this._evidence.set({
        evidenceId: result.evidence_id ?? '',
        conversationId: active.id,
        sourceKind: 'research',
        query,
        status: result.status,
        summaryText: result.text,
        citations: result.citations,
        fetchedPages: result.fetched_pages,
        skippedUrls: result.skipped_urls,
        injectionSignalsObserved: result.injection_signals_observed,
        creditsConsumed: result.credits_consumed,
        creditsUncertain: result.credits_uncertain,
        searchRequestsUsed: result.search_requests_used,
        httpsRequestsUsed: result.https_requests_used,
        aggregateBytesUsed: result.aggregate_bytes_used,
        contextDigest: result.context_digest,
      });
      this._selectedCitationIds.set([]);
      this._synthesisQuestion.set(query);
      this._synthesisConsent.set(false);
      await this.selectAutomatically();

      await this.conversations.refreshActive(active.id).catch(() => null);
      void this.system.refreshStatus();

      this.toasts.push(
        `Research complete: ${result.citations.length} source(s), ${result.credits_consumed} free credit(s), $0.00 spend.`,
        result.status === 'answered' ? 'success' : 'warning',
      );
      return result;
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Public research failed.';
      this._lastError.set(msg);
      this.toasts.push(msg, 'error');
      return null;
    } finally {
      this._researchConsent.set(false);
      if (this.activeAbort === controller) this.activeAbort = null;
      this._runningResearch.set(false);
    }
  }

  async runGroundedSynthesis(workflow?: string): Promise<ResearchSynthesisResponse | null> {
    if (!this.canRunSynthesis()) return null;
    const bundle = this._evidence();
    const model = this.selectedSynthesisModel();
    const question = this._synthesisQuestion().trim();
    const citationIds = this.selectedCitations().map((c) => c.citation_id);
    if (!bundle || !model || !citationIds.length) return null;

    this._runningSynthesis.set(true);
    this._lastError.set(null);
    const controller = new AbortController();
    this.activeAbort = controller;

    try {
      const active = await this.conversations.refreshActive(bundle.conversationId);
      if (!active) return null;

      let consentId: string | undefined;
      let synthesisDigest: string | undefined;

      if (model.isCloud) {
        const consent = await this.api.requestSynthesisConsent(
          active.id,
          {
            evidence_id: bundle.evidenceId,
            citation_ids: citationIds,
            profile_key: model.profile_key,
            question,
            expected_revision: active.revision,
            confirmed: true,
          },
          controller.signal,
        );
        consentId = consent.consent_id;
        synthesisDigest = consent.synthesis_digest;
      }

      const result = await this.api.executeSynthesis(
        active.id,
        {
          evidence_id: bundle.evidenceId,
          citation_ids: citationIds,
          question,
          expected_revision: active.revision,
          provider_profile: model.profile_key,
          ...(consentId && synthesisDigest
            ? { consent_id: consentId, synthesis_digest: synthesisDigest }
            : {}),
        },
        controller.signal,
        workflow,
      );

      this._synthesisResult.set(result);
      await this.conversations.refreshActive(active.id).catch(() => null);
      void this.system.refreshStatus();
      this.toasts.push(
        `Grounded answer complete (${result.provider ?? model.provider} · ${result.model ?? model.model}).`,
        'success',
      );
      return result;
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Grounded synthesis failed.';
      this._lastError.set(msg);
      this.toasts.push(msg, 'error');
      return null;
    } finally {
      this._synthesisConsent.set(false);
      if (this.activeAbort === controller) this.activeAbort = null;
      this._runningSynthesis.set(false);
    }
  }

  private setEvidenceFromWorkspace(
    conversationId: string,
    query: string,
    result: RetrievalTurnResponse,
  ): void {
    this._synthesisResult.set(null);
    this._evidence.set({
      evidenceId: result.evidence_id ?? '',
      conversationId,
      sourceKind: 'workspace',
      query,
      status: result.status,
      summaryText: result.text,
      citations: result.citations,
      fetchedPages: [],
      skippedUrls: [],
      injectionSignalsObserved: result.injection_signals_observed,
      creditsConsumed: 0,
      creditsUncertain: 0,
      searchRequestsUsed: 0,
      httpsRequestsUsed: 0,
      aggregateBytesUsed: 0,
      contextDigest: result.context_digest,
    });
    this._selectedCitationIds.set([]);
    this._synthesisQuestion.set(query);
    this._synthesisConsent.set(false);
    void this.selectAutomatically();
  }

  /** Prefill from a server-validated handoff. Every consent still starts unset. */
  useHandoff(view: WorkflowHandoff, conversationId: string): void {
    if (view.action === 'research') {
      this.setQuery(view.query);
      this.setOriginsText(view.origins.join(', '));
      this.setDomainsText('');
      return;
    }
    if (view.action !== 'synthesize' || !view.evidence_id) return;
    this._synthesisResult.set(null);
    this._evidence.set({
      evidenceId: view.evidence_id,
      conversationId,
      sourceKind: 'research',
      query: view.question,
      status: 'answered',
      summaryText: '',
      citations: view.citations,
      fetchedPages: [],
      skippedUrls: [],
      injectionSignalsObserved: false,
      creditsConsumed: 0,
      creditsUncertain: 0,
      searchRequestsUsed: 0,
      httpsRequestsUsed: 0,
      aggregateBytesUsed: 0,
      contextDigest: null,
    });
    this.cancelSelection();
    this._automatic.set(true);
    this._selectedCitationIds.set([...view.selected_citation_ids]);
    if (view.profile_key) this._synthesisProfileKey.set(view.profile_key);
    this._synthesisQuestion.set(view.question);
    this._synthesisConsent.set(false);
    // Without a model in the plan, the choice depends on the one selected here.
    if (!view.profile_key) void this.selectAutomatically();
  }

  abortActive(): void {
    this.activeAbort?.abort();
    this.activeAbort = null;
  }

  clearEvidence(): void {
    this.cancelSelection();
    this._evidence.set(null);
    this._selectedCitationIds.set([]);
    this._synthesisConsent.set(false);
    this._synthesisResult.set(null);
  }

  reset(): void {
    this.abortActive();
    this.clearEvidence();
    this._query.set('');
    this._domainsText.set('');
    this._researchConsent.set(false);
    this._workspaceQuery.set('');
    this._workspaceSubpath.set('');
    this._lastError.set(null);
  }
}
