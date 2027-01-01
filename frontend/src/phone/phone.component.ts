import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, ViewEncapsulation, computed, effect, inject, signal } from '@angular/core';
import { DeviceService } from './device';
import {
  AuditView,
  CodingSummaryDetail,
  CodingTaskSummary,
  ConversationDetail,
  ConversationSummary,
  MessageView,
  ChatConsentResponse,
  ChatConsentReview,
  Page,
  PhoneModelOption,
  PhoneModelsResponse,
  PhoneTab,
  StopResponse,
  SystemStatusView,
  TaskDetail,
  TaskSummary,
  Times,
  WorkflowView,
} from './models';
import { PhoneClient, RESULT_UNKNOWN, Refusal, parseSseChunk } from './client';
import { PhoneMarkdownComponent } from './phone-markdown.component';
import { encode } from './signing';
import { formatClockTime, formatDuration, formatMicroUsd } from './safe-text';
import { CodingWorkComponent } from './work/coding-work.component';
import { ResearchWorkComponent } from './work/research-work.component';
import { TaskWorkComponent } from './work/task-work.component';
import { WorkClient } from './work/work-client';
import { WorkflowWorkComponent } from './work/workflow-work.component';

type View = 'loading' | 'unsupported' | 'offline' | 'unpaired' | 'ready' | 'compare' | 'signed_out' | 'connected';

const CODE = /^#pair=([A-Za-z0-9_-]{22})$/;
const CHECK_MS = 2000;
const REFRESH_SECONDS = 30;
const VISIBILITY_THROTTLE_MS = 5000;
const CHAT_PAGE = 20;
const MSG_PAGE = 50;
const TASK_PAGE = 20;
const AUDIT_PAGE = 50;
const STREAM_PAUSE_MS = 1000;
const STREAM_TRIES = 3;

/** The laptop has no session of this phone any more. */
const NO_SESSION = new Set(['UNAUTHORIZED', 'SESSION_ENDED']);
/** The approval of a cloud message no longer counts. The owner has to see the review again. */
const REVIEW_AGAIN = new Set(['CONSENT_EXPIRED', 'CONSENT_MISMATCH', 'CONSENT_REQUIRED', 'PRICE_CHANGED', 'PRICE_EXPIRED']);

/** A message on its way to the laptop. ``unknown``: the answer got lost. */
interface PendingSend {
  text: string;
  expectedRevision: number;
  profileKey: string;
  idempotencyKey: string;
  lastSequence: number;
  cloud: boolean;
  unknown: boolean;
}

const MESSAGES: Record<string, string> = {
  PAIRING_REFUSED: 'The code was used, wrong or older than 60 seconds. Show a new code on the laptop and scan it.',
  SIGN_IN_FAILED: 'The laptop did not accept this sign-in. Try again.',
  UNAUTHORIZED: 'The session has ended. Sign in again.',
  SESSION_ENDED: 'The session has ended. Sign in again.',
  NOT_PAIRED: 'The laptop has removed this phone. Pair it again from the laptop.',
  REMOTE_OFF: 'Remote access is off. Turn it on at the laptop.',
  OFFLINE: 'The laptop did not answer. Check that Tailscale is on and that remote access is turned on at the laptop.',
  TIMEOUT: 'The laptop did not answer in time.',
  CANCELLED: 'The laptop ended the connection.',
  INTERNAL_ERROR: 'The laptop had an error.',
  RATE_LIMITED: 'Too many requests. Wait a moment and try again.',
  TOO_MANY_STREAMS: 'Another stream is already open.',
  WRONG_TAILNET_USER: 'Tailscale on this phone uses a different account than the laptop.',
  STOP_ACTIVE: 'Emergency Stop is active on the laptop. Reset it on the laptop to continue.',
  LAPTOP_ONLY: 'This action is only allowed on the laptop.',
  NOT_ENABLED: 'This feature is not turned on yet.',
  NOT_AVAILABLE: 'This feature is not available on the laptop yet.',
  NOT_FOUND: 'That item was not found on the laptop.',
  TASK_NOT_FOUND: 'That task was not found on the laptop.',
  CONVERSATION_DELETED: 'This chat was deleted on the laptop.',
  STALE_VERSION: 'This item changed on the laptop. Reloaded the latest state.',
  BUDGET_EXHAUSTED: 'The monthly budget limit has been reached.',
  BUDGET_DENIED: 'The monthly budget limit has been reached.',
  PROVIDER_UNAVAILABLE: 'This model is not available on the laptop right now. Choose another model.',
  LOCAL_NOT_QUALIFIED: 'This local model is not available on the laptop right now. Choose another model.',
  LOCAL_INFERENCE_DISABLED: 'Local models are turned off on the laptop.',
  LIVE_CHAT_DISABLED: 'Cloud models are turned off on the laptop.',
  LOCAL_UNAVAILABLE: 'This local model is not available on the laptop right now.',
  PRICE_CHANGED: 'The model price changed. Review the message and confirm again.',
  PRICE_EXPIRED: 'The model price changed. Review the message and confirm again.',
  CONSENT_MISMATCH: 'The conversation or model price changed. Review the message and confirm again.',
  CONSENT_EXPIRED: 'The approval expired. Review the message and confirm again.',
  CONSENT_REQUIRED: 'The laptop does not have this approval any more. Review the message and confirm again.',
  CONFIRMATION_REQUIRED: 'Fresh fingerprint confirmation is required or expired. Confirm again.',
  CONFIRMATION_FAILED: 'Fingerprint confirmation was not accepted. Try again.',
  NOT_ENOUGH_TIME_LEFT: 'Not enough remote time left for this action.',
  EGRESS_DENIED: 'Blocked by privacy rules. Remove sensitive data before sending to a cloud model.',
  REDACTION_REQUIRED: 'Blocked by privacy rules. Remove personal data before sending to a cloud model.',
  REVIEW_CLOSED: 'The review was closed. The message was not sent.',
  INPUT_LIMIT: 'The message or history is too long for this model.',
  REVIEW_ON_LAPTOP: 'This cannot be shown completely and safely on the phone. Review it on the laptop.',
  NOT_DONE: 'The laptop did not take this decision. Check the current state before you decide again.',
  APPROVAL_UNAVAILABLE: 'This approval is no longer open. It was decided, has expired or was cancelled.',
  APPROVAL_NOT_FOUND: 'This approval is no longer open. It was decided, has expired or was cancelled.',
  APPROVAL_EXPIRED: 'This approval has expired.',
  APPROVAL_REPLAY_DENIED: 'This approval was already used.',
  STATE_CONFLICT: 'This is not possible in the current state.',
  WORKFLOW_CONFLICT: 'The plan changed or does not allow this now. Review it again.',
  INVALID_PLAN: 'The laptop does not accept these changes to the plan.',
  PLAN_UNAVAILABLE: 'This plan cannot run on the laptop right now.',
  INVALID_INPUT: 'The laptop does not accept this input. Check it and try again.',
  INVALID_TARGET_PATH: 'A file name is not valid in this workspace.',
  WORKSPACE_DENIED: 'This workspace or file cannot be used.',
  AGENT_NOT_INSTALLED: 'The coding agent is not installed on the laptop.',
  CODING_EXECUTION_BUSY: 'Another coding run is active on the laptop.',
  EVIDENCE_EXPIRED: 'The sources have expired. Search again.',
  EVIDENCE_NOT_FOUND: 'The sources are no longer available. Search again.',
  EVIDENCE_CHANGED: 'The sources changed. Search again.',
  TAVILY_VERIFICATION_REQUIRED: 'Check the search account first.',
  FREE_TIER_REQUIRED: 'The laptop did not confirm a free search account.',
  RESEARCH_UNAVAILABLE: 'Web search is not available on the laptop.',
  CHAT_BUSY: 'This chat is still working. Wait until it has finished.',
  RETRIEVAL_AUTH_REPLAY: 'This approved search was already used.',
  RETRIEVAL_AUTH_EXPIRED: 'The approval of this search has expired. Review it again.',
};

