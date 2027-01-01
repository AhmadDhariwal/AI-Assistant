import { Injectable, computed, inject, signal } from '@angular/core';
import { withActionKey } from '../api/action-key';
import { ApiClientService } from '../api/api-client.service';
import {
  ApiError,
  ConversationDetail,
  ConversationSummary,
  EVENT_STATUS_TEXT,
  MessageRequest,
  ModelOption,
  TurnMode,
  VoiceCommandAction,
  VoiceView,
} from '../api/api.models';
import { TurnStreamService } from '../streaming/turn-stream.service';
import { generateIdempotencyKey } from '../utils/format.util';
import { SystemStore } from './system.store';
import { firstValueFrom } from 'rxjs';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { ConfirmDialogData, UiConfirmDialogComponent } from '../../shared/components/ui-confirm-dialog/ui-confirm-dialog.component';
import { formatMicroUsd } from '../utils/format.util';
import { ToastStore } from './toast.store';

const PAGE_SIZE = 50;

function isDeleted(err: unknown): boolean {
  return err instanceof ApiError && err.code === 'CONVERSATION_DELETED';
}

interface PendingDraftKey {
  conversationId: string;
  text: string;
  mode: TurnMode;
  profileKey: string | null;
  includeHistory: boolean;
  key: string;
}

@Injectable({ providedIn: 'root' })
export class ConversationStore {
  private readonly api = inject(ApiClientService);
  private readonly stream = inject(TurnStreamService);
  private readonly system = inject(SystemStore);
  private readonly toasts = inject(ToastStore);
  private readonly dialogs = inject(UiDialogService);

  private readonly _conversations = signal<ConversationSummary[]>([]);
  private readonly _total = signal(0);
  private readonly _loadingMore = signal(false);
  private readonly _deleting = signal(false);
  private readonly _searchQuery = signal('');
  private readonly _activeId = signal<string | null>(null);
  private readonly _detail = signal<ConversationDetail | null>(null);
  private readonly _draft = signal('');
  private readonly _mode = signal<TurnMode>('auto');
  private readonly _selectedProfileKey = signal<string>('');
  private readonly _includeHistory = signal(true);

  private readonly _streamingText = signal('');
  private readonly _streamingAttribution = signal('');
  private readonly _statusMessage = signal('');
  private readonly _loadingList = signal(false);
  private readonly _switching = signal(false);
  private readonly _creating = signal(false);
  private readonly _posting = signal(false);
  private readonly _stopping = signal(false);
  private readonly _lastTaskId = signal<string | null>(null);

  // Voice lease state
  private readonly _voiceLease = signal<VoiceView | null>(null);
  private readonly _voiceSpoken = signal(false);
  private readonly _voiceStatus = signal('');
  private voicePollTimer: ReturnType<typeof setTimeout> | null = null;
  private voiceTicket = 0;

  private pendingKey: PendingDraftKey | null = null;
  private pendingCreate: Promise<ConversationSummary | null> | null = null;
  private deleteBusy = false;
  private selectTicket = 0;
  private refreshTicket = 0;
  private appliedRefresh = 0;
  private listTicket = 0;
  private appliedList = 0;
  private readonly streamingTurnId = signal<string | null>(null);

