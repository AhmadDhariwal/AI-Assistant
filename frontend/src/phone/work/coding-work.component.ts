import { Component, DestroyRef, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { parseSseChunk, Refusal } from '../client';
import { CodingSummaryDetail } from '../models';
import { JsonObject } from '../signing';
import { ApprovalComponent, Decision } from './approval.component';
import { CodingProposalComponent, Proposal } from './coding-proposal.component';
import { Progress, ProgressComponent } from './progress.component';
import { WorkClient } from './work-client';

interface Agents {
  agents: { agent_id: string; display_name: string; execution_permitted: boolean }[];
  workspaces: { workspace_id: string; name: string }[];
}

const CAP_MICRO_USD = 50_000;
const PAUSE_MS = 1000;
const TRIES = 3;
/** A stream that ends sooner, and without any event, counts as a failure. */
const SHORT_MS = 5000;
const MOST_EVENTS = 100;
const NO_SESSION = new Set(['UNAUTHORIZED', 'SESSION_ENDED', 'NOT_PAIRED']);

/** Propose coding work, decide about a run and follow it. The laptop alone applies a patch. */
@Component({
  selector: 'ph-coding-work',
  standalone: true,
  imports: [ApprovalComponent, CodingProposalComponent, ProgressComponent],
  template: `
    @if (coding(); as task) {
      <ph-work-progress [task]="progress()!" [coding]="true" [canCancel]="open() && !work.busy()"
        (cancel)="cancel($event)" />
      @if (interrupted()) {
        <button type="button" class="ai-btn" (click)="again(task.task_id)">Follow progress again</button>
      }
      @if (task.changes?.length) {
        <ph-approval [changes]="task.changes!" />
      } @else if (task.approval || task.laptop_only) {
        <ph-approval [item]="task.approval ?? null" (decision)="decide($event)" />
      }
    } @else if (agents(); as found) {
      <section class="ph-review">
        <h3 class="ai-card__title">New coding proposal</h3>
        @if (agent() && found.workspaces.length) {
          <label class="ai-label" for="ph-space">Workspace</label>
          <select id="ph-space" class="ai-select" #space (change)="workspace.set(space.value)">
            @for (item of found.workspaces; track item.workspace_id) {
              <option [value]="item.workspace_id" [selected]="item.workspace_id === workspace()">{{ item.name }}</option>
            }
          </select>
          <label class="ai-label" for="ph-files">Files in the workspace, one per line</label>
          <textarea id="ph-files" class="ai-textarea ph-textarea" maxlength="4000" #names
            [value]="files()" (input)="files.set(names.value)"></textarea>
          <label class="ai-label" for="ph-tests">Tests</label>
          <select id="ph-tests" class="ai-select" #tests (change)="setProfile(tests.value)">
            @for (name of ['unittest', 'pytest', 'none']; track name) {
              <option [value]="name" [selected]="name === profile()">{{ name }}</option>
            }
          </select>
          <ph-coding-proposal [proposal]="proposal()" [workspace]="workspaceName()" [busy]="work.busy()"
            (propose)="propose($event)" />
        } @else {
          <p class="ai-hint">No coding agent is ready on the laptop.</p>
        }
      </section>
    }
  `,
})
export class CodingWorkComponent {
  protected readonly work = inject(WorkClient);
  private readonly gone = inject(DestroyRef);
  readonly coding = input<CodingSummaryDetail | null>(null);
  readonly opened = output<string>();
  readonly changed = output<string>();
  readonly agents = signal<Agents | null>(null);
  readonly workspace = signal('');
  readonly files = signal('');
  readonly profile = signal<Proposal['verification_profile']>('unittest');
  readonly events = signal<{ stage: string; message: string }[]>([]);

  readonly agent = computed(() => this.agents()?.agents.find((item) => item.execution_permitted) ?? null);
  readonly workspaceName = computed(() =>
    this.agents()?.workspaces.find((item) => item.workspace_id === this.workspace())?.name ?? '');
  readonly proposal = computed<Proposal>(() => ({
    agent_id: this.agent()?.agent_id ?? '',
    workspace_id: this.workspace(),
    target_paths: this.files().split('\n').map((name) => name.trim()).filter(Boolean),
    verification_profile: this.profile(),
    requested_spend_cap_micro_usd: CAP_MICRO_USD,
  }));
  readonly open = computed(() => ['awaiting_execution_approval', 'running'].includes(this.coding()?.status ?? ''));
  readonly progress = computed<Progress | null>(() => {
    const task = this.coding();
    return task && {
      task_id: task.task_id, status: task.status, settled_micro_usd: task.settled_micro_usd, events: this.events(),
    };
  });

  readonly interrupted = signal(false);
  private stream: { task: string; control: AbortController } | null = null;

  constructor() {
    effect(() => {
      const task = this.coding();
      untracked(() => {
        if (!task && !this.agents()) void this.loadAgents();
        if (this.stream && (task?.task_id !== this.stream.task || task.status !== 'running')) this.stop();
        if (task?.status === 'running' && !this.stream && !this.interrupted()) void this.follow(task.task_id);
      });
    });
    this.gone.onDestroy(() => this.stop());
  }

  setProfile(value: string): void {
    this.profile.set(value as Proposal['verification_profile']);
  }

  private async loadAgents(): Promise<void> {
    const found = await this.work.read<Agents>('coding.agents');
    if (!found) return;
    this.agents.set(found);
    this.workspace.set(found.workspaces[0]?.workspace_id ?? '');
  }

  async propose(asked: Proposal & { goal: string }): Promise<void> {
    let made = '';
    const body: JsonObject = { ...asked, target_paths: [...asked.target_paths] };
    await this.work.act(async (steps) => {
      made = (await steps.send<{ task_id: string }>('coding.create', {}, body)).task_id;
    });
    if (made && !this.gone.destroyed) this.opened.emit(made);
  }

  async decide({ task_id, ...body }: Decision): Promise<void> {
    await this.act(task_id, 'coding.approve', body, body.decision === 'approve');
  }

  async cancel(id: string): Promise<void> {
    await this.act(id, 'coding.cancel', {});
  }

  /** Whatever the answer was, the page then shows the state that the laptop reports. */
  private async act(id: string, operation: string, body: JsonObject, scan = false): Promise<void> {
    const params = { task_id: id };
    await this.work.act(async (steps) => {
      await steps.send(operation, params, body, scan ? await steps.scan(operation, params, body) : undefined);
    });
    if (!this.gone.destroyed) this.changed.emit(id);
  }

  private stop(): void {
    this.stream?.control.abort();
    this.stream = null;
  }

  again(task: string): void {
    this.interrupted.set(false);
    if (!this.stream) void this.follow(task);
  }

  /** One stream at a time. After a lost connection, the next one goes on after the last number. */
  private async follow(task: string): Promise<void> {
    const control = new AbortController();
    this.stream = { task, control };
    this.events.set([]);
    let cursor: number | null = null;
    let failures = 0;
    while (!control.signal.aborted) {
      let code = '';
      let received = false;
      const began = Date.now();
      try {
        const response = await this.work.open(
          'coding.events', { task_id: task, ...(cursor === null ? {} : { cursor }) }, control.signal);
        const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = '';
        for (let part = await reader.read(); !part.done; part = await reader.read()) {
          if (control.signal.aborted) return;
          const parsed = parseSseChunk(buffer, part.value);
          buffer = parsed.rest;
          for (const item of parsed.events) {
            if (item.event !== 'coding_progress' || item.id === null) continue;
            cursor = item.id;
            received = true;
            const { stage } = JSON.parse(item.data) as { stage: string };
            this.events.update((all) => [...all, { stage, message: '' }].slice(-MOST_EVENTS));
          }
        }
      } catch (error) {
        if (control.signal.aborted) return;
        code = error instanceof Refusal ? error.code : 'OFFLINE';
        if (NO_SESSION.has(code)) {
          this.stop();
          this.work.listener.failed(error, false);
          return;
        }
        if (code === 'STREAM_RESYNC_REQUIRED') {
          // The laptop no longer has the part after this number. Start with the oldest it has.
          cursor = null;
          this.events.set([]);
        }
      }
      failures = code || (!received && Date.now() - began < SHORT_MS) ? failures + 1 : 0;
      if (failures >= TRIES) {
        this.interrupted.set(true);
        this.stop();
      }
      this.changed.emit(task);
      if (failures >= TRIES) {
        this.work.say(code === 'TOO_MANY_STREAMS'
          ? 'Another stream is already open.'
          : 'Progress stream interrupted. The work goes on at the laptop.');
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, PAUSE_MS));
    }
  }
}