/** Not yet in TypeScript's own list. Chrome sends it the Android back button. */
declare const CloseWatcher: new () => EventTarget & { destroy(): void };

@Component({
  selector: 'ph-root',
  standalone: true,
  imports: [
    PhoneMarkdownComponent, CodingWorkComponent, ResearchWorkComponent, TaskWorkComponent, WorkflowWorkComponent,
  ],
  providers: [WorkClient],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './phone.component.html',
})
export class PhoneComponent implements OnInit {
  private readonly client = inject(PhoneClient);
  private readonly device = inject(DeviceService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly work = inject(WorkClient);

  readonly view = signal<View>('loading');
  readonly busy = signal(false);
  readonly message = signal('');
  readonly number = signal('');
  readonly left = signal(0);
  readonly idle = signal(0);
  readonly stage = signal(2);
  /** Tasks, coding, research and workflows can be started and decided from here. */
  readonly canWork = computed(() => this.stage() >= 5);
  readonly streaming = signal(false);
  readonly received = signal(0);

  // Emergency Stop state (never marked done without laptop confirmation).
  /** The laptop has told this phone that Emergency Stop works. Kept on the phone. */
  readonly stopReady = signal(false);
  readonly stopAsk = signal(false);
  readonly stopBusy = signal(false);
  readonly stopBanner = signal<{ kind: 'confirmed' | 'unconfirmed' | 'pending'; text: string } | null>(null);

  // Stage 3 tab & data state.
  readonly tab = signal<PhoneTab>('chats');
  readonly statusView = signal<SystemStatusView | null>(null);
  readonly chats = signal<ConversationSummary[]>([]);
  readonly chatsTotal = signal(0);
  readonly activeChat = signal<ConversationDetail | null>(null);
  readonly olderMessages = computed(() => (this.activeChat()?.messages[0]?.sequence ?? 1) > 1);
  readonly tasks = signal<TaskSummary[]>([]);
  readonly tasksTotal = signal(0);
  readonly activeTask = signal<TaskDetail | null>(null);
  readonly taskAudit = signal<AuditView[]>([]);
  readonly taskAuditTotal = signal(0);
  readonly codingList = signal<CodingTaskSummary[]>([]);
  readonly activeCoding = signal<CodingSummaryDetail | null>(null);
  readonly workflows = signal<WorkflowView[]>([]);
  readonly activeWorkflow = signal<WorkflowView | null>(null);

  // Stage 4 chat capabilities & state.
  readonly chatWrite = signal(false);
  readonly chatCreate = signal(false);
  readonly chatCloud = signal(false);
  readonly models = signal<PhoneModelOption[]>([]);
  readonly mockMode = signal(false);
  readonly explicitSelection = signal(false);
  readonly expiredModels = signal<{ profile_key: string; provider: string; model: string; expires_at: string }[]>([]);
  readonly selectedProfile = signal('');
  readonly draft = signal('');
  readonly includeHistory = signal(true);
  readonly renaming = signal(false);
  readonly renameTitle = signal('');
  readonly chatBusy = signal(false);
  readonly liveReply = signal('');
  readonly liveTurnId = signal<string | null>(null);
  readonly pendingReview = signal<{
    chatId: string;
    review: ChatConsentReview;
    text: string;
    profileKey: string;
    expectedRevision: number;
    includeHistory: boolean;
  } | null>(null);
  readonly pendingRetryHint = signal('');

  /** What the Android back button closes: the Emergency Stop question, then a review inside the open
   * item, then the open item of this tab. */
  private readonly backCloses = computed<PhoneTab | 'question' | 'inner' | 'message' | 'name' | null>(() => {
    if (this.stopReady() && this.stopAsk()) return 'question';
    if (this.view() !== 'connected') return null;
    if (this.work.inner()) return 'inner';
    const tab = this.tab();
    if (tab === 'chats' && this.activeChat()) {
      if (this.pendingReview()) return 'message';
      if (this.renaming()) return 'name';
    }
    const open = { chats: this.activeChat, tasks: this.activeTask, coding: this.activeCoding, workflows: this.activeWorkflow, status: null }[tab];
    return open?.() ? tab : null;
  });

  readonly selectedModel = computed(() => {
    const key = this.selectedProfile();
    if (!key) return null;
    return this.models().find((item) => item.profile_key === key) ?? null;
  });
  readonly needsFingerprint = computed(() => this.selectedModel()?.kind === 'cloud');

  readonly endClock = computed(() => (this.left() > 0 ? formatClockTime(this.end()) : ''));
  readonly timeWarning = computed<'none' | 'soon' | 'urgent'>(() => {
    const remaining = this.left();
    if (remaining <= 0 || remaining > 30 * 60) return 'none';
    return remaining <= 5 * 60 ? 'urgent' : 'soon';
  });
  readonly timeWarningText = computed(() => {
    if (this.timeWarning() === 'none') return '';
    return `Remote access and remote Emergency Stop end at ${this.endClock()}. Running work will continue on the laptop.`;
  });

  protected readonly fmtUsd = formatMicroUsd;
  protected readonly fmtDuration = formatDuration;

  private code = '';
  private readonly end = signal(0);
  private idleEnd = 0;
  private refreshAt = 0;
  private lastRefreshMs = 0;
  private stream: AbortController | null = null;
  private chatStream: AbortController | null = null;
  /** By chat. It outlives the open chat, so that a lost message is looked for later too. */
  private readonly pendingSends = new Map<string, PendingSend>();
  /** Text of the chats that are not open. It must never appear in another chat. */
  private readonly drafts = new Map<string, string>();
  /** The chat that was asked for last. A slower answer for another one is not shown. */
  private wanted: string | null = null;
  /** The key of a new chat whose answer got lost, so that a second tap does not make a second one. */
  private createKey = '';
  /** Raised when the private data is cleared. What arrives later belongs to the past. */
  private session = 0;
  /** Raised when an item is closed. An answer that was still on its way does not open it again. */
  private closings = 0;
  /** Raised by every Back. A watcher works once, so the next Back needs a new one. */
  private readonly backs = signal(0);

  constructor() {
    // The installed app has no browser buttons. Back closes what is open first, and only then
    // leaves the app.
    effect((onCleanup) => {
      this.backs();
      if (!this.backCloses() || !('CloseWatcher' in window)) return;
      const watcher = new CloseWatcher();
      watcher.addEventListener('close', () => {
        this.goBack();
        this.backs.update((count) => count + 1);
      });
      onCleanup(() => watcher.destroy());
    });
  }

  /** Only closes. It never sends, decides or confirms anything. */
  private goBack(): void {
    switch (this.backCloses()) {
      case 'question': return this.cancelEmergencyStop();
      case 'inner': return this.work.inner()?.();
      case 'message': return this.cancelCloudReview();
      case 'name': return this.cancelRename();
      case 'chats': return this.closeChat();
      case 'tasks': return this.closeTask();
      case 'coding': return this.closeCoding();
      case 'workflows': return this.closeWorkflow();
    }
  }

  ngOnInit(): void {
    this.work.listener = {
      say: (text) => this.message.set(text),
      failed: (error, lost) => {
        this.failed(error);
        if (lost) {
          this.message.set(`${this.message()} It is not known whether this was done. Check the current state before you try again.`);
        }
      },
    };
    if (window.isSecureContext && 'serviceWorker' in navigator) {
      void navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).catch(() => undefined);
    }
    const timer = setInterval(() => this.tick(), 1000);
    const pageShown = () => {
      if (!document.hidden && this.view() === 'unpaired') void this.pairedElsewhere();
      if (!document.hidden && this.view() === 'connected' && Date.now() - this.lastRefreshMs >= VISIBILITY_THROTTLE_MS) {
        void this.refresh();
      }
    };
    const linkOpened = () => void this.begin();
    document.addEventListener('visibilitychange', pageShown);
    window.addEventListener('hashchange', linkOpened);
    this.destroyRef.onDestroy(() => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', pageShown);
      window.removeEventListener('hashchange', linkOpened);
      this.stream?.abort();
      this.chatStream?.abort();
    });
    void this.begin();
  }

  /** The app was open while the phone was paired in Chrome. Both use the same device key. */
  private async pairedElsewhere(): Promise<void> {
    if (this.message()) return; // This page has just said why the pairing did not work.
    if ((await this.device.load()) && this.view() === 'unpaired' && !this.busy()) await this.begin();
  }

  async begin(): Promise<void> {
    const code = CODE.exec(location.hash)?.[1];
    if (location.hash) history.replaceState(null, '', location.pathname);
    if (code) this.code = code;
    this.message.set('');
    if (!window.isSecureContext || !window.PublicKeyCredential || !window.indexedDB) {
      this.view.set('unsupported');
      return;
    }
    await this.run(async () => {
      const saved = await this.device.load();
      this.stopReady.set(Boolean(saved?.stop));
      await this.client.connected();
      if (this.code) {
        this.view.set('ready');
      } else if (!saved) {
        this.view.set('unpaired');
      } else if (this.client.binding) {
        await this.refresh();
      } else {
        this.view.set('signed_out');
      }
    });
  }

  async pair(): Promise<void> {
    const code = this.code;
    this.code = '';
    await this.run(async () => {
      const { key, point } = await this.device.newKey();
      const start = await this.client.open<{ pairing: string; challenge: string; user: string }>(
        'remote.pair_start', { code, device_key: point },
      );
      this.client.binding = '';
      const { passkey, ...proof } = await this.device.createPasskey(start.challenge, start.user);
      await this.device.save({ key, passkey, counter: 1 });
      this.stopReady.set(false);
      void navigator.storage?.persist();
      const response = await this.client.signed(
        'remote.pair_finish', { pairing: start.pairing, ...proof },
        { next: async () => ({ key, counter: 1 }), signedIn: false },
      );
      this.number.set(((await response.json()) as { number: string }).number);
      this.view.set('compare');
      void this.waitForOwner(start.pairing);
    }, 'unpaired');
  }

  private async waitForOwner(pairing: string): Promise<void> {
    while (this.view() === 'compare' && !this.destroyRef.destroyed) {
      await new Promise((resolve) => setTimeout(resolve, CHECK_MS));
      let state = 'waiting';
      try {
        state = (await this.client.read<{ state: string }>('remote.pair_check', { pairing })).state;
      } catch (error) {
        if (error instanceof Refusal && error.code !== 'OFFLINE' && error.code !== 'RATE_LIMITED') state = 'refused';
      }
      if (state === 'waiting') continue;
      this.number.set('');
      if (state === 'paired') {
        this.message.set('');
        this.view.set('signed_out');
      } else {
        await this.forgetDevice();
        this.message.set('The laptop did not confirm this phone. Start again with a new code.');
        this.view.set('unpaired');
      }
    }
  }

  async signIn(): Promise<void> {
    await this.run(async () => {
      const saved = await this.device.load();
      if (!saved) throw new Refusal('NOT_PAIRED');
      this.client.binding = '';
      const { challenge } = await this.client.open<{ challenge: string }>('remote.sign_in_start', {});
      const proof = await this.device.usePasskey(challenge, saved.passkey);
      const response = await this.client.signed('remote.sign_in', proof, { signedIn: false });
      const reply = (await response.json()) as Times & { binding: string };
      this.client.binding = reply.binding;
      this.show(reply);
      if (this.stage() >= 3) {
        await this.refreshActiveTab(true);
      }
      if (this.stage() >= 4) {
        await this.loadModels();
      }
    }, 'signed_out');
  }

  /** The phone forgets everything at once, and the session too, whatever the laptop answers. */
  async signOut(): Promise<void> {
    if (this.busy()) return;
    this.stopStream();
    this.clearPrivateData();
    this.view.set('loading');
    await this.run(async () => {
      let code = '';
      try {
        await this.client.signed('remote.sign_out', {});
      } catch (error) {
        code = error instanceof Refusal ? error.code : 'OFFLINE';
        if (code === 'NOT_PAIRED') throw error;
      }
      this.client.binding = '';
      // Once more: work that was already running can have loaded something meanwhile.
      this.clearPrivateData();
      this.view.set('signed_out');
      this.message.set(
        !code || NO_SESSION.has(code)
          ? ''
          : 'This phone has forgotten the session, but the laptop did not confirm the sign-out. ' +
            'On the laptop, the session ends by itself after some time without activity.',
      );
    });
  }

  // Emergency Stop (always asks once; never reports done without laptop confirmation).

  askEmergencyStop(): void {
    this.stopAsk.set(true);
  }

  cancelEmergencyStop(): void {
    this.stopAsk.set(false);
  }

  async confirmEmergencyStop(): Promise<void> {
    if (this.stopBusy()) return;
    this.stopAsk.set(false);
    this.stopBusy.set(true);
    this.stopBanner.set({ kind: 'pending', text: 'Waiting for the laptop to confirm Emergency Stop…' });
    const started = performance.now();
    try {
      const result: StopResponse = await this.client.emergencyStop();
      const seconds = ((performance.now() - started) / 1000).toFixed(1);
      if (result.stop_active) {
        this.stopBanner.set({
          kind: 'confirmed',
          text: `Emergency Stop confirmed by the laptop after ${seconds} seconds (generation ${result.stop_generation}). Reset stays on the laptop.`,
        });
        if (this.statusView()) {
          this.statusView.update((prev) =>
            prev ? { ...prev, stop_active: true, stop_generation: result.stop_generation } : prev,
          );
        }
      } else {
        this.stopBanner.set({
          kind: 'unconfirmed',
          text: 'Emergency Stop was NOT confirmed by the laptop. Check the laptop directly.',
        });
      }
    } catch (error) {
      const detail = error instanceof Refusal ? ` (${this.explain(error.code)})` : '';
      this.stopBanner.set({
        kind: 'unconfirmed',
        text: `Emergency Stop was NOT confirmed by the laptop${detail}. Check the laptop directly.`,
      });
    } finally {
      this.stopBusy.set(false);
    }
  }

  // Stage 3 tabs.

  async selectTab(next: PhoneTab): Promise<void> {
    this.tab.set(next);
    this.message.set('');
    await this.refreshActiveTab(false);
  }

  /** Uses the answer, or reports the failure, only if the session is still the same. */
  private async load<T>(answer: Promise<T>, use: (value: T) => void): Promise<boolean> {
    const session = this.session;
    try {
      const value = await answer;
      if (session !== this.session) return false;
      use(value);
      return true;
    } catch (error) {
      if (session === this.session) this.failed(error);
      return false;
    }
  }

  async loadChats(append = false): Promise<void> {
    const offset = append ? this.chats().length : 0;
    await this.load(this.client.read<Page<ConversationSummary>>('chats.list', { limit: CHAT_PAGE, offset }), (page) => {
      if (append) {
        const seen = new Set(this.chats().map((item) => item.id));
        this.chats.set([...this.chats(), ...page.items.filter((item) => !seen.has(item.id))]);
      } else {
        this.chats.set(page.items);
      }
      this.chatsTotal.set(page.total);
    });
  }

  /** After research. What was said about it stays on the screen. */
  async chatChanged(id: string): Promise<void> {
    if (this.view() === 'connected' && this.activeChat()?.id === id) await this.loadChat(id);
  }

  async openChat(id: string): Promise<void> {
    this.message.set('');
    this.wanted = id;
    // A new chat whose answer got lost is in the list. The next "New chat" means another one.
    this.createKey = '';
    await this.loadChat(id);
  }

  /** After a change on the laptop. A chat that was closed meanwhile stays closed. */
  private async reload(id: string): Promise<void> {
    if (this.activeChat()?.id === id) await this.openChat(id);
  }

  /** Returns whether the newest state of this chat is on the screen. */
  private async loadChat(id: string): Promise<boolean> {
    let shown = false;
    await this.load(this.newest(id), (detail) => {
      // Closed, or another one opened, while this one was loading.
      if (this.wanted !== id) return;
      const pending = this.pendingSends.get(id);
      if (this.activeChat()?.id !== id) {
        this.putDraftAway();
        this.draft.set(this.drafts.get(id) ?? (pending?.unknown ? pending.text : ''));
      }
      this.showChat(detail);
      shown = true;
      if (pending?.unknown && this.found(pending, detail.messages)) {
        this.arrived(id, pending);
      } else if (pending?.unknown) {
        this.pendingRetryHint.set('It is not known whether the last message was sent. Tap "Check status".');
      }
      if (this.chatStream) return;
      if (detail.active_turn && this.chatWrite()) {
        void this.followTurnStream(id, detail.active_turn.turn_id);
      } else {
        this.liveReply.set('');
        this.liveTurnId.set(null);
      }
    });
    if (this.wanted === id && this.activeChat()?.id !== id) this.wanted = null;
    return shown;
  }

  private putDraftAway(): void {
    const chat = this.activeChat();
    if (chat && this.draft()) this.drafts.set(chat.id, this.draft());
    else if (chat) this.drafts.delete(chat.id);
    this.draft.set('');
  }

  /** The laptop has this message. Its text goes away, but nothing that was typed after it. */
  private arrived(id: string, pending: PendingSend): void {
    this.pendingSends.delete(id);
    if (this.activeChat()?.id === id) {
      this.pendingRetryHint.set('');
      if (this.draft() === pending.text) this.draft.set('');
    } else if (this.drafts.get(id) === pending.text) {
      this.drafts.delete(id);
    }
  }

  /** The message itself. A higher revision proves nothing: a rename or a message from the laptop
   * also raises it. */
  private found(pending: PendingSend, messages: readonly MessageView[]): boolean {
    return messages.some((item) =>
      item.sequence > pending.lastSequence && item.role === 'user' && item.content.trim() === pending.text.trim());
  }

  /** Without ``after``, the laptop sends the newest messages. */
  private newest(id: string): Promise<ConversationDetail> {
    return this.client.read<ConversationDetail>('chats.read', { conversation_id: id, limit: MSG_PAGE });
  }

  /** The newest messages, together with the older ones that are already on the screen. */
  private showChat(detail: ConversationDetail): void {
    const shown = this.activeChat();
    const first = detail.messages[0]?.sequence ?? 1;
    const older = shown?.id === detail.id ? shown.messages.filter((item) => item.sequence < first) : [];
    const joined = older.at(-1)?.sequence === first - 1;
    this.activeChat.set(joined ? { ...detail, messages: [...older, ...detail.messages] } : detail);
  }

  async loadOlderMessages(): Promise<void> {
    const current = this.activeChat();
    const first = current?.messages[0]?.sequence ?? 1;
    if (!current || first <= 1) return;
    const older = this.client.read<ConversationDetail>('chats.read', {
      conversation_id: current.id, after: Math.max(0, first - 1 - MSG_PAGE), limit: Math.min(MSG_PAGE, first - 1),
    });
    await this.load(older, (page) => {
      const now = this.activeChat();
      if (now?.id !== current.id) return;
      const start = now.messages[0]?.sequence ?? 1;
      this.activeChat.set({ ...now, messages: [...page.messages.filter((item) => item.sequence < start), ...now.messages] });
    });
  }

  closeChat(): void {
    this.work.abandon();
    this.stopChatStream();
    this.renaming.set(false);
    this.pendingReview.set(null);
    this.pendingRetryHint.set('');
    // It comes back when this chat is opened again.
    this.putDraftAway();
    this.wanted = null;
    this.activeChat.set(null);
    void this.loadChats(false);
  }

  // Stage 4 chat actions.

  async loadModels(): Promise<void> {
    await this.load(this.client.read<PhoneModelsResponse>('remote.models'), (reply) => {
      this.mockMode.set(reply.mock);
      this.explicitSelection.set(reply.explicit_selection);
      this.models.set(reply.models);
      this.expiredModels.set(reply.expired_models);
      if (!this.selectedProfile()) {
        if (reply.models.length > 0 && !reply.explicit_selection) {
          this.selectedProfile.set(reply.models[0].profile_key);
        } else if (reply.mock && reply.models.length === 0) {
          this.selectedProfile.set('');
        }
      }
    });
  }

  setDraft(value: string): void {
    this.draft.set(value);
    // The review shows the text that would be sent.
    if (this.pendingReview() && this.pendingReview()!.text !== value) this.pendingReview.set(null);
  }

  setSelectedProfile(value: string): void {
    this.selectedProfile.set(value);
    this.pendingReview.set(null);
  }

  setIncludeHistory(checked: boolean): void {
    this.includeHistory.set(checked);
    this.pendingReview.set(null);
  }

  setRenameTitle(value: string): void {
    this.renameTitle.set(value);
  }

  startRename(): void {
    const chat = this.activeChat();
    if (!chat) return;
    this.renameTitle.set(chat.title);
    this.renaming.set(true);
  }

  cancelRename(): void {
    this.renaming.set(false);
  }

  async newChat(): Promise<void> {
    if (this.chatBusy() || !this.chatCreate()) return;
    this.chatBusy.set(true);
    this.message.set('');
    try {
      const response = await this.client.signed(
        'chats.create',
        { title: '' },
        { idempotencyKey: (this.createKey ||= this.newKey()) },
      );
      this.createKey = '';
      const created = (await response.json()) as ConversationSummary;
      await this.loadChats(false);
      if (this.wanted === null) await this.openChat(created.id);
    } catch (error) {
      if (error instanceof Refusal && !RESULT_UNKNOWN.has(error.code)) this.createKey = '';
      this.failed(error);
    } finally {
      this.chatBusy.set(false);
    }
  }

  async saveRename(): Promise<void> {
    const chat = this.activeChat();
    const title = this.renameTitle().trim();
    if (!chat || !title || this.chatBusy()) return;
    this.chatBusy.set(true);
    this.message.set('');
    try {
      const response = await this.client.signed(
        'chats.rename',
        { title, expected_revision: chat.revision },
        { params: { conversation_id: chat.id } },
      );
      const updated = (await response.json()) as ConversationSummary;
      this.chats.update((list) => list.map((item) => (item.id === updated.id ? updated : item)));
      const now = this.activeChat();
      if (now?.id !== chat.id) return;
      // Only these: messages can have been loaded meanwhile.
      this.activeChat.set({
        ...now, title: updated.title, revision: Math.max(now.revision, updated.revision), updated_at: updated.updated_at,
      });
      this.renaming.set(false);
    } catch (error) {
      if (error instanceof Refusal && error.code === 'STALE_VERSION') await this.reload(chat.id);
      this.failed(error);
    } finally {
      this.chatBusy.set(false);
    }
  }

  async submitMessage(): Promise<void> {
    const chat = this.activeChat();
    const text = this.draft();
    if (!chat || !text.trim() || this.chatBusy()) return;
    const before = this.pendingSends.get(chat.id);
    if (before?.unknown) {
      // Look first, so that no message is sent twice.
      await this.checkPendingSend();
      return;
    }
    this.message.set('');
    this.pendingRetryHint.set('');
    const profileKey = this.selectedProfile();
    if (!profileKey && (this.models().length > 0 || !this.mockMode())) {
      this.message.set('Choose a model before sending.');
      return;
    }
    this.chatBusy.set(true);
    try {
      if (this.needsFingerprint()) {
        await this.reviewCloudMessage(chat, text);
        return;
      }
      const same =
        before && !before.cloud && before.text === text && before.expectedRevision === chat.revision &&
        before.profileKey === profileKey;
      await this.dispatchSend(chat, {
        text,
        expectedRevision: chat.revision,
        profileKey,
        idempotencyKey: same ? before.idempotencyKey : this.newKey(),
        lastSequence: chat.messages.at(-1)?.sequence ?? 0,
        cloud: false,
        unknown: false,
      }, {
        text,
        expected_revision: chat.revision,
        mode: 'conversation',
        ...(profileKey ? { provider_profile: profileKey } : {}),
        include_history: true,
      });
    } finally {
      this.chatBusy.set(false);
    }
  }

  private async reviewCloudMessage(chat: ConversationDetail, text: string): Promise<void> {
    const profileKey = this.selectedProfile();
    const includeHistory = this.includeHistory();
    try {
      const response = await this.client.signed(
        'chats.consent_review',
        {
          profile_key: profileKey,
          text,
          expected_revision: chat.revision,
          include_history: includeHistory,
        },
        { params: { conversation_id: chat.id } },
      );
      const review = (await response.json()) as ChatConsentReview;
      if (this.activeChat()?.id !== chat.id) return;
      if (this.draft() !== text || this.selectedProfile() !== profileKey || this.includeHistory() !== includeHistory) {
        this.message.set('The message changed while the laptop prepared the review. Review it again.');
        return;
      }
      this.pendingReview.set({
        chatId: chat.id,
        review,
        text,
        profileKey,
        expectedRevision: chat.revision,
        includeHistory,
      });
    } catch (error) {
      if (error instanceof Refusal && error.code === 'STALE_VERSION') await this.reload(chat.id);
      this.failed(error);
    }
  }

  cancelCloudReview(): void {
    this.pendingReview.set(null);
  }

  async confirmCloudSend(): Promise<void> {
    const chat = this.activeChat();
    const pending = this.pendingReview();
    if (!chat || !pending || this.chatBusy()) return;
    if (pending.chatId !== chat.id) {
      this.pendingReview.set(null);
      return;
    }
    this.chatBusy.set(true);
    this.message.set('');
    this.pendingRetryHint.set('');
    let refused = '';
    try {
      const consentBody = {
        profile_key: pending.profileKey,
        text: pending.text,
        expected_revision: pending.expectedRevision,
        include_history: pending.includeHistory,
        confirmed: true,
        review_digest: pending.review.context_digest,
      };
      // The review can be closed at any time, also while the laptop or the fingerprint is waited for.
      const wanted = () => {
        if (this.pendingReview() !== pending) throw new Refusal('REVIEW_CLOSED');
      };
      const confirmation = await this.client.confirm('chats.consent', { conversation_id: chat.id }, consentBody, wanted);
      wanted();
      const consentResp = await this.client.signed('chats.consent', consentBody, {
        params: { conversation_id: chat.id },
        confirmation,
        wanted,
      });
      const consent = (await consentResp.json()) as ChatConsentResponse;
      wanted();
      this.pendingReview.set(null);
      refused = await this.dispatchSend(chat, {
        text: pending.text,
        expectedRevision: pending.expectedRevision,
        profileKey: pending.profileKey,
        idempotencyKey: this.newKey(),
        lastSequence: chat.messages.at(-1)?.sequence ?? 0,
        cloud: true,
        unknown: false,
      }, {
        text: pending.text,
        expected_revision: pending.expectedRevision,
        mode: 'conversation',
        provider_profile: pending.profileKey,
        consent_id: consent.consent_id,
        consent_digest: consent.context_digest,
        include_history: pending.includeHistory,
      }, confirmation);
    } catch (error) {
      refused = error instanceof Refusal ? error.code : '';
      // After a fingerprint that failed or was cancelled, the same review can be confirmed again.
      if (error instanceof Refusal && !refused.startsWith('CONFIRMATION_')) this.pendingReview.set(null);
      if (refused === 'STALE_VERSION') await this.reload(chat.id);
      this.failed(error);
    }
    try {
      if (REVIEW_AGAIN.has(refused)) await this.reviewAgain(chat.id, pending.text, refused);
    } finally {
      this.chatBusy.set(false);
    }
  }

  /** Nothing of the old approval is used again: a new review, and then a new fingerprint. */
  private async reviewAgain(chatId: string, text: string, code: string): Promise<void> {
    await this.reload(chatId);
    const chat = this.activeChat();
    if (chat?.id !== chatId || this.view() !== 'connected') return;
    await this.reviewCloudMessage(chat, text);
    if (this.pendingReview()) this.message.set(this.explain(code));
  }

  /** Returns the laptop's refusal, or nothing when the message was accepted. */
  private async dispatchSend(
    chat: ConversationDetail,
    pending: PendingSend,
    body: Record<string, string | number | boolean | null>,
    confirmation?: string,
  ): Promise<string> {
    this.pendingSends.set(chat.id, pending);
    try {
      await this.client.signed('chats.send', body, {
        params: { conversation_id: chat.id },
        idempotencyKey: pending.idempotencyKey,
        confirmation,
      });
      this.arrived(chat.id, pending);
      // Shows the message, and follows the reply while it is running.
      await this.reload(chat.id);
      return '';
    } catch (error) {
      const code = error instanceof Refusal ? error.code : 'OFFLINE';
      if (RESULT_UNKNOWN.has(code)) {
        pending.unknown = true;
        if (this.activeChat()?.id === chat.id) {
          this.pendingRetryHint.set('Connection was lost while sending. Tap "Check status" after reconnecting.');
        }
      } else {
        this.pendingSends.delete(chat.id);
        if (code === 'STALE_VERSION') await this.reload(chat.id);
      }
      this.failed(error);
      if (this.view() === 'connected' && this.activeChat()?.id !== chat.id) {
        this.message.set(`Chat “${chat.title || 'Untitled chat'}”: ${this.message()}`);
      }
      return code;
    }
  }

  /** Looks for the message. Nothing is sent again without a tap. */
  async checkPendingSend(): Promise<void> {
    const chat = this.activeChat();
    const pending = chat ? this.pendingSends.get(chat.id) : undefined;
    if (!chat || !pending || this.chatBusy()) return;
    this.chatBusy.set(true);
    this.message.set('');
    try {
      const page = await this.client.read<ConversationDetail>('chats.read', {
        conversation_id: chat.id, after: pending.lastSequence, limit: MSG_PAGE,
      });
      if (this.found(pending, page.messages)) this.arrived(chat.id, pending);
      // The message can have been stored since then. What is on the screen decides.
      if (!(await this.loadChat(chat.id)) || !this.pendingSends.has(chat.id)) return;
      pending.unknown = false;
      this.pendingRetryHint.set('');
      if (!this.draft()) this.draft.set(pending.text);
      this.message.set(
        this.draft() === pending.text
          ? 'The message was not sent. Your text is still here. Send it again if you want to.'
          : `The last message was not sent. It was: “${pending.text}”`,
      );
    } catch (error) {
      this.failed(error);
    } finally {
      this.chatBusy.set(false);
    }
  }

  async stopReply(): Promise<void> {
    const chat = this.activeChat();
    const turnId = this.liveTurnId() ?? chat?.active_turn?.turn_id ?? null;
    if (!chat || !turnId) return;
    try {
      await this.client.signed(
        'chats.stop',
        { turn_id: turnId },
        { params: { conversation_id: chat.id } },
      );
      if (this.activeChat()?.id !== chat.id) return;
      this.stopChatStream();
      await this.reload(chat.id);
    } catch (error) {
      this.failed(error);
    }
  }

  /** Follows one reply until the laptop says that it has ended. One stream carries at most two
   * minutes or 256 KiB. After that, and after a lost connection, the next one goes on from the last
   * position. */
  private async followTurnStream(chatId: string, turnId: string): Promise<void> {
    this.stopChatStream();
    const control = (this.chatStream = new AbortController());
    this.liveTurnId.set(turnId);
    let cursor: number | null = 0;
    let failures = 0;
    for (;;) {
      let status = '';
      let code = '';
      try {
        const response = await this.client.signed('chats.events', null, {
          params: { conversation_id: chatId, turn_id: turnId, ...(cursor === null ? {} : { cursor }) },
          signal: control.signal,
        });
        const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = '';
        for (let part = await reader.read(); !part.done; part = await reader.read()) {
          const parsed = parseSseChunk(buffer, part.value);
          buffer = parsed.rest;
          for (const item of parsed.events) {
            if (item.id !== null) cursor = item.id;
            const data = JSON.parse(item.data) as { text?: string; status?: string };
            if (item.event === 'text_delta') this.liveReply.update((text) => text + (data.text ?? ''));
            if (item.event === 'error') status = data.status ?? '';
          }
        }
        failures = 0;
      } catch (error) {
        if (control.signal.aborted) return;
        code = error instanceof Refusal ? error.code : 'OFFLINE';
        if (NO_SESSION.has(code) || code === 'NOT_PAIRED') {
          this.chatStream = null;
          this.failed(error);
          return;
        }
        if (code === 'STREAM_RESYNC_REQUIRED') {
          // The laptop no longer has the part after this position. Start at the oldest one it has.
          cursor = null;
          this.liveReply.set('');
        }
        failures += 1;
      }
      const detail = await this.newest(chatId).catch(() => null);
      if (control.signal.aborted) return;
      if (detail) this.showChat(detail);
      if (detail && detail.active_turn?.turn_id !== turnId) {
        this.stopChatStream();
        if (status) this.message.set(this.explainTurnStatus(status));
        return;
      }
      if (!detail && !failures) failures = 1;
      if (failures >= STREAM_TRIES) {
        this.chatStream = null;
        this.message.set(
          code === 'TOO_MANY_STREAMS' ? this.explain(code) : 'Reply stream interrupted. Tap Refresh to check progress.',
        );
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, STREAM_PAUSE_MS));
      if (control.signal.aborted) return;
    }
  }

  private stopChatStream(): void {
    this.chatStream?.abort();
    this.chatStream = null;
    this.liveReply.set('');
    this.liveTurnId.set(null);
  }

  private explainTurnStatus(status: string): string {
    if (status === 'budget_exhausted') return MESSAGES['BUDGET_EXHAUSTED'];
    if (status === 'egress_denied') return MESSAGES['EGRESS_DENIED'];
    if (status.includes('unavailable') || status.includes('unqualified') || status.includes('missing')) {
      return MESSAGES['PROVIDER_UNAVAILABLE'];
    }
    return `Reply ended with status: ${status}.`;
  }

  private newKey(): string {
    return encode(crypto.getRandomValues(new Uint8Array(16)));
  }

  async loadTasks(append = false): Promise<void> {
    const offset = append ? this.tasks().length : 0;
    await this.load(this.client.read<Page<TaskSummary>>('tasks.list', { limit: TASK_PAGE, offset }), (page) => {
      if (append) {
        const seen = new Set(this.tasks().map((item) => item.task_id));
        this.tasks.set([...this.tasks(), ...page.items.filter((item) => !seen.has(item.task_id))]);
      } else {
        this.tasks.set(page.items);
      }
      this.tasksTotal.set(page.total);
    });
  }

  async openTask(taskId: string): Promise<void> {
    this.message.set('');
    await this.loadTask(taskId);
  }

  /** After an action or a decision. What was said about it stays on the screen. */
  async taskChanged(taskId: string): Promise<void> {
    if (this.view() === 'connected' && this.activeTask()?.task_id === taskId) await this.loadTask(taskId);
  }

  private async loadTask(taskId: string): Promise<void> {
    const closings = this.closings;
    const both = async () => ({
      detail: await this.client.read<TaskDetail>('tasks.read', { task_id: taskId }),
      audit: await this.client.read<Page<AuditView>>('tasks.audit', { task_id: taskId, limit: AUDIT_PAGE, offset: 0 }),
    });
    await this.load(both(), ({ detail, audit }) => {
      if (closings !== this.closings) return;
      this.activeTask.set(detail);
      this.taskAudit.set(audit.items);
      this.taskAuditTotal.set(audit.total);
    });
  }

  async loadMoreAudit(): Promise<void> {
    const task = this.activeTask();
    if (!task) return;
    const more = this.client.read<Page<AuditView>>('tasks.audit', {
      task_id: task.task_id, limit: AUDIT_PAGE, offset: this.taskAudit().length,
    });
    await this.load(more, (audit) => {
      if (this.activeTask()?.task_id !== task.task_id) return;
      this.taskAudit.set([...this.taskAudit(), ...audit.items]);
      this.taskAuditTotal.set(audit.total);
    });
  }

  closeTask(): void {
    this.closings += 1;
    this.work.abandon();
    this.activeTask.set(null);
    this.taskAudit.set([]);
    this.taskAuditTotal.set(0);
  }

  async loadCoding(): Promise<void> {
    await this.load(this.client.read<{ items: CodingTaskSummary[] }>('coding.list'), (reply) =>
      this.codingList.set(reply.items));
  }

  async openCoding(taskId: string): Promise<void> {
    this.message.set('');
    await this.loadCodingTask(taskId);
  }

  async codingChanged(taskId: string): Promise<void> {
    if (this.view() === 'connected' && this.activeCoding()?.task_id === taskId) await this.loadCodingTask(taskId);
  }

  /** From a workflow to its coding task. */
  async showCoding(taskId: string): Promise<void> {
    this.tab.set('coding');
    await this.openCoding(taskId);
  }

  private async loadCodingTask(taskId: string): Promise<void> {
    const closings = this.closings;
    await this.load(this.client.read<CodingSummaryDetail>('coding.read', { task_id: taskId }), (detail) => {
      if (closings === this.closings) this.activeCoding.set(detail);
    });
  }

  closeCoding(): void {
    this.closings += 1;
    this.work.abandon();
    this.activeCoding.set(null);
  }

  async loadWorkflows(): Promise<void> {
    await this.load(this.client.read<{ items: WorkflowView[] }>('workflows.list'), (reply) =>
      this.workflows.set(reply.items));
  }

  async openWorkflow(id: string): Promise<void> {
    this.message.set('');
    await this.loadWorkflow(id);
  }

  async workflowChanged(id: string): Promise<void> {
    if (this.view() === 'connected' && this.activeWorkflow()?.id === id) await this.loadWorkflow(id);
  }

  private async loadWorkflow(id: string): Promise<void> {
    const closings = this.closings;
    await this.load(this.client.read<WorkflowView>('workflows.read', { identifier: id }), (flow) => {
      if (closings === this.closings) this.activeWorkflow.set(flow);
    });
  }

  closeWorkflow(): void {
    this.closings += 1;
    this.work.abandon();
    this.activeWorkflow.set(null);
  }

  async loadStatus(): Promise<void> {
    await this.load(this.client.read<SystemStatusView>('system.status'), (status) => this.statusView.set(status));
  }

  async refreshStatus(): Promise<void> {
    if (await this.loadTimes()) await this.loadStatus();
  }

  private loadTimes(): Promise<boolean> {
    return this.load(this.client.read<Times>('remote.session'), (times) => this.show(times));
  }

  // Stage 2 synthetic test stream (kept for stage=2 compatibility).

  async startStream(): Promise<void> {
    if (this.stream) return;
    const control = (this.stream = new AbortController());
    this.received.set(0);
    this.message.set('');
    try {
      const response = await this.client.signed('remote.test_stream', null, { signal: control.signal });
      this.streaming.set(true);
      const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
      let text = '';
      for (let part = await reader.read(); !part.done; part = await reader.read()) {
        const events = (text + part.value).split('\n\n');
        text = events.pop() ?? '';
        for (const event of events) {
          if (!event.startsWith('data: ')) continue;
          this.received.set((JSON.parse(event.slice(6)) as { number: number }).number);
        }
      }
      this.message.set('The test stream ended.');
    } catch (error) {
      if (!control.signal.aborted) {
        this.message.set(error instanceof Refusal ? this.explain(error.code) : 'The test stream was cut off.');
      }
    } finally {
      this.stream = null;
      this.streaming.set(false);
    }
    if (!control.signal.aborted && this.view() === 'connected') await this.refresh();
  }

  stopStream(): void {
    this.stream?.abort();
  }

  protected time(seconds: number): string {
    return formatDuration(seconds);
  }

  private async refresh(): Promise<void> {
    this.lastRefreshMs = Date.now();
    this.refreshAt = this.lastRefreshMs + REFRESH_SECONDS * 1000;
    if (!(await this.loadTimes())) return;
    if (this.stage() >= 3) await this.refreshActiveTab(true);
    if (this.stage() >= 4 && this.models().length === 0 && !this.mockMode()) await this.loadModels();
  }

  private async refreshActiveTab(includeStatus: boolean): Promise<void> {
    const active = this.tab();
    if (includeStatus || active === 'status') {
      await this.loadStatus();
      if (active === 'status') return;
    }
    if (active === 'chats') {
      const open = this.activeChat();
      // After a lost connection too: a message that was sent must not stay out of sight.
      if (open) {
        if (!this.chatStream) await this.loadChat(open.id);
      } else if (!this.streaming()) {
        await this.loadChats(false);
      }
    } else if (active === 'tasks') {
      await this.loadTasks(false);
    } else if (active === 'coding') {
      await this.loadCoding();
    } else if (active === 'workflows') {
      await this.loadWorkflows();
      // A new plan needs a chat. After a new sign-in, the chats are not loaded yet.
      if (!this.chats().length) await this.loadChats(false);
    }
  }

  private show(times: Times): void {
    this.end.set(Date.now() + times.seconds_left * 1000);
    this.idleEnd = Date.now() + times.idle_seconds_left * 1000;
    this.refreshAt = Date.now() + REFRESH_SECONDS * 1000;
    this.stage.set(times.stage ?? 2);
    const ready = this.stage() >= 3;
    if (ready !== this.stopReady()) {
      this.stopReady.set(ready);
      void this.device.rememberStop(ready).catch(() => undefined);
    }
    this.chatWrite.set(Boolean(times.chat_write));
    this.chatCreate.set(Boolean(times.chat_create));
    this.chatCloud.set(Boolean(times.chat_cloud));
    this.view.set('connected');
    this.count();
  }

  private count(): void {
    this.left.set(Math.max(0, Math.round((this.end() - Date.now()) / 1000)));
    this.idle.set(Math.max(0, Math.round((this.idleEnd - Date.now()) / 1000)));
  }

  private tick(): void {
    if (this.view() !== 'connected') return;
    this.count();
    // It can name a chat or the text of a message.
    const message = this.message();
    if (this.left() === 0 || this.idle() === 0) this.message.set('');
    if (this.left() === 0) {
      // The laptop has ended the session now, even if its answer cannot reach the phone.
      this.stopStream();
      this.clearPrivateData(true);
      this.view.set('offline');
      void this.refresh();
      return;
    }
    if (this.idle() === 0) {
      // A request can have given more time since the last answer. Nothing is shown before the
      // laptop has said so, and nothing is kept if it does not.
      this.view.set('loading');
      void this.loadTimes().then((known) => {
        if (known && !this.message()) this.message.set(message);
        if (known || this.view() === 'connected') return;
        this.stopStream();
        this.clearPrivateData(true);
      });
      return;
    }
    if (!document.hidden && Date.now() >= this.refreshAt) void this.refresh();
  }

  /** ``keepText``: the session ended by itself. Text that was not sent stays in the memory of this
   * page until the next sign-in, and a lost message is still looked for. */
  private clearPrivateData(keepText = false): void {
    this.session += 1;
    this.work.reset();
    this.stopChatStream();
    this.putDraftAway();
    this.wanted = null;
    if (!keepText) {
      this.drafts.clear();
      this.pendingSends.clear();
      this.createKey = '';
    }
    this.statusView.set(null);
    this.chats.set([]);
    this.chatsTotal.set(0);
    this.activeChat.set(null);
    this.tasks.set([]);
    this.tasksTotal.set(0);
    this.activeTask.set(null);
    this.taskAudit.set([]);
    this.taskAuditTotal.set(0);
    this.codingList.set([]);
    this.activeCoding.set(null);
    this.workflows.set([]);
    this.activeWorkflow.set(null);
    this.models.set([]);
    this.expiredModels.set([]);
    this.selectedProfile.set('');
    this.pendingReview.set(null);
    this.pendingRetryHint.set('');
    this.renaming.set(false);
  }

  private async forgetDevice(): Promise<void> {
    this.stopReady.set(false);
    await this.device.forget();
  }

  private explain(code: string): string {
    return MESSAGES[code] ?? 'The laptop refused this request.';
  }

  private failed(error: unknown, back?: View): void {
    const code = error instanceof Refusal ? error.code : '';
    const name = error instanceof DOMException ? ` (${error.name})` : '';
    this.message.set(code ? this.explain(code) : `The passkey was not used${name}. Try again.`);
    if (code === 'NOT_PAIRED') {
      this.client.binding = '';
      this.clearPrivateData();
      void this.forgetDevice();
      this.view.set('unpaired');
    } else if (NO_SESSION.has(code)) {
      this.client.binding = '';
      this.clearPrivateData(true);
      this.view.set('signed_out');
    } else if (code === 'OFFLINE' || code === 'REMOTE_OFF') {
      this.view.set('offline');
    } else if (back) {
      this.view.set(back);
    } else if (this.view() === 'loading') {
      this.view.set('offline');
    }
  }

  private async run(work: () => Promise<void>, back?: View): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.message.set('');
    try {
      await work();
    } catch (error) {
      this.failed(error, back);
    } finally {
      this.busy.set(false);
    }
  }
}