  readonly conversations = this._conversations.asReadonly();
  readonly hasMore = computed(() => this._conversations().length < this._total());
  readonly remaining = computed(() => this._total() - this._conversations().length);
  readonly loadingMore = this._loadingMore.asReadonly();
  readonly deleting = this._deleting.asReadonly();
  readonly searchQuery = this._searchQuery.asReadonly();
  readonly activeId = this._activeId.asReadonly();
  readonly detail = this._detail.asReadonly();
  readonly draft = this._draft.asReadonly();
  readonly mode = this._mode.asReadonly();
  readonly selectedProfileKey = this._selectedProfileKey.asReadonly();
  readonly includeHistory = this._includeHistory.asReadonly();
  // Deltas belong to the turn the saved conversation still reports as active. When a refresh
  // delivers the saved reply, both change in one signal update and are never shown together.
  readonly streamingText = computed(() =>
    this.streamingTurnId() !== null && this._detail()?.active_turn?.turn_id === this.streamingTurnId()
      ? this._streamingText()
      : '',
  );
  readonly streamingAttribution = this._streamingAttribution.asReadonly();
  readonly statusMessage = this._statusMessage.asReadonly();
  readonly loadingList = this._loadingList.asReadonly();
  readonly switching = this._switching.asReadonly();
  readonly creating = this._creating.asReadonly();
  readonly posting = this._posting.asReadonly();
  readonly stopping = this._stopping.asReadonly();
  readonly lastTaskId = this._lastTaskId.asReadonly();
  readonly voiceLease = this._voiceLease.asReadonly();
  readonly voiceSpoken = this._voiceSpoken.asReadonly();
  readonly voiceStatus = this._voiceStatus.asReadonly();

  readonly filteredConversations = computed(() => {
    const q = this._searchQuery().trim().toLowerCase();
    const list = this._conversations();
    if (!q) return list;
    return list.filter((c) => (c.title || 'Untitled conversation').toLowerCase().includes(q));
  });

  readonly selectedModel = computed<ModelOption | null>(() => {
    const key = this._selectedProfileKey();
    if (!key) return null;
    return this.system.availableModels().find((m) => m.profile_key === key) ?? null;
  });

  readonly isOfflineTaskDraft = computed(
    () => this._mode() !== 'conversation' && this._draft().startsWith('/task '),
  );

  readonly requiresCloudConsent = computed(() => {
    const model = this.selectedModel();
    return Boolean(model?.isCloud) && this.system.liveChatEnabled() && !this.isOfflineTaskDraft();
  });

  readonly activeTurn = computed(() => this._detail()?.active_turn ?? null);

  readonly busy = computed(
    () => this._switching() || this._posting() || this._stopping() || Boolean(this.activeTurn()),
  );

  readonly admissionReason = computed(() => {
    if (this.system.connection() === 'unpaired') return 'Authentication expired. Sign in again.';
    if (this.system.stopActive()) return 'Emergency Stop is active. Reset Stop explicitly to resume.';
    if (this._switching() || this._creating()) return 'Conversation loading. Please wait.';
    if (this.activeTurn()) return 'Previous response still generating. Stop it or wait.';
    if (this._posting() || this._stopping()) return 'Request in progress. Please wait.';
    if (!this._draft().trim()) return 'Type a message.';
    if (new TextEncoder().encode(this._draft()).length > 4000) return 'Input limit exceeded. Shorten your message.';
    if (!this.isOfflineTaskDraft() && !this.system.mockMode()) {
      if (!this._selectedProfileKey()) return 'Choose a model.';
      if (!this.selectedModel()) return 'Selected model unavailable. Choose another model.';
      if (this.requiresCloudConsent() && (this.system.budgetStatus() === 'exhausted' ||
          this.system.availableMicroUsd() < this.selectedModel()!.maxReservationMicroUsd)) {
        return 'Budget unavailable for this request.';
      }
    }
    return '';
  });

  // Review is an admissible next step. Authorization is issued only after confirmation.
  readonly canSend = computed(() => !this.admissionReason());

  readonly headerAttribution = computed(() => {
    const model = this.selectedModel();
    if (model) {
      const tag = model.isCloud
        ? 'Cloud'
        : model.evaluationOnly
          ? 'Local · evaluation only'
          : 'Local';
      return `${model.provider} · ${model.model} (${tag})`;
    }
    if (this.system.mockMode()) return 'Offline fixture';
    return 'Offline · no active model';
  });

  setSearchQuery(query: string): void {
    this._searchQuery.set(query);
  }

  setDraft(text: string): void {
    this._draft.set(text);
  }

  setMode(mode: TurnMode): void {
    this._mode.set(mode);
  }

