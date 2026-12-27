import { afterEveryRender, Component, effect, ElementRef, input, output, signal, viewChild } from '@angular/core';
import { formatMicroUsd } from '../safe-text';

export interface Review {
  task_id: string;
  approval_id: string;
  version: number;
  status: string;
  expires_at: string;
  laptop_only?: boolean;
  fingerprint?: string;
  review_digest?: string;
  review?: string;
}

export interface Change {
  path: string;
  kind: string;
  unified_diff: string;
}

export type Decision = {
  task_id: string;
  approval_id: string;
  expected_version: number;
} & ({decision: 'reject'} | {decision: 'approve'; fingerprint: string; review_digest: string});

const hash = /^[a-f0-9]{64}$/;
const text = (value: unknown): value is string => typeof value === 'string' && !!value.trim();

async function verified(item: Review): Promise<boolean> {
  if (!item.review || !item.fingerprint || !item.review_digest || item.laptop_only ||
      !hash.test(item.fingerprint) || !hash.test(item.review_digest) ||
      item.status !== 'PENDING' || !Number.isSafeInteger(item.version) || item.version < 1 ||
      !(Date.parse(item.expires_at) > Date.now())) return false;
  try {
    const data = JSON.parse(item.review);
    if (!text(item.task_id) || !text(item.approval_id) || data.task_id !== item.task_id ||
        data.approval_id !== item.approval_id || data.version !== item.version ||
        data.status !== item.status || data.fingerprint !== item.fingerprint ||
        data.expires_at !== item.expires_at || !text(data.action) || !text(data.workspace) ||
        !text(data.destination) || !Number.isSafeInteger(data.spend_cap_micro_usd) ||
        data.spend_cap_micro_usd < 0 || !Array.isArray(data.files) || !data.files.every(text) ||
        typeof data.diff !== 'string' || data.truncated || data.laptop_only) return false;
    if (data.stage === 'isolated_execution') {
      const limits = ['max_requests', 'max_input_tokens', 'max_output_tokens', 'timeout_seconds',
        'max_actual_input_tokens', 'max_admitted_input_tokens', 'max_total_output_tokens',
        'max_spend_cap_micro_usd', 'context_tokens', 'worst_case_run_micro_usd'];
      if (!limits.every(k => Number.isSafeInteger(data[k]) && data[k] > 0) ||
          data.risk_tier !== 'R3' || !data.files.length || !Array.isArray(data.context_files) ||
          !data.context_files.length || data.destination !== data.model || data.spend_cap_micro_usd < 1 ||
          !hash.test(data.context_sha256) || !hash.test(data.goal_sha256) || !text(data.workspace_id) ||
          data.workspace !== data.workspace_name || !text(data.verification_profile) ||
          !text(data.agent_id) || typeof data.simulated_provider !== 'boolean' ||
          data.allow_retries !== false || data.allow_fallback !== false ||
          data.allow_git_mutations !== false || data.allow_auto_apply !== false ||
          !data.context_files.every((file: Record<string, unknown>) =>
            text(file['path']) && ['editable','read_only'].includes(String(file['role'])) &&
            typeof file['included'] === 'boolean' && Number.isSafeInteger(file['size_bytes']) &&
            typeof file['reason'] === 'string' &&
            (file['sha256'] === null || hash.test(String(file['sha256']))))) return false;
    } else {
      const args = data.reviewed_args;
      const scope = args?.scope;
      if (data.stage || !text(data.step_id) || !text(data.tool_version) || !text(data.risk) ||
          !hash.test(data.workspace) || !hash.test(data.destination) ||
          data.workspace !== scope?.root_identity || data.destination !== scope?.target_identity ||
          !['workspace', 'git', 'indicator_fixture'].includes(scope.boundary) ||
          (scope.boundary === 'workspace' && !text(args.path)) ||
          (scope.boundary === 'indicator_fixture' && (!text(args.target) || !text(args.expected)))) return false;
    }
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(item.review));
    return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('') === item.review_digest;
  } catch {
    return false;
  }
}

