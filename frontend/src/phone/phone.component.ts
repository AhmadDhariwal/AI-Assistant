import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { DeviceService } from './device';
import {
  AuditView,
  CodingSummaryDetail,
  CodingTaskSummary,
  ConversationDetail,
  ConversationSummary,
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
  TurnView,
  WorkflowView,
} from './models';
import { PhoneClient, Refusal, parseSseChunk } from './client';
import { PhoneMarkdownComponent } from './phone-markdown.component';
import { formatClockTime, formatDuration, formatMicroUsd } from './safe-text';

type View = 'loading' | 'unsupported' | 'offline' | 'unpaired' | 'ready' | 'compare' | 'signed_out' | 'connected';

const CODE = /^#pair=([A-Za-z0-9_-]{22})$/;
const CHECK_MS = 2000;
const REFRESH_SECONDS = 30;
const VISIBILITY_THROTTLE_MS = 5000;
const CHAT_PAGE = 20;
const MSG_PAGE = 50;
const TASK_PAGE = 20;
const AUDIT_PAGE = 50;

const MESSAGES: Record<string, string> = {
  PAIRING_REFUSED: 'The code was used, wrong or older than 60 seconds. Show a new code on the laptop and scan it.',
  SIGN_IN_FAILED: 'The laptop did not accept this sign-in. Try again.',
  UNAUTHORIZED: 'The session has ended. Sign in again.',
  SESSION_ENDED: 'The session has ended. Sign in again.',
  NOT_PAIRED: 'The laptop has removed this phone. Pair it again from the laptop.',
  REMOTE_OFF: 'Remote access is off. Turn it on at the laptop.',
  OFFLINE: 'The laptop did not answer. Check that Tailscale is on and that remote access is turned on at the laptop.',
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
  CONFIRMATION_REQUIRED: 'Fresh fingerprint confirmation is required or expired. Confirm again.',
  CONFIRMATION_FAILED: 'Fingerprint confirmation was not accepted. Try again.',
  NOT_ENOUGH_TIME_LEFT: 'Not enough remote time left for this action.',
  EGRESS_DENIED: 'Blocked by privacy rules. Remove sensitive data before sending to a cloud model.',
  REDACTION_REQUIRED: 'Blocked by privacy rules. Remove personal data before sending to a cloud model.',
  INPUT_LIMIT: 'The message or history is too long for this model.',
};