  setSelectedProfileKey(key: string): void {
    if (key !== this._selectedProfileKey()) {
      this._selectedProfileKey.set(key);
      this.pendingKey = null;
    }
  }

  setIncludeHistory(include: boolean): void {
    this._includeHistory.set(include);
    this.pendingKey = null;
  }

  setVoiceSpoken(enabled: boolean): void {
    this._voiceSpoken.set(enabled);
    if (!enabled && this._voiceLease()?.phase === 'speaking') {
      void this.sendVoiceCommand('stop_speaking');
    }
  }

  syncDefaultModel(): void {
    const models = this.system.availableModels();
    const current = this._selectedProfileKey();
    // Keep an unavailable explicit selection visible as blocked, never choose a substitute.
    if (current) return;
    if (!this.system.explicitModelSelection() && models.length > 0) {
      this._selectedProfileKey.set(models[0].profile_key);
    } else {
      this._selectedProfileKey.set('');
    }
  }

  async loadConversations(): Promise<ConversationSummary[]> {
    this._loadingList.set(true);
    try {
      // Keep the chats that "Load more" already added.
      return await this.loadPages(this._conversations().length);
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) {
        this.toasts.push(
          err instanceof ApiError ? err.message : 'Unable to load conversations.',
          'error',
        );
      }
      return [];
    } finally {
      this._loadingList.set(false);
    }
  }

  private async loadPages(wanted: number): Promise<ConversationSummary[]> {
    const ticket = ++this.listTicket;
    const loaded = new Map<string, ConversationSummary>();
    let offset = 0;
    let total = 0;
    do {
      const page = await this.api.listConversations(PAGE_SIZE, offset);
      for (const chat of page.items) loaded.set(chat.id, chat);
      offset += page.items.length;
      total = page.total ?? offset;
      if (page.items.length < PAGE_SIZE) break;
    } while (offset < wanted && offset < total);
    if (ticket < this.appliedList) return this._conversations();
    this.appliedList = ticket;
    const items = [...loaded.values()];
    this._conversations.set(items);
    this._total.set(Math.max(total, items.length));
    return items;
  }

  /** Reads one page more. The whole list is read again so that no chat is skipped or repeated. */
  async loadMoreConversations(): Promise<void> {
    if (this._loadingMore() || !this.hasMore()) return;
    this._loadingMore.set(true);
    try {
      await this.loadPages(this._conversations().length + PAGE_SIZE);
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) {
        this.toasts.push(err instanceof ApiError ? err.message : 'Unable to load more conversations.', 'error');
      }
    } finally {
      this._loadingMore.set(false);
    }
  }

  /** Review, owner confirmation, then deletion with the single-use approval. */
  async deleteConversation(id: string): Promise<boolean> {
    if (this.deleteBusy) return false;
    this.deleteBusy = true;
    try {
      const review = await this.api.reviewConversationDeletion(id);
      const confirmed = await firstValueFrom(
        this.dialogs.open<boolean, ConfirmDialogData>(UiConfirmDialogComponent, {
          data: {
            title: 'Delete this chat?',
            message: `“${review.title || 'Untitled conversation'}” and all its messages will be permanently removed.`,
            note: 'Costs, audit records, coding task history and existing backups remain.',
            confirmLabel: 'Delete chat',
            cancelLabel: 'Cancel',
            danger: true,
            focusCancel: true,
          },
        }).closed,
      );
      if (!confirmed) return false;
      this._deleting.set(true);
      await this.api.deleteConversation(id, {
        approval_id: review.approval_id,
        expected_revision: review.revision,
      });
      await this.leaveDeleted(id);
      this.toasts.push('Chat deleted.', 'success');
      return true;
    } catch (err) {
      if (await this.handleDeleted(err, id)) return true;
      this.toasts.push(err instanceof ApiError ? err.message : 'Unable to delete the chat.', 'warning', 8000);
      if (err instanceof ApiError && err.code === 'STALE_VERSION') {
        await this.loadConversations();
        if (this._activeId() === id) await this.refreshActive(id).catch(() => null);
      }
      return false;
    } finally {
      this._deleting.set(false);
      this.deleteBusy = false;
    }
  }

  /** A chat deleted elsewhere is explained and removed here, not reported as a failure. */
  async handleDeleted(err: unknown, id: string): Promise<boolean> {
    if (!isDeleted(err)) return false;
    await this.leaveDeleted(id);
    this.toasts.push('This chat was deleted in another tab or window. Your list is up to date now.', 'info', 8000);
    return true;
  }

  private async leaveDeleted(id: string): Promise<void> {
    const before = this._conversations();
    const at = before.findIndex((c) => c.id === id);
    if (at >= 0) {
      this.appliedList = ++this.listTicket;
      this._conversations.set(before.filter((c) => c.id !== id));
      this._total.update((n) => Math.max(0, n - 1));
    }
    const wasOpen = this._activeId() === id;
    if (wasOpen) this.closeActive();
    await this.loadConversations();
    if (!wasOpen || this._activeId()) return;
    const left = this._conversations();
    const kept = new Set(left.map((c) => c.id));
    const next =
      before.slice(at + 1).find((c) => kept.has(c.id)) ??
      before.slice(0, Math.max(at, 0)).reverse().find((c) => kept.has(c.id)) ??
      left[0];
    if (next) await this.selectConversation(next.id);
  }

  private closeActive(): void {
    this.leaveVoice(false);
    this.selectTicket++;
    this.stream.disconnect();
    this._activeId.set(null);
    this._detail.set(null);
    this._streamingText.set('');
    this._streamingAttribution.set('');
    this._statusMessage.set('');
    this._lastTaskId.set(null);
    this._switching.set(false);
    this.pendingKey = null;
  }

  async createConversation(title = ''): Promise<ConversationSummary | null> {
    if (this._creating()) return null;
    this._creating.set(true);
    const work = (async (): Promise<ConversationSummary | null> => {
      try {
        const created = await withActionKey((key) =>
          this.api.createConversation(title.trim(), key),
        );
        await this.selectConversation(created.id);
        await this.loadConversations();
        return created;
      } catch (err) {
        this.toasts.push(
          err instanceof ApiError ? err.message : 'Unable to create conversation.',
          'error',
        );
        return null;
      } finally {
        this.pendingCreate = null;
        this._creating.set(false);
      }
    })();
    this.pendingCreate = work;
    return work;
  }

  async renameConversation(id: string, title: string): Promise<ConversationSummary | null> {
    const trimmed = title.trim();
    if (!trimmed) return null;
    const current =
      this._detail()?.id === id
        ? this._detail()
        : this._conversations().find((c) => c.id === id) ?? null;
    if (!current) return null;
    try {
      const updated = await this.api.renameConversation(id, {
        title: trimmed,
        expected_revision: current.revision,
      });
      this.appliedList = ++this.listTicket;
      this._conversations.update((list) =>
        list.map((c) => (c.id === id ? updated : c)),
      );
      if (this._detail()?.id === id) {
        this._detail.update((d) =>
          d ? { ...d, title: updated.title, revision: updated.revision, updated_at: updated.updated_at } : d,
        );
      }
      this.toasts.push('Conversation renamed.', 'success');
      return updated;
    } catch (err) {
      if (await this.handleDeleted(err, id)) return null;
      if (err instanceof ApiError && err.status === 409) {
        await this.refreshActive(id);
        await this.loadConversations();
        this.toasts.push('Conversation changed on server; reloaded latest state.', 'warning');
      } else {
        this.toasts.push(
          err instanceof ApiError ? err.message : 'Unable to rename conversation.',
          'error',
        );
      }
      return null;
    }
  }

  async ensureActiveConversation(): Promise<ConversationDetail | null> {
    const current = this._detail();
    if (current) return current;
    if (this.pendingCreate) {
      await this.pendingCreate;
      const afterPending = this._detail();
      if (afterPending) return afterPending;
    }
    const activeId = this._activeId();
    if (activeId) {
      const loaded = await this.refreshActive(activeId);
      if (loaded) return loaded;
    }
    const created = await this.createConversation('');
    if (!created) return null;
    return this._detail();
  }

  async refreshActive(id?: string): Promise<ConversationDetail | null> {
    const target = id ?? this._activeId();
    if (!target) return null;
    const ticket = ++this.refreshTicket;

    let current = await this.api.getConversation(target, 0, 100);
    const messages = [...current.messages];
    while (current.messages.length === 100) {
      const lastSeq = current.messages[current.messages.length - 1].sequence;
      current = await this.api.getConversation(target, lastSeq, 100);
      messages.push(...current.messages);
    }
    if (this._activeId() !== target) return null;
    // A slower, older response must not replace newer saved state.
    if (ticket < this.appliedRefresh) return this._detail();
    this.appliedRefresh = ticket;
    const merged: ConversationDetail = { ...current, messages };
    this._detail.set(merged);

    const latestTask = [...messages].reverse().find((m) => m.linked_task_id)?.linked_task_id ?? null;
    if (latestTask) this._lastTaskId.set(latestTask);
    return merged;
  }

  async selectConversation(id: string): Promise<void> {
    this.leaveVoice(true);
    const ticket = ++this.selectTicket;
    this.stream.disconnect();
    this._activeId.set(id);
    this._detail.set(null);
    this._streamingText.set('');
    this._streamingAttribution.set('');
    this.pendingKey = null;
    this._switching.set(true);
    this._statusMessage.set('Loading conversation…');

    try {
      const detail = await this.refreshActive(id);
      if (ticket !== this.selectTicket || !detail) return;
      this._statusMessage.set('');
      if (detail.active_turn) {
        this.attachStream(id, detail.active_turn.events_path, detail.active_turn.turn_id, '');
      }
    } catch (err) {
      if (ticket === this.selectTicket) {
        this._statusMessage.set('');
        if (await this.handleDeleted(err, id)) return;
        this.toasts.push(
          err instanceof ApiError ? err.message : 'Unable to load conversation.',
          'error',
        );
      }
    } finally {
      if (ticket === this.selectTicket) {
        this._switching.set(false);
      }
    }
  }

  async sendMessage(overrideText?: string, isHealthCheck = false, chatHandoff = false): Promise<boolean> {
    if (this.system.stopActive() || this._posting() || this._switching() || this._stopping() || this.activeTurn()) {
      return false;
    }

    const rawText = isHealthCheck ? '/task system_health' : (overrideText ?? this._draft());
    const text = rawText.trim();
    if (!text) return false;

    const mode: TurnMode = isHealthCheck ? 'auto' : this._mode();
    const offlineTask = !chatHandoff && mode !== 'conversation' && text.startsWith('/task ');
    const model = isHealthCheck || offlineTask ? null : this.selectedModel();
    const needCloudConsent = Boolean(model?.isCloud);
    if (!isHealthCheck && this.admissionReason()) {
      this._statusMessage.set(this.admissionReason());
      return false;
    }
    const includeHistory = this._includeHistory();
    const snapshot = JSON.stringify([rawText, mode, model?.profile_key, includeHistory]);

    const voiceLeaseId =
      !isHealthCheck && this._voiceLease()?.phase === 'preview'
        ? this._voiceLease()?.lease_id ?? null
        : null;

    this._posting.set(true);
    this._statusMessage.set('Sending…');
    let target = this._activeId();

    try {
      const active = await this.ensureActiveConversation();
      if (!active) return false;
      const id = active.id;
      target = id;
      const profileKey = model ? model.profile_key : null;
      const unchanged = () => this._activeId() === id &&
        this._detail()?.revision === active.revision &&
        JSON.stringify([overrideText ?? this._draft(), this._mode(),
          this.selectedModel()?.profile_key, this._includeHistory()]) === snapshot &&
        !this.system.stopActive();

      let reviewedDigest: string | undefined;
      if (model && needCloudConsent) {
        const review = await this.api.request<{
          provider: string; model: string; conversation_revision: number;
          context_digest: string; max_reservation_micro_usd: number;
          messages: { role: string; text: string }[];
        }>(`/api/v1/conversations/${encodeURIComponent(id)}/consent/review`, {
          method: 'POST', body: {
            profile_key: model.profile_key, text: rawText, expected_revision: active.revision,
            include_history: includeHistory,
          },
        });
        if (!unchanged()) {
          this._statusMessage.set('Request changed. Review and send again.');
          return false;
        }
        this._statusMessage.set('Cloud consent required. Review the exact request.');
        const confirmed = await firstValueFrom(this.dialogs.open<boolean, ConfirmDialogData>(
          UiConfirmDialogComponent, { data: {
            title: 'Review & Send', confirmLabel: 'Confirm & Send', cancelLabel: 'Cancel',
            message: `Send to ${review.provider} / ${review.model}. ` +
              `${includeHistory ? 'Completed conversation history included' : 'This message only'}. ` +
              `Maximum reservation ${formatMicroUsd(review.max_reservation_micro_usd)}. ` +
              'This reserves budget, it is not a final charge.',
            context: review.messages,
          } },
        ).closed);
        if (!confirmed) {
          this._statusMessage.set('Send cancelled. Your draft is preserved.');
          return false;
        }
        if (!unchanged()) {
          this._statusMessage.set('Request changed. Review and send again.');
          return false;
        }
        reviewedDigest = review.context_digest;
      }

      if (
        !this.pendingKey ||
        this.pendingKey.conversationId !== id ||
        this.pendingKey.text !== rawText ||
        this.pendingKey.mode !== mode ||
        this.pendingKey.profileKey !== profileKey ||
        this.pendingKey.includeHistory !== this._includeHistory()
      ) {
        this.pendingKey = {
          conversationId: id,
          text: rawText,
          mode,
          profileKey,
          includeHistory: this._includeHistory(),
          key: generateIdempotencyKey(),
        };
      }

      const idempotencyKey = this.pendingKey.key;
      let payload: MessageRequest = {
        text: rawText,
        expected_revision: active.revision,
        mode: chatHandoff ? 'conversation' : mode,
      };

      if (model && needCloudConsent) {
        const consent = await this.api.requestChatConsent(id, {
          profile_key: model.profile_key,
          text: rawText,
          expected_revision: active.revision,
          confirmed: true,
          include_history: includeHistory,
          review_digest: reviewedDigest,
        });
        payload = {
          ...payload,
          provider_profile: model.profile_key,
          consent_id: consent.consent_id,
          consent_digest: consent.context_digest,
          include_history: includeHistory,
        };
      } else if (model && !model.isCloud) {
        payload = {
          ...payload,
          provider_profile: model.profile_key,
        };
      }

      if (needCloudConsent && !unchanged()) {
        this._statusMessage.set('Request changed. Review and send again.');
        return false;
      }
      const turn = await this.api.sendMessage(id, payload, idempotencyKey, voiceLeaseId);
      if (voiceLeaseId) this.leaveVoice(false);
      this.pendingKey = null;

      if (this._activeId() !== id) return true;

      if (!isHealthCheck && this._draft() === rawText && !['FAILED', 'INTERRUPTED'].includes(turn.state)) {
        this._draft.set('');
        }
      if (turn.linked_task_id) {
        this._lastTaskId.set(turn.linked_task_id);
      }

      const attribution = model ? `${model.provider} · ${model.model}` : '';
      const saved = await this.refreshActive(id);
      await this.loadConversations();
      if (this._activeId() !== id) return true;
      // Only a saved reply ends the turn here. A turn that ended without one still reads its
      // event stream, which carries the exact failure status.
      const last = saved && saved.active_turn?.turn_id !== turn.turn_id ? saved.messages.at(-1) : undefined;
      const finished = last?.role === 'assistant';
      const interrupted = finished && last.disposition === 'interrupted';

      if (turn.state === 'FAILED') {
        this._statusMessage.set('Generation failed. Your draft is available.');
      } else if (turn.state === 'INTERRUPTED' || (interrupted && !turn.linked_task_id)) {
        this._statusMessage.set('Generation stopped.');
      } else if ((turn.state === 'COMPLETED' || finished) && !turn.linked_task_id) {
        // The reply is already saved. Replaying its stream would show it twice.
        this._statusMessage.set('Response complete.');
        void this.system.refreshStatus();
        if (this._voiceSpoken()) void this.playReply(id, turn.turn_id);
      } else {
        this.attachStream(id, turn.events_path, turn.turn_id, attribution);
      }
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 429) {
        this.pendingKey = null;
      }
      if (target && (await this.handleDeleted(err, target))) return false;
      if (err instanceof ApiError && err.code === 'STOP_ACTIVE') {
        this.toasts.push('Emergency Stop is active. Generation is disabled.', 'warning');
      } else {
        this.toasts.push(
          err instanceof ApiError ? err.message : 'Unable to send message.',
          'error',
        );
      }
      if (err instanceof ApiError && err.status === 409 && this._activeId()) {
        await this.refreshActive().catch(() => null);
      }
      this._statusMessage.set(err instanceof ApiError ? err.message : 'Unable to send message.');
      return false;
    } finally {
      this._posting.set(false);
    }
  }

  private attachStream(
    conversationId: string,
    eventsPath: string,
    turnId: string,
    attribution: string,
  ): void {
    this._streamingText.set('');
    this._streamingAttribution.set(attribution);
    this.streamingTurnId.set(turnId);

    this.stream.subscribe(eventsPath, {
      onConnected: () => {
        this.system.setConnection('connected');
      },
      onReconnecting: () => {
        this.system.setConnection('reconnecting');
        this._statusMessage.set('Reconnecting to saved conversation…');
      },
      onFrame: (frame) => {
        if (this._activeId() !== conversationId) return;
        if (frame.event === 'text_delta' && typeof frame.data.text === 'string') {
          this._streamingText.update((prev) => prev + frame.data.text);
        }
        if (frame.data.task_id) {
          this._lastTaskId.set(frame.data.task_id);
        }
        if (frame.data.status && EVENT_STATUS_TEXT[frame.data.status]) {
          this._statusMessage.set(EVENT_STATUS_TEXT[frame.data.status]);
        }
      },
      onResyncRequired: async () => {
        const refreshed = await this.refreshActive(conversationId).catch(() => null);
        this._streamingText.set('');
        return Boolean(refreshed?.active_turn);
      },
      onComplete: (terminal, doneCompleted) => {
        if (this._activeId() !== conversationId) return;
        void this.refreshActive(conversationId).catch(async (err) => {
          if (await this.handleDeleted(err, conversationId)) return;
          if (this._activeId() === conversationId) {
            this._statusMessage.set('The response ended, but the saved conversation did not load. Open it again.');
          }
        });
        if (terminal) {
          void this.system.refreshStatus();
          if (doneCompleted && this._voiceSpoken()) {
            void this.playReply(conversationId, turnId);
          }
        }
      },
      onError: (err) => {
        this._streamingText.set('');
        this._statusMessage.set('');
        if (err instanceof ApiError) {
          this.toasts.push(err.message, 'error');
        }
      },
    });
  }

  async stopActiveTurn(): Promise<void> {
    const id = this._activeId();
    const turn = this.activeTurn();
    if (!id || !turn || this._stopping()) return;

    this._stopping.set(true);
    this._statusMessage.set('Stopping generation…');
    try {
      await this.api.stopTurn(id, turn.turn_id);
      this.stream.disconnect();
      this._streamingText.set('');
      this.pendingKey = null;
      const refreshed = await this.refreshActive(id);
      if (this._activeId() !== id) return;
      if (refreshed?.active_turn) {
        const pending = refreshed.active_turn;
        this.attachStream(id, pending.events_path, pending.turn_id, '');
        this._statusMessage.set('Stopping generation…');
      } else {
        this._statusMessage.set('Generation stopped.');
      }
    } catch (err) {
      this.toasts.push(
        err instanceof ApiError ? err.message : 'Unable to stop generation.',
        'error',
      );
    } finally {
      this._stopping.set(false);
    }
  }

  // === Voice Lease Helpers ===
  async startVoice(): Promise<void> {
    const id = this._activeId();
    const avail = this.system.voice();
    if (!id || !avail?.input_enabled || this._voiceLease() || this.system.stopActive()) return;
    const ticket = ++this.voiceTicket;
    try {
      const state = await this.api.startVoiceCapture(id);
      if (ticket !== this.voiceTicket) return;
      this.updateVoiceLease(id, state);
    } catch {
      this._voiceStatus.set('Voice unavailable or expired.');
    }
  }

  async sendVoiceCommand(action: VoiceCommandAction): Promise<void> {
    const lease = this._voiceLease();
    const id = this._activeId();
    if (!lease || !id) return;
    const ticket = ++this.voiceTicket;
    this.clearVoicePoll();
    try {
      const next = await this.api.sendVoiceCommand(id, lease.lease_id, action);
      if (ticket === this.voiceTicket) this.updateVoiceLease(id, next);
    } catch {
      this.leaveVoice(false);
    }
  }

  private async playReply(conversationId: string, turnId: string): Promise<void> {
    if (!this.system.voice()?.playback_enabled || this._voiceLease()) return;
    const ticket = ++this.voiceTicket;
    try {
      const state = await this.api.speakTurn(conversationId, turnId);
      if (ticket === this.voiceTicket && this._activeId() === conversationId) {
        this.updateVoiceLease(conversationId, state);
      }
    } catch {
      // Non-fatal
    }
  }

  private updateVoiceLease(conversationId: string, state: VoiceView): void {
    this._voiceLease.set(state);
    this._voiceStatus.set(state.phase);
    if (
      ['completed', 'failed', 'submitted'].includes(state.phase) ||
      (state.phase === 'cancelled' && state.quiesced)
    ) {
      this.leaveVoice(false);
      return;
    }
    this.clearVoicePoll();
    const ticket = this.voiceTicket;
    this.voicePollTimer = setTimeout(async () => {
      try {
        const next = await this.api.getVoiceStatus(conversationId, state.lease_id);
        if (ticket === this.voiceTicket) this.updateVoiceLease(conversationId, next);
      } catch {
        if (ticket === this.voiceTicket) this.leaveVoice(false);
      }
    }, 250);
  }

  leaveVoice(sendCancel: boolean): void {
    const lease = this._voiceLease();
    const id = this._activeId();
    this.voiceTicket++;
    this.clearVoicePoll();
    this._voiceLease.set(null);
    this._voiceStatus.set('');
    if (sendCancel && lease && id) {
      const action: VoiceCommandAction =
        lease.phase === 'preview'
          ? 'discard'
          : lease.phase === 'speaking'
            ? 'stop_speaking'
            : lease.phase === 'transcribing'
              ? 'cancel_transcription'
              : 'cancel_capture';
      void this.api.sendVoiceCommand(id, lease.lease_id, action).catch(() => null);
    }
  }

  private clearVoicePoll(): void {
    if (this.voicePollTimer !== null) {
      clearTimeout(this.voicePollTimer);
      this.voicePollTimer = null;
    }
  }

  reset(): void {
    this.stream.disconnect();
    this.leaveVoice(false);
    this._conversations.set([]);
    this._total.set(0);
    this._searchQuery.set('');
    this._activeId.set(null);
    this._detail.set(null);
    this._draft.set('');
    this._selectedProfileKey.set('');
    this._streamingText.set('');
    this._streamingAttribution.set('');
    this._statusMessage.set('');
    this._lastTaskId.set(null);
    this._voiceSpoken.set(false);
    this.pendingKey = null;
  }
}