@Component({
  selector: 'ph-approval',
  standalone: true,
  styles: `
    :host, section, pre { display: block; min-width: 0; max-width: 100%; overflow-wrap: anywhere; }
    section.ph-review { display: grid; grid-template-columns: minmax(0, 1fr); }
    pre { white-space: pre-wrap; tab-size: 2; overflow: auto; max-height: 55dvh; }
    pre.lines { white-space: pre; overflow-wrap: normal; }
    label { padding-block: var(--space-2); }
  `,
  template: `
    <section class="ph-review">
      <h2 class="ph-title">Review the action</h2>
      @if (changes().length) {
        <p>Review only. Apply or roll back on the laptop.</p>
        <button class="ai-btn" type="button" (click)="wrap.set(!wrap())">
          {{ wrap() ? 'Keep original lines' : 'Wrap long lines' }}
        </button>
        @for (file of changes(); track $index) {
          <h3>{{ file.kind }} · {{ file.path }}</h3>
          <pre tabindex="0" class="ph-review__msg" [class.lines]="!wrap()"
            [textContent]="file.unified_diff"></pre>
        }
      } @else if (item(); as record) {
        @if (current() && facts(); as info) {
          <h3>{{ info.action }}</h3>
          <p>Workspace {{ info.workspace }} · Destination {{ info.destination }}</p>
          <p>Limit {{ money(info.spend_cap_micro_usd) }}
            ({{ info.spend_cap_micro_usd }} micro-USD)</p>
          <p>Expires {{ record.expires_at }}</p>
          @if (info.stage === 'isolated_execution') {
            <p>Runs on a disposable copy. The diff is available after execution.</p>
          }
          <pre #full tabindex="0" class="ph-review__msg" [textContent]="record.review"
            (scroll)="atEnd.set(reachedEnd(full))"></pre>
          <label><input type="checkbox" [checked]="read()" [disabled]="!atEnd()"
            (change)="read.set(reachedEnd(full) && !read())"> I reviewed all details</label>
        } @else {
          <p role="status">Details unavailable or expired. Review on the laptop.</p>
        }
        <div class="ph-row">
          <button class="ai-btn" type="button" [disabled]="record.status !== 'PENDING' || sent()"
            (click)="decide(false)">Reject</button>
          <button class="ai-btn" type="button" [disabled]="!current() || !read() || sent()"
            (click)="decide(true)">Approve</button>
        </div>
      } @else {
        <p>Review on the laptop.</p>
      }
    </section>
  `,
})
export class ApprovalComponent {
  readonly item = input<Review | null>(null);
  readonly changes = input<readonly Change[]>([]);
  readonly decision = output<Decision>();
  readonly wrap = signal(true);
  readonly read = signal(false);
  readonly sent = signal(false);
  readonly atEnd = signal(false);
  readonly money = formatMicroUsd;
  private readonly checked = signal<string | null>(null);

  private readonly full = viewChild<ElementRef<HTMLElement>>('full');

  constructor() {
    afterEveryRender(() => {
      const body = this.full()?.nativeElement;
      this.atEnd.set(!!body && this.reachedEnd(body));
    });
    effect(onCleanup => {
      const item = this.item();
      const diff = this.changes();
      let live = true;
      this.checked.set(null);
      this.read.set(false);
      this.sent.set(false);
      this.atEnd.set(false);
      const key = JSON.stringify(item);
      let timer: ReturnType<typeof setTimeout> | undefined;
      if (item && !diff.length) {
        void verified(item).then(ok => {
          if (!ok || !live || key !== JSON.stringify(item)) return;
          this.checked.set(key);
          timer = setTimeout(() => this.checked.set(null),
            Math.min(2147483647, Math.max(0, Date.parse(item.expires_at) - Date.now())));
        });
      }
      onCleanup(() => { live = false; clearTimeout(timer); });
    });
  }

  current(): boolean {
    const item = this.item();
    return !!item && !this.changes().length && this.checked() === JSON.stringify(item)
      && Date.parse(item.expires_at) > Date.now();
  }

  facts() {
    return this.current() ? JSON.parse(this.item()!.review!) : null;
  }

  reachedEnd(pre: HTMLElement): boolean {
    return pre.scrollHeight <= pre.clientHeight + pre.scrollTop + 1;
  }

  decide(approve: boolean): void {
    const item = this.item();
    if (!item || this.sent() || this.changes().length || item.status !== 'PENDING' ||
        (approve && (!this.current() || !this.read()))) return;
    this.sent.set(true);
    const ids = {task_id: item.task_id, approval_id: item.approval_id, expected_version: item.version};
    this.decision.emit(approve ? {...ids, decision: 'approve', fingerprint: item.fingerprint!,
      review_digest: item.review_digest!} : {...ids, decision: 'reject'});
  }
}
