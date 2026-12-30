import { Component, DestroyRef, computed, effect, inject, input, linkedSignal, output, signal, untracked } from '@angular/core';
import { Refusal } from '../client';
import { ConversationDetail, PhoneModelOption, PhoneModelsResponse } from '../models';
import { formatMicroUsd } from '../safe-text';
import { JsonObject } from '../signing';
import { ResearchApprovalComponent, ResearchGrant, ResearchRequest } from './research-approval.component';
import { Steps, WorkClient } from './work-client';

export interface Source {
  citation_id: string;
  trust: string;
}

/** What a reviewed workflow step gives to the next one. */
export interface ResearchHandoff {
  action: string;
  query: string;
  origins: string[];
  evidence_id: string | null;
  question: string;
  profile_key: string | null;
  citations: Source[];
  selected_citation_ids: string[];
}

interface Found {
  status: string;
  evidence_id: string | null;
  citations: Source[];
}

interface Summary {
  model: PhoneModelOption;
  sources: { evidence_id: string; citation_ids: string[]; question: string; expected_revision: number };
}

interface SummaryGrant {
  consent_id: string;
  synthesis_digest: string;
  provider: string;
  model: string;
  max_reservation_micro_usd: number;
  citation_ids: string[];
}

/** One basic search costs one credit. The laptop allows no other search. */
const MAX_CREDITS = 1;
/** The laptop accepts the fingerprint of the first step for 60 seconds. */
const COVERED_MS = 50_000;
const ORIGINS = 'https://docs.python.org\nhttps://peps.python.org';
const MOCK: PhoneModelOption = {
  profile_key: 'mock', provider: 'mock', model: 'fixture', label: 'Offline mock model', kind: 'mock',
  max_reservation_micro_usd: 0, price_expired: false, price_expires_at: null,
};
const lines = (text: string): string[] => text.split(/[\s,]+/).filter(Boolean);

/** Search the web or the workspace, and let a model summarise chosen sources. */
@Component({
  selector: 'ph-research-work',
  standalone: true,
  imports: [ResearchApprovalComponent],
  template: `
    @if (request(); as asked) {
      <ph-research-approval [request]="asked" [maxCredits]="credits" [grant]="grant()"
        (authorize)="authorize($event)" (run)="run($event)" (dismissed)="dismiss()" />
    } @else if (review(); as summary) {
      <section class="ph-review" role="dialog" aria-labelledby="ph-summary-title">
        <h3 id="ph-summary-title" class="ai-card__title">Review the summary request</h3>
        <p>{{ summary.model.kind === 'cloud' ? 'Send the text of these sources to' : 'Summarise on the laptop with' }}
          {{ summary.model.provider }} · {{ summary.model.model }}</p>
        <p>Limit {{ money(summary.model.max_reservation_micro_usd) }}
          ({{ summary.model.max_reservation_micro_usd }} micro-USD)</p>
        <p class="ph-review__msg">{{ summary.sources.question }}</p>
        <p>Sources {{ summary.sources.citation_ids.join(', ') }} of evidence {{ summary.sources.evidence_id }}</p>
        <p>Conversation revision {{ summary.sources.expected_revision }}</p>
        <div class="ph-stop-actions">
          <button type="button" class="ai-btn" [disabled]="work.busy()" (click)="summarise(summary)">
            Confirm with fingerprint</button>
          <button type="button" class="ai-btn" (click)="dismiss()">Cancel</button>
        </div>
      </section>
    } @else {
      @if (searching()) {
        <section class="ph-review">
          <h3 class="ai-card__title">Search the web</h3>
          <button type="button" class="ai-btn" [disabled]="work.busy()" (click)="verify()">
            Check the search account with fingerprint</button>
          @if (account(); as text) { <p role="status">{{ text }}</p> }
          <label class="ai-label" for="ph-query">Search text</label>
          <input id="ph-query" class="ai-input" maxlength="256" #terms [value]="query()"
            (input)="query.set(terms.value)" />
          <label class="ai-label" for="ph-origins">Pages may be read from</label>
          <textarea id="ph-origins" class="ai-textarea" #places [value]="origins()"
            (input)="origins.set(places.value)"></textarea>
          <label class="ai-label" for="ph-domains">Search only these domains (optional)</label>
          <input id="ph-domains" class="ai-input" #sites [value]="domains()" (input)="domains.set(sites.value)" />
          <button type="button" class="ai-btn" [disabled]="work.busy() || !query().trim()" (click)="prepare()">
            Review search</button>
          @if (!workflow()) {
            <button type="button" class="ai-btn" [disabled]="work.busy() || !query().trim()" (click)="retrieve()">
              Search the workspace instead</button>
          }
        </section>
      }
      @if (evidence(); as found) {
        <section class="ph-review">
          <h3 class="ai-card__title">Summarise {{ found.citations.length }} sources</h3>
          <label class="ai-label" for="ph-question">Question</label>
          <textarea id="ph-question" class="ai-textarea" maxlength="512" #ask [value]="question()"
            (input)="question.set(ask.value)"></textarea>
          <label class="ai-label" for="ph-summary-model">Model</label>
          <select id="ph-summary-model" class="ai-select" #choice [disabled]="!!handoff()?.profile_key"
            (change)="profile.set(choice.value)">
            <option value="" [selected]="!profile()">Choose a model</option>
            @for (item of options(); track item.profile_key) {
              <option [value]="item.profile_key" [selected]="item.profile_key === profile()">{{ item.label }}</option>
            }
          </select>
          <button type="button" class="ai-btn" [disabled]="work.busy() || !question().trim() || !profile()"
            (click)="reviewSummary(found)">Review summary</button>
        </section>
      }
    }
  `,
})
export class ResearchWorkComponent {
  protected readonly work = inject(WorkClient);
  private readonly gone = inject(DestroyRef);
  readonly chat = input.required<string>();
  readonly models = input<readonly PhoneModelOption[]>([]);
  readonly mock = input(false);
  /** Both are given together, for the waiting step of a workflow. */
  readonly workflow = input('');
  readonly handoff = input<ResearchHandoff | null>(null);
  readonly changed = output<void>();