@Component({
  selector: 'ph-root',
  standalone: true,
  imports: [PhoneMarkdownComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './phone.component.html',
})
export class PhoneComponent implements OnInit {
  private readonly client = inject(PhoneClient);
  private readonly device = inject(DeviceService);
  private readonly destroyRef = inject(DestroyRef);

  readonly view = signal<View>('loading');
  readonly busy = signal(false);
  readonly message = signal('');
  readonly number = signal('');
  readonly left = signal(0);
  readonly idle = signal(0);
  readonly hasDevice = signal(false);
  readonly stage = signal(2);
  readonly streaming = signal(false);
  readonly received = signal(0);

  // Emergency Stop state (never marked done without laptop confirmation).
  readonly stopAsk = signal(false);
  readonly stopBusy = signal(false);
  readonly stopBanner = signal<{ kind: 'confirmed' | 'unconfirmed' | 'pending'; text: string } | null>(null);

  // Stage 3 tab & data state.
  readonly tab = signal<PhoneTab>('chats');
  readonly statusView = signal<SystemStatusView | null>(null);
  readonly chats = signal<ConversationSummary[]>([]);
  readonly chatsTotal = signal(0);
  readonly activeChat = signal<ConversationDetail | null>(null);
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
    review: ChatConsentReview;
    text: string;
    profileKey: string;
    expectedRevision: number;
    includeHistory: boolean;
  } | null>(null);
  readonly pendingRetryHint = signal('');

  readonly selectedModel = computed(() => {
    const key = this.selectedProfile();
    if (!key) return null;
    return this.models().find((item) => item.profile_key === key) ?? null;
  });
  readonly needsFingerprint = computed(() => this.selectedModel()?.kind === 'cloud');

  readonly endClock = computed(() => (this.left() > 0 ? formatClockTime(this.end) : ''));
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
  private end = 0;
  private idleEnd = 0;
  private refreshAt = 0;
  private lastRefreshMs = 0;
  private stream: AbortController | null = null;
  private chatStream: AbortController | null = null;
  private lastEventCursor = 0;
  private pendingSend: {
    conversationId: string;
    text: string;
    expectedRevision: number;
    profileKey: string;
    includeHistory: boolean;
    idempotencyKey: string;
    needsConfirmation: boolean;
  } | null = null;

  ngOnInit(): void {
    if (window.isSecureContext && 'serviceWorker' in navigator) {
      void navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).catch(() => undefined);
    }
    const timer = setInterval(() => this.tick(), 1000);
    const pageShown = () => {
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
      this.hasDevice.set(Boolean(saved));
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
      this.hasDevice.set(true);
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
      this.hasDevice.set(Boolean(saved));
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

  async signOut(): Promise<void> {
    this.stopStream();
    this.stopChatStream();
    await this.run(async () => {
      await this.client.signed('remote.sign_out', {});
      this.client.binding = '';
      this.clearPrivateData();
      this.view.set('signed_out');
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
    try {
      const result: StopResponse = await this.client.emergencyStop();
      if (result.stop_active) {
        this.stopBanner.set({
          kind: 'confirmed',
          text: `Emergency Stop confirmed by the laptop (generation ${result.stop_generation}). Reset stays on the laptop.`,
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

  async loadChats(append = false): Promise<void> {
    try {
      const offset = append ? this.chats().length : 0;
      const page = await this.client.read<Page<ConversationSummary>>('chats.list', { limit: CHAT_PAGE, offset });
      if (append) {
        const seen = new Set(this.chats().map((item) => item.id));
        this.chats.set([...this.chats(), ...page.items.filter((item) => !seen.has(item.id))]);
      } else {
        this.chats.set(page.items);
      }
      this.chatsTotal.set(page.total);
    } catch (error) {
      this.failed(error);
    }
  }

  async openChat(id: string): Promise<void> {
    this.message.set('');
    try {
      const detail = await this.client.read<ConversationDetail>('chats.read', {
        conversation_id: id, after: 0, limit: MSG_PAGE,
      });
      this.activeChat.set(detail);
    } catch (error) {
      this.failed(error);
    }
  }

  async loadMoreMessages(): Promise<void> {
    const current = this.activeChat();
    if (!current || current.messages.length === 0) return;
    const after = current.messages[current.messages.length - 1].sequence;
    try {
      const page = await this.client.read<ConversationDetail>('chats.read', {
        conversation_id: current.id, after, limit: MSG_PAGE,
      });
      if (page.messages.length > 0) {
        this.activeChat.set({ ...page, messages: [...current.messages, ...page.messages] });
      } else {
        this.activeChat.set({ ...current, active_turn: page.active_turn, revision: page.revision });
      }
    } catch (error) {
      this.failed(error);
    }
  }

  closeChat(): void {
    this.stopChatStream();
    this.renaming.set(false);
    this.pendingReview.set(null);
    this.pendingRetryHint.set('');
    this.activeChat.set(null);
  }

  // Stage 4 chat actions.

  async loadModels(): Promise<void> {
    try {
      const reply = await this.client.read<PhoneModelsResponse>('remote.models');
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
    } catch (error) {
      this.failed(error);
    }
  }

  setDraft(value: string): void {
    this.draft.set(value);
    if (this.pendingSend && this.pendingSend.text !== value) {
      this.pendingSend = null;
      this.pendingRetryHint.set('');
    }
  }

  setSelectedProfile(value: string): void {
    this.selectedProfile.set(value);
    this.pendingSend = null;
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
      const key = this.newKey();
      const response = await this.client.signed(
        'chats.create',
        { title: '' },
        { idempotencyKey: key },
      );
      const created = (await response.json()) as ConversationSummary;
      await this.loadChats(false);
      await this.openChat(created.id);
    } catch (error) {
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
      this.activeChat.set({ ...chat, title: updated.title, revision: updated.revision, updated_at: updated.updated_at });
      this.chats.update((list) => list.map((item) => (item.id === updated.id ? updated : item)));
      this.renaming.set(false);
    } catch (error) {
      if (error instanceof Refusal && error.code === 'STALE_VERSION') {
        await this.openChat(chat.id);
      }
      this.failed(error);
    } finally {
      this.chatBusy.set(false);
    }
  }

  async submitMessage(): Promise<void> {
    const chat = this.activeChat();
    const text = this.draft();
    if (!chat || !text.trim() || this.chatBusy()) return;
    this.message.set('');
    this.pendingRetryHint.set('');

    if (this.needsFingerprint()) {
      await this.reviewCloudMessage(chat, text);
      return;
    }

    const profileKey = this.selectedProfile();
    if (!this.mockMode() && !profileKey) {
      this.message.set('Choose a model before sending.');
      return;
    }
    const existing = this.pendingSend;
    const reuse =
      existing &&
      !existing.needsConfirmation &&
      existing.conversationId === chat.id &&
      existing.text === text &&
      existing.expectedRevision === chat.revision &&
      existing.profileKey === profileKey;
    const idempotencyKey = reuse ? existing.idempotencyKey : this.newKey();
    this.pendingSend = {
      conversationId: chat.id,
      text,
      expectedRevision: chat.revision,
      profileKey,
      includeHistory: true,
      idempotencyKey,
      needsConfirmation: false,
    };
    await this.dispatchSend(chat.id, {
      text,
      expected_revision: chat.revision,
      mode: 'conversation',
      ...(profileKey ? { provider_profile: profileKey } : {}),
      include_history: true,
    }, idempotencyKey);
  }

  private async reviewCloudMessage(chat: ConversationDetail, text: string): Promise<void> {
    const profileKey = this.selectedProfile();
    const includeHistory = this.includeHistory();
    this.chatBusy.set(true);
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
      this.pendingReview.set({
        review,
        text,
        profileKey,
        expectedRevision: chat.revision,
        includeHistory,
      });
    } catch (error) {
      this.failed(error);
    } finally {
      this.chatBusy.set(false);
    }
  }

  cancelCloudReview(): void {
    this.pendingReview.set(null);
  }

  async confirmCloudSend(): Promise<void> {
    const chat = this.activeChat();
    const pending = this.pendingReview();
    if (!chat || !pending || this.chatBusy()) return;
    this.chatBusy.set(true);
    this.message.set('');
    this.pendingRetryHint.set('');
    let confirmation = '';
    try {
      const saved = await this.device.load();
      if (!saved) throw new Refusal('NOT_PAIRED');
      const consentBody = {
        profile_key: pending.profileKey,
        text: pending.text,
        expected_revision: pending.expectedRevision,
        include_history: pending.includeHistory,
        confirmed: true,
        review_digest: pending.review.context_digest,
      };
      const startResp = await this.client.signed('remote.confirm_start', {
        operation: 'chats.consent',
        params: { conversation_id: chat.id },
        body: consentBody,
      });
      const { challenge } = (await startResp.json()) as { challenge: string };
      const proof = await this.device.usePasskey(challenge, saved.passkey);
      const confirmResp = await this.client.signed('remote.confirm', proof);
      confirmation = ((await confirmResp.json()) as { confirmation: string }).confirmation;

      const consentResp = await this.client.signed('chats.consent', consentBody, {
        params: { conversation_id: chat.id },
        confirmation,
      });
      const consent = (await consentResp.json()) as ChatConsentResponse;
      const idempotencyKey = this.newKey();
      this.pendingReview.set(null);
      this.pendingSend = {
        conversationId: chat.id,
        text: pending.text,
        expectedRevision: pending.expectedRevision,
        profileKey: pending.profileKey,
        includeHistory: pending.includeHistory,
        idempotencyKey,
        needsConfirmation: true,
      };
      this.chatBusy.set(false);
      await this.dispatchSend(
        chat.id,
        {
          text: pending.text,
          expected_revision: pending.expectedRevision,
          mode: 'conversation',
          provider_profile: pending.profileKey,
          consent_id: consent.consent_id,
          consent_digest: consent.context_digest,
          include_history: pending.includeHistory,
        },
        idempotencyKey,
        confirmation,
      );
    } catch (error) {
      this.chatBusy.set(false);
      this.pendingReview.set(null);
      this.failed(error);
    }
  }

  private async dispatchSend(
    chatId: string,
    body: Record<string, string | number | boolean | null>,
    idempotencyKey: string,
    confirmation?: string,
  ): Promise<void> {
    if (this.chatBusy()) return;
    this.chatBusy.set(true);
    try {
      const response = await this.client.signed('chats.send', body, {
        params: { conversation_id: chatId },
        idempotencyKey,
        confirmation,
      });
      const turn = (await response.json()) as TurnView;
      this.draft.set('');
      this.pendingSend = null;
      if (turn.state === 'QUEUED' || turn.state === 'GENERATING') {
        this.liveTurnId.set(turn.turn_id);
        this.liveReply.set('');
        void this.followTurnStream(chatId, turn.turn_id, 0);
      } else {
        await this.openChat(chatId);
      }
    } catch (error) {
      if (error instanceof Refusal && error.code === 'OFFLINE') {
        this.pendingRetryHint.set('Connection was lost while sending. Tap "Check status" after reconnecting.');
      } else if (error instanceof Refusal && error.code === 'STALE_VERSION') {
        this.pendingSend = null;
        await this.openChat(chatId);
      }
      this.failed(error);
    } finally {
      this.chatBusy.set(false);
    }
  }

  /** After a lost connection, load state first; never repeat a confirmation. */
  async checkPendingSend(): Promise<void> {
    const pending = this.pendingSend;
    const chat = this.activeChat();
    if (!pending || !chat || this.chatBusy()) return;
    this.chatBusy.set(true);
    this.message.set('');
    try {
      const detail = await this.client.read<ConversationDetail>('chats.read', {
        conversation_id: pending.conversationId, after: 0, limit: MSG_PAGE,
      });
      this.activeChat.set(detail);
      if (detail.revision > pending.expectedRevision || detail.active_turn) {
        this.draft.set('');
        this.pendingSend = null;
        this.pendingRetryHint.set('');
        if (detail.active_turn) {
          this.liveTurnId.set(detail.active_turn.turn_id);
          void this.followTurnStream(detail.id, detail.active_turn.turn_id, 0);
        }
        return;
      }
      if (pending.needsConfirmation) {
        this.pendingSend = null;
        this.pendingRetryHint.set('');
        this.message.set('The cloud message was not confirmed sent. Review and confirm again if you want to send it.');
        return;
      }
      this.chatBusy.set(false);
      await this.dispatchSend(pending.conversationId, {
        text: pending.text,
        expected_revision: pending.expectedRevision,
        mode: 'conversation',
        ...(pending.profileKey ? { provider_profile: pending.profileKey } : {}),
        include_history: true,
      }, pending.idempotencyKey);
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
      this.stopChatStream();
      await this.openChat(chat.id);
    } catch (error) {
      this.failed(error);
    }
  }

  private async followTurnStream(chatId: string, turnId: string, cursor: number, attempt = 0): Promise<void> {
    this.stopChatStream();
    const control = (this.chatStream = new AbortController());
    this.liveTurnId.set(turnId);
    this.lastEventCursor = cursor;
    let shouldReload = false;
    let dropped = false;
    try {
      const response = await this.client.signed('chats.events', null, {
        params: { conversation_id: chatId, turn_id: turnId, cursor },
        signal: control.signal,
      });
      const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = '';
      for (let part = await reader.read(); !part.done; part = await reader.read()) {
        const parsed = parseSseChunk(buffer, part.value);
        buffer = parsed.rest;
        for (const ev of parsed.events) {
          if (ev.id !== null) this.lastEventCursor = ev.id;
          if (ev.event === 'text_delta') {
            const payload = JSON.parse(ev.data) as { text?: string };
            if (payload.text) this.liveReply.update((prev) => prev + payload.text);
          } else if (ev.event === 'error') {
            const payload = JSON.parse(ev.data) as { status?: string };
            if (payload.status) this.message.set(this.explainTurnStatus(payload.status));
            shouldReload = true;
          } else if (ev.event === 'done') {
            shouldReload = true;
          }
        }
      }
      shouldReload = true;
    } catch (error) {
      if (!control.signal.aborted) {
        if (error instanceof Refusal && (error.code === 'STREAM_RESYNC_REQUIRED' || error.code === 'TOO_MANY_STREAMS')) {
          shouldReload = true;
          if (error.code === 'TOO_MANY_STREAMS') this.message.set(this.explain(error.code));
        } else if (error instanceof Refusal && (error.code === 'UNAUTHORIZED' || error.code === 'SESSION_ENDED' || error.code === 'NOT_PAIRED')) {
          this.failed(error);
        } else {
          dropped = true;
          shouldReload = true;
        }
      }
    } finally {
      if (this.chatStream === control) {
        this.chatStream = null;
      }
    }
    if (shouldReload && this.activeChat()?.id === chatId && this.view() === 'connected') {
      const detail = await this.client.read<ConversationDetail>('chats.read', {
        conversation_id: chatId, after: 0, limit: MSG_PAGE,
      }).catch(() => null);
      if (detail) {
        this.activeChat.set(detail);
        if (dropped && detail.active_turn?.turn_id === turnId && attempt < 2) {
          void this.followTurnStream(chatId, turnId, this.lastEventCursor, attempt + 1);
          return;
        }
        if (dropped && detail.active_turn?.turn_id === turnId) {
          this.message.set('Reply stream interrupted. Tap Refresh to check progress.');
        }
        if (!detail.active_turn) {
          this.liveReply.set('');
          this.liveTurnId.set(null);
        }
      } else if (dropped) {
        this.message.set('Reply stream interrupted. Reloading chat state failed.');
      }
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
    return typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
  }

  async loadTasks(append = false): Promise<void> {
    try {
      const offset = append ? this.tasks().length : 0;
      const page = await this.client.read<Page<TaskSummary>>('tasks.list', { limit: TASK_PAGE, offset });
      if (append) {
        const seen = new Set(this.tasks().map((item) => item.task_id));
        this.tasks.set([...this.tasks(), ...page.items.filter((item) => !seen.has(item.task_id))]);
      } else {
        this.tasks.set(page.items);
      }
      this.tasksTotal.set(page.total);
    } catch (error) {
      this.failed(error);
    }
  }

  async openTask(taskId: string): Promise<void> {
    this.message.set('');
    try {
      const detail = await this.client.read<TaskDetail>('tasks.read', { task_id: taskId });
      const audit = await this.client.read<Page<AuditView>>('tasks.audit', {
        task_id: taskId, limit: AUDIT_PAGE, offset: 0,
      });
      this.activeTask.set(detail);
      this.taskAudit.set(audit.items);
      this.taskAuditTotal.set(audit.total);
    } catch (error) {
      this.failed(error);
    }
  }

  async loadMoreAudit(): Promise<void> {
    const task = this.activeTask();
    if (!task) return;
    try {
      const audit = await this.client.read<Page<AuditView>>('tasks.audit', {
        task_id: task.task_id, limit: AUDIT_PAGE, offset: this.taskAudit().length,
      });
      this.taskAudit.set([...this.taskAudit(), ...audit.items]);
      this.taskAuditTotal.set(audit.total);
    } catch (error) {
      this.failed(error);
    }
  }

  closeTask(): void {
    this.activeTask.set(null);
    this.taskAudit.set([]);
    this.taskAuditTotal.set(0);
  }

  async loadCoding(): Promise<void> {
    try {
      const reply = await this.client.read<{ items: CodingTaskSummary[] }>('coding.list');
      this.codingList.set(reply.items);
    } catch (error) {
      this.failed(error);
    }
  }

  async openCoding(taskId: string): Promise<void> {
    this.message.set('');
    try {
      this.activeCoding.set(await this.client.read<CodingSummaryDetail>('coding.read', { task_id: taskId }));
    } catch (error) {
      this.failed(error);
    }
  }

  closeCoding(): void {
    this.activeCoding.set(null);
  }

  async loadWorkflows(): Promise<void> {
    try {
      const reply = await this.client.read<{ items: WorkflowView[] }>('workflows.list');
      this.workflows.set(reply.items);
    } catch (error) {
      this.failed(error);
    }
  }

  async openWorkflow(id: string): Promise<void> {
    this.message.set('');
    try {
      this.activeWorkflow.set(await this.client.read<WorkflowView>('workflows.read', { identifier: id }));
    } catch (error) {
      this.failed(error);
    }
  }

  closeWorkflow(): void {
    this.activeWorkflow.set(null);
  }

  async loadStatus(): Promise<void> {
    try {
      this.statusView.set(await this.client.read<SystemStatusView>('system.status'));
    } catch (error) {
      this.failed(error);
    }
  }

  async refreshStatus(): Promise<void> {
    try {
      this.show(await this.client.read<Times>('remote.session'));
      await this.loadStatus();
    } catch (error) {
      this.failed(error);
    }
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
    try {
      this.show(await this.client.read<Times>('remote.session'));
      if (this.stage() >= 3) {
        await this.refreshActiveTab(true);
      }
      if (this.stage() >= 4 && this.models().length === 0 && !this.mockMode()) {
        await this.loadModels();
      }
    } catch (error) {
      this.failed(error);
    }
  }

  private async refreshActiveTab(includeStatus: boolean): Promise<void> {
    const active = this.tab();
    if (includeStatus || active === 'status') {
      await this.loadStatus();
      if (active === 'status') return;
    }
    if (active === 'chats') {
      if (!this.streaming() && !this.liveTurnId()) await this.loadChats(false);
    } else if (active === 'tasks') {
      await this.loadTasks(false);
    } else if (active === 'coding') {
      await this.loadCoding();
    } else if (active === 'workflows') {
      await this.loadWorkflows();
    }
  }

  private show(times: Times): void {
    this.end = Date.now() + times.seconds_left * 1000;
    this.idleEnd = Date.now() + times.idle_seconds_left * 1000;
    this.refreshAt = Date.now() + REFRESH_SECONDS * 1000;
    this.stage.set(times.stage ?? 2);
    this.chatWrite.set(Boolean(times.chat_write));
    this.chatCreate.set(Boolean(times.chat_create));
    this.chatCloud.set(Boolean(times.chat_cloud));
    this.view.set('connected');
    this.count();
  }

  private count(): void {
    this.left.set(Math.max(0, Math.round((this.end - Date.now()) / 1000)));
    this.idle.set(Math.max(0, Math.round((this.idleEnd - Date.now()) / 1000)));
  }

  private tick(): void {
    if (this.view() !== 'connected') return;
    this.count();
    if (!document.hidden && Date.now() >= this.refreshAt) void this.refresh();
  }

  private clearPrivateData(): void {
    this.stopChatStream();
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
    this.draft.set('');
    this.pendingReview.set(null);
    this.pendingSend = null;
    this.pendingRetryHint.set('');
    this.renaming.set(false);
  }

  private async forgetDevice(): Promise<void> {
    this.hasDevice.set(false);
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
    } else if (code === 'UNAUTHORIZED' || code === 'SESSION_ENDED') {
      this.client.binding = '';
      this.clearPrivateData();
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
