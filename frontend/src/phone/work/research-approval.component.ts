import { Component, computed, input, output, signal } from '@angular/core';
import { formatMicroUsd, isSafeHttpsUrl } from '../safe-text';

export interface ResearchRequest {
  query: string;
  expected_revision: number;
  allowed_domains: string[];
  allowed_origins: string[];
  max_search_results: number;
  max_pages_to_fetch: number;
  max_https_requests: number;
}

export interface ResearchGrant extends ResearchRequest {
  approval_ref: string;
  binding_digest: string;
  provider_id: 'tavily';
  max_search_requests: number;
  max_search_credits: number;
  monetary_micro_usd: 0;
  context_selection: string;
  expires_at: string;
}

@Component({
  selector: 'ph-research-approval',
  standalone: true,
  styles: ':host {display:block;min-width:0;overflow-wrap:anywhere} p {white-space:pre-wrap}',
  template: `
    <section class="ph-review">
      <h2 class="ph-title">Review public research</h2>
      @if (complete() && matches()) {
        <p>Send this search to Tavily</p>
        <p class="ph-review__msg">{{ request().query }}</p>
        <p>Conversation revision {{ request().expected_revision }}</p>
        <p>Search domains {{ request().allowed_domains.join(', ') || 'Unrestricted' }}</p>
        <p>Allowed page destinations</p>
        <ul>@for (origin of request().allowed_origins; track $index) { <li>{{ origin }}</li> }</ul>
        <p>Up to {{ request().max_search_results }} results,
          {{ request().max_pages_to_fetch }} pages and {{ request().max_https_requests }} HTTPS requests.</p>
        <p>Limit {{ maxCredits() }} search credits · {{ money(0) }}</p>
        @if (grant(); as issued) {
          <h3>Authorized search</h3>
          <p>{{ issued.context_selection }}</p>
          <p>{{ issued.max_search_requests }} search · Expires {{ issued.expires_at }}</p>
          <p>Fingerprint {{ issued.binding_digest }}</p>
          <p>Approval {{ issued.approval_ref }}</p>
        }
        <label><input type="checkbox" [checked]="reviewed() === snapshot()"
          (change)="reviewed.set(reviewed() === snapshot() ? '' : snapshot())">
          I reviewed the query, destinations and limits</label>
      } @else {
        <p>Missing or invalid details. Review on the laptop.</p>
      }
      <div class="ph-row">
        <button type="button" class="ai-btn" (click)="cancel()">Cancel</button>
        <button type="button" class="ai-btn" [disabled]="!complete() || !matches() || reviewed() !== snapshot()"
          (click)="approve()">{{ grant() ? 'Run reviewed search' : 'Approve research' }}</button>
      </div>
    </section>
  `,
})
export class ResearchApprovalComponent {
  readonly request = input.required<ResearchRequest>();
  readonly maxCredits = input.required<number>();
  readonly authorize = output<ResearchRequest & {confirmed: true}>();
  readonly grant = input<ResearchGrant | null>(null);
  readonly run = output<Omit<ResearchRequest, 'max_https_requests'> &
    Pick<ResearchGrant, 'approval_ref' | 'binding_digest'>>();
  readonly dismissed = output<void>();
  readonly money = formatMicroUsd;
  readonly reviewed = signal('');
  readonly snapshot = () => JSON.stringify([this.request(), this.maxCredits(), this.grant()]);
  matches(): boolean {
    const issued = this.grant();
    if (!issued) return true;
    const r = this.request();
    return issued.provider_id === 'tavily' && issued.monetary_micro_usd === 0 &&
      issued.max_search_requests === 1 && issued.max_search_credits === this.maxCredits() &&
      issued.expected_revision === r.expected_revision && issued.query === r.query &&
      issued.max_search_results === r.max_search_results &&
      issued.max_pages_to_fetch === r.max_pages_to_fetch &&
      issued.max_https_requests === (r.max_pages_to_fetch ? r.max_https_requests : 0) &&
      JSON.stringify(issued.allowed_domains) === JSON.stringify(r.allowed_domains) &&
      JSON.stringify(issued.allowed_origins) === JSON.stringify(r.max_pages_to_fetch ? r.allowed_origins : []) &&
      !!issued.context_selection?.trim() && Date.parse(issued.expires_at) > Date.now() &&
      /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(issued.approval_ref) &&
      /^[0-9a-f]{64}$/.test(issued.binding_digest);
  }
  readonly complete = computed(() => {
    const r = this.request();
    const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
    return !!r?.query?.trim() && count(r.expected_revision) && count(this.maxCredits()) &&
      this.maxCredits() > 0 && count(r.max_search_results) && r.max_search_results > 0 &&
      count(r.max_pages_to_fetch) && count(r.max_https_requests) &&
      r.max_https_requests >= r.max_pages_to_fetch && Array.isArray(r.allowed_domains) &&
      r.allowed_domains.every(d => typeof d === 'string' && !!d.trim()) &&
      Array.isArray(r.allowed_origins) && r.allowed_origins.length > 0 &&
      r.allowed_origins.every(d => isSafeHttpsUrl(d) && new URL(d).origin === d);
  });

  cancel(): void {
    this.reviewed.set('');
    this.dismissed.emit();
  }

  approve(): void {
    if (!this.complete() || !this.matches() || this.reviewed() !== this.snapshot()) return;
    this.reviewed.set('');
    const r = this.request();
    const grant = this.grant();
    if (grant) {
      this.run.emit({query: r.query, expected_revision: r.expected_revision,
        allowed_domains: [...r.allowed_domains], allowed_origins: [...r.allowed_origins],
        max_search_results: r.max_search_results, max_pages_to_fetch: r.max_pages_to_fetch,
        approval_ref: grant.approval_ref, binding_digest: grant.binding_digest});
      return;
    }
    this.authorize.emit({query: r.query, expected_revision: r.expected_revision,
      allowed_domains: [...r.allowed_domains], allowed_origins: [...r.allowed_origins],
      max_search_results: r.max_search_results, max_pages_to_fetch: r.max_pages_to_fetch,
      max_https_requests: r.max_https_requests, confirmed: true});
  }
}