  readonly credits = MAX_CREDITS;
  readonly money = formatMicroUsd;
  readonly account = signal('');
  readonly query = linkedSignal(() => this.handoff()?.query ?? '');
  readonly origins = linkedSignal(() => this.handoff()?.origins.join('\n') || ORIGINS);
  readonly domains = signal('');
  readonly question = linkedSignal(() => this.handoff()?.question ?? '');
  readonly profile = linkedSignal(() => this.handoff()?.profile_key ?? '');
  readonly request = signal<ResearchRequest | null>(null);
  readonly grant = signal<ResearchGrant | null>(null);
  readonly review = signal<Summary | null>(null);
  readonly options = computed(() => (this.mock() ? [MOCK, ...this.models()] : this.models()));
  readonly searching = computed(() => (this.handoff()?.action ?? 'research') === 'research');
  readonly evidence = linkedSignal<{ id: string; citations: Source[] } | null>(() => {
    const step = this.handoff();
    return step?.evidence_id ? { id: step.evidence_id, citations: step.citations } : null;
  });
  private scan: { token: string; until: number } | null = null;

  constructor() {
    effect((onCleanup) => {
      if (!this.request() && !this.review()) return;
      onCleanup(untracked(() => this.work.layer(() => this.dismiss())));
    });
  }

  private params(): JsonObject {
    return { conversation_id: this.chat(), ...(this.workflow() ? { workflow_id: this.workflow() } : {}) };
  }

  private async revision(steps: Steps): Promise<number> {
    const chat = await steps.read<ConversationDetail>('chats.read', { conversation_id: this.chat(), limit: 1 });
    return chat.revision;
  }

  /** Closes the review on the screen, and only that. Nothing is sent. */
  dismiss(): void {
    this.work.abandon();
    if (this.request()) this.clear();
    else this.review.set(null);
  }

  clear(): void {
    this.scan = null;
    this.request.set(null);
    this.grant.set(null);
  }

  private done(): void {
    if (!this.gone.destroyed) this.changed.emit();
  }

  async verify(): Promise<void> {
    this.account.set('');
    await this.work.act(async (steps) => {
      const token = await steps.scan('research.verify_account', {}, {});
      const usage = await steps.send<{ verified: boolean; free_tier_eligible: boolean; remaining_credits: number }>(
        'research.verify_account', {}, {}, token);
      this.account.set(usage.verified && usage.free_tier_eligible
        ? `Free search account confirmed. ${usage.remaining_credits} credits left.`
        : 'The laptop did not confirm a free search account.');
    });
  }

  async prepare(): Promise<void> {
    this.clear();
    await this.work.act(async (steps) => {
      this.request.set({
        query: this.query().trim(),
        expected_revision: await this.revision(steps),
        allowed_domains: lines(this.domains()),
        allowed_origins: lines(this.origins()),
        max_search_results: 3,
        max_pages_to_fetch: 1,
        max_https_requests: 2,
      });
    });
  }

  async authorize(asked: ResearchRequest & { confirmed: true }): Promise<void> {
    const params = this.params();
    const worked = await this.work.act(async (steps) => {
      const token = await steps.scan('research.authorize', params, { ...asked });
      const until = Date.now() + COVERED_MS;
      const grant = await steps.send<ResearchGrant>('research.authorize', params, { ...asked }, token);
      this.scan = { token, until };
      this.grant.set(grant);
    });
    if (!worked) this.clear();
  }

  async run(asked: Omit<ResearchRequest, 'max_https_requests'> &
      Pick<ResearchGrant, 'approval_ref' | 'binding_digest'>): Promise<void> {
    const params = this.params();
    const covered = this.scan && Date.now() < this.scan.until ? this.scan.token : '';
    this.scan = null;
    let found: Found | null = null;
    await this.work.act(async (steps) => {
      const token = covered || (await steps.scan('research.run', params, { ...asked }));
      found = await steps.send<Found>('research.run', params, { ...asked }, token);
    });
    // An approved search counts once, so nothing of it is kept.
    this.clear();
    this.use(found);
    this.done();
  }

  async retrieve(): Promise<void> {
    let found: Found | null = null;
    const params = { conversation_id: this.chat() };
    await this.work.act(async (steps) => {
      const expected_revision = await this.revision(steps);
      found = await steps.send<Found>('chats.retrieve', params, { query: this.query().trim(), expected_revision });
    });
    this.use(found);
    this.done();
  }

  private use(found: Found | null): void {
    if (!found) return;
    if (!found.evidence_id || !found.citations.length) {
      this.work.say('No usable source was found.');
    } else if (!this.workflow()) {
      this.evidence.set({ id: found.evidence_id, citations: found.citations });
      this.question.set(this.query());
    }
  }

  async reviewSummary(found: { id: string; citations: Source[] }): Promise<void> {
    const question = this.question().trim();
    const key = this.profile();
    await this.work.act(async (steps) => {
      // The price is read again, because the owner approves exactly this one.
      const known = await steps.read<PhoneModelsResponse>('remote.models', {});
      const model = [...known.models, ...(known.mock ? [MOCK] : [])].find((item) => item.profile_key === key);
      if (!model) throw new Refusal('PROVIDER_UNAVAILABLE');
      const { citation_ids } = await steps.send<{ citation_ids: string[] }>(
        'research.select', { conversation_id: this.chat() }, { evidence_id: found.id, profile_key: key, question });
      const allowed = this.handoff()?.selected_citation_ids;
      const chosen = allowed ? citation_ids.filter((id) => allowed.includes(id)) : citation_ids;
      if (!chosen.length) throw new Refusal('INPUT_LIMIT');
      this.review.set({
        model,
        sources: {
          evidence_id: found.id, citation_ids: chosen, question, expected_revision: await this.revision(steps),
        },
      });
    });
  }

  async summarise({ model, sources }: Summary): Promise<void> {
    const params = this.params();
    let status = '';
    await this.work.act(async (steps) => {
      const run = async (body: JsonObject, token: string) => {
        ({ status } = await steps.send<Found>('research.synthesize', params, body, token));
      };
      const local = { ...sources, provider_profile: model.profile_key };
      if (model.kind !== 'cloud') {
        await run(local, await steps.scan('research.synthesize', params, local));
        return;
      }
      const asked = {
        ...sources, profile_key: model.profile_key, confirmed: true,
        max_reservation_micro_usd: model.max_reservation_micro_usd,
      };
      const token = await steps.scan('research.consent', params, asked);
      const grant = await steps.send<SummaryGrant>('research.consent', params, asked, token);
      const same = grant.provider === model.provider && grant.model === model.model &&
        grant.max_reservation_micro_usd === model.max_reservation_micro_usd &&
        JSON.stringify(grant.citation_ids) === JSON.stringify(sources.citation_ids);
      if (!same) throw new Refusal('CONSENT_MISMATCH');
      await run({ ...local, consent_id: grant.consent_id, synthesis_digest: grant.synthesis_digest }, token);
    });
    this.review.set(null);
    if (status && status !== 'answered') this.work.say(`The summary ended with status: ${status}.`);
    this.done();
  }
}
