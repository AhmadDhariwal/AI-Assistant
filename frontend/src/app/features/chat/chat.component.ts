import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  ViewEncapsulation,
  computed,
  effect,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { TurnMode } from '../../core/api/api.models';
import { PLANNING_MARKER } from '../../core/api/workflows';
import { ConversationStore } from '../../core/state/conversation.store';
import { PreferencesStore } from '../../core/state/preferences.store';
import { ResearchStore } from '../../core/state/research.store';
import { SystemStore } from '../../core/state/system.store';
import { ToastStore } from '../../core/state/toast.store';
import { UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiIconComponent } from '../../shared/components/ui-icon.component';
import { UiMarkdownComponent } from '../../shared/components/ui-markdown.component';
import { UiSkeletonComponent } from '../../shared/components/ui-skeleton.component';

import { WorkflowComponent } from '../../shared/components/workflow.component';

const STARTERS = [
  {
    title: 'Check system health',
    desc: 'Run the offline policy-checked system health task ($0.00).',
    icon: 'shield' as const,
    action: 'health' as const,
  },
  {
    title: 'Explore approved workspace',
    desc: 'Retrieve verified UTF-8 excerpts with SHA-256 digests.',
    icon: 'folder' as const,
    route: '/workspace',
  },
  {
    title: 'Public web research',
    desc: 'Verify Tavily free tier and run scoped HTTPS research.',
    icon: 'search' as const,
    route: '/research',
  },
];

@Component({
  selector: 'ai-chat',
  standalone: true,
  imports: [
    WorkflowComponent,
    FormsModule,
    RouterLink,
    UiBadgeComponent,
    UiIconComponent,
    UiMarkdownComponent,
    UiSkeletonComponent,
  ],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-chat">
      <div
        #transcriptEl
        class="ai-chat__transcript"
        role="log"
        aria-live="polite"
        aria-label="Conversation messages"
        (scroll)="onScroll()"
      >
        <div class="ai-chat__inner">
          @if (conversations.switching()) {
            <ai-skeleton variant="card" [rows]="2" />
          } @else if (conversations.detail(); as detail) {
            @for (msg of detail.messages; track msg.id) {
              @if (planningIds().has(msg.id)) {
                <details class="ai-chat__planning">
                  <summary>{{ msg.role === 'user' ? 'Plan request sent to the selected model' : 'Raw plan proposal' }}</summary>
                  <pre class="ai-plan-text ai-mono ai-text-xs">{{ msg.content }}</pre>
                </details>
              } @else if (msg.role === 'assistant') {
                <article class="ai-chat__msg ai-chat__msg--assistant">
                  <div class="ai-chat__assistant-row">
                    <div class="ai-chat__avatar" aria-hidden="true">
                      <ai-icon name="bot" />
                    </div>
                    <div class="ai-chat__assistant-content">
                      <header class="ai-chat__msg-meta">
                        <span class="ai-row">
                          <strong>AI Assistant</strong>
                          @if (msg.provider) {
                            <ai-badge [variant]="isCloudProvider(msg.provider) ? 'cloud' : 'local'">
                              {{ msg.provider }}{{ msg.model ? ' · ' + msg.model : '' }}
                            </ai-badge>
                          }
                          @if (msg.disposition === 'interrupted') {
                            <ai-badge variant="warning">interrupted</ai-badge>
                          }
                        </span>
                        @if (msg.content && msg.disposition === 'complete') {
                          <button
                            type="button"
                            class="ai-btn ai-btn--ghost ai-btn--sm"
                            (click)="copyText(msg.content)"
                          >
                            <ai-icon name="copy" /> Copy
                          </button>
                        }
                      </header>
                      @if (msg.disposition === 'complete') {
                        <ai-markdown
                          [content]="msg.content"
                          (citationClick)="openSourcesPanel()"
                        />
                      } @else {
                        <p class="ai-chat__msg-body">{{ msg.content }}</p>
                      }
                      @if (msg.linked_task_id) {
                        <div class="ai-row">
                          <a routerLink="/tasks" class="ai-btn ai-btn--sm">
                            <ai-icon name="tasks" /> View task activity
                          </a>
                        </div>
                      }
                    </div>
                  </div>
                </article>
              } @else {
                <article
                  class="ai-chat__msg"
                  [class.ai-chat__msg--user]="msg.role === 'user'"
                  [class.ai-chat__msg--status]="msg.role === 'status'"
                >
                  @if (msg.role === 'status') {
                    <header class="ai-chat__msg-meta">
                      <strong>Status</strong>
                    </header>
                  }
                  <p class="ai-chat__msg-body">{{ msg.content }}</p>
                  @if (msg.linked_task_id) {
                    <div class="ai-row">
                      <a routerLink="/tasks" class="ai-btn ai-btn--sm">
                        <ai-icon name="tasks" /> View task activity
                      </a>
                    </div>
                  }
                </article>
              }
            } @empty {
              <div class="ai-chat__welcome">
                <div class="ai-icon-well ai-icon-well--lg" aria-hidden="true"><ai-icon name="sparkles" /></div>
                <h2 class="ai-chat__welcome-title">How can I help today?</h2>
                <p class="ai-chat__welcome-sub">
                  Chat with explicit local or cloud models, search verified public sources, or review policy-checked tasks.
                </p>
                <div class="ai-chat__starters">
                  @for (s of starters; track s.title) {
                    @if (s.action === 'health') {
                      <button
                        type="button"
                        class="ai-chat__starter"
                        [disabled]="system.stopActive() || conversations.busy()"
                        (click)="runHealthCheck()"
                      >
                        <span class="ai-icon-well" aria-hidden="true"><ai-icon [name]="s.icon" /></span>
                        <strong>{{ s.title }}</strong>
                        <span>{{ s.desc }}</span>
                      </button>
                    } @else {
                      <a [routerLink]="s.route" class="ai-chat__starter ai-no-underline">
                        <span class="ai-icon-well" aria-hidden="true"><ai-icon [name]="s.icon" /></span>
                        <strong>{{ s.title }}</strong>
                        <span>{{ s.desc }}</span>
                      </a>
                    }
                  }
                </div>
              </div>
            }

            @if (conversations.streamingText()) {
              <article class="ai-chat__msg ai-chat__msg--assistant">
                <div class="ai-chat__assistant-row">
                  <div class="ai-chat__avatar" aria-hidden="true">
                    <ai-icon name="bot" />
                  </div>
                  <div class="ai-chat__assistant-content">
                    <header class="ai-chat__msg-meta">
                      <span class="ai-row">
                        <strong>AI Assistant</strong>
                        @if (conversations.streamingAttribution()) {
                          <ai-badge variant="info">{{ conversations.streamingAttribution() }}</ai-badge>
                        }
                        <ai-badge variant="neutral">Streaming…</ai-badge>
                      </span>
                    </header>
                    <p class="ai-chat__msg-body">{{ conversations.streamingText() }}</p>
                  </div>
                </div>
              </article>
            }
          } @else {
            <div class="ai-empty">
              <div class="ai-empty__icon"><ai-icon name="chat" /></div>
              <h2 class="ai-empty__title">Ready to assist</h2>
              <p class="ai-empty__desc">Create a conversation or type a message below to begin.</p>
            </div>
          }
          <ai-workflow scope="chat" />
        </div>
      </div>

      @if (showJumpToLatest()) {
        <button
          type="button"
          class="ai-btn ai-btn--primary ai-btn--sm ai-chat__jump-btn"
          (click)="scrollToBottom(true)"
        >
          <ai-icon name="chevron-down" /> Jump to latest
        </button>
      }

      <div class="ai-chat__composer-wrap">
        <form class="ai-chat__composer" (ngSubmit)="submit()">
          @if (system.voice(); as voice) {
            @if (voice.input_enabled || conversations.voiceLease()) {
              <div class="ai-voice-bar" aria-label="Voice controls">
                <div class="ai-between">
                  <span class="ai-row">
                    <ai-icon name="mic" />
                    <strong>Voice</strong>
                    <ai-badge [variant]="voice.input_enabled ? 'local' : 'blocked'">
                      {{ voice.state }}
                    </ai-badge>
                    <span class="ai-hint">{{ conversations.voiceStatus() || voice.reason }}</span>
                  </span>
                  <div class="ai-row">
                    @if (conversations.voiceLease()?.phase === 'recording') {
                      <button
                        type="button"
                        class="ai-btn ai-btn--sm ai-btn--primary"
                        (click)="conversations.sendVoiceCommand('finish')"
                      >
                        Finish
                      </button>
                    }
                    @if (conversations.voiceLease()) {
                      <button
                        type="button"
                        class="ai-btn ai-btn--sm"
                        (click)="conversations.leaveVoice(true)"
                      >
                        Cancel
                      </button>
                    }
                  </div>
                </div>
                @if (voice.playback_enabled) {
                  <label class="ai-checkbox-row ai-text-xs">
                    <input
                      type="checkbox"
                      [ngModel]="conversations.voiceSpoken()"
                      (ngModelChange)="conversations.setVoiceSpoken($event)"
                      name="voiceSpoken"
                    />
                    <span>Spoken replies</span>
                  </label>
                }
              </div>
            }
          }

          @if (conversations.requiresCloudConsent() && conversations.selectedModel(); as cloudModel) {
            <div class="ai-alert ai-alert--warning">
              <div class="ai-field ai-flex-1">
                <label class="ai-checkbox-row">
                  <input
                    id="ai-include-history"
                    type="checkbox"
                    name="includeHistory"
                    [disabled]="system.stopActive() || conversations.busy()"
                    [ngModel]="conversations.includeHistory()"
                    (ngModelChange)="conversations.setIncludeHistory($event)"
                  />
                  <span>Include all completed messages in this conversation. Uncheck to send only this message.</span>
                </label>
                <span class="ai-hint">
                  Review &amp; Send opens the exact request for {{ cloudModel.provider }} ({{ cloudModel.model }}).
                  No request is sent until you confirm.
                </span>
                <span class="ai-hint">Review context for sensitive data. Automatic checks cannot detect every secret.</span>
              </div>
            </div>
          }

          <div class="ai-composer-card">
            <label class="ai-sr-only" for="ai-composer-input">Message</label>
            <textarea
              #composerInput
              id="ai-composer-input"
              name="draft"
              class="ai-composer-input"
              rows="2"
              maxlength="4000"
              placeholder="Ask anything or issue a workspace command…"
              [disabled]="system.stopActive() || conversations.posting()"
              [ngModel]="conversations.draft()"
              (ngModelChange)="conversations.setDraft($event)"
              (compositionstart)="composing.set(true)"
              (compositionend)="composing.set(false)"
              (keydown)="onKeydown($event)"
            ></textarea>

            <div class="ai-composer-bar">
              <div class="ai-row">
                @if (system.availableModels().length > 0) {
                  <label class="ai-sr-only" for="ai-model-select">Model</label>
                  <select
                    id="ai-model-select"
                    class="ai-select ai-composer-pill"
                    name="model"
                    [disabled]="system.stopActive() || conversations.busy()"
                    [ngModel]="conversations.selectedProfileKey()"
                    (ngModelChange)="conversations.setSelectedProfileKey($event)"
                  >
                    @if (system.explicitModelSelection()) {
                      <option value="">Choose a model…</option>
                    }
                    @for (m of system.availableModels(); track m.profile_key) {
                      <option [value]="m.profile_key">
                        {{ m.label }} ({{ m.isCloud ? 'Cloud' : 'Local' }})
                      </option>
                    }
                  </select>
                } @else {
                  <ai-badge variant="offline">
                    {{ system.mockMode() ? 'Offline Mock · $0.00' : 'No active model' }}
                  </ai-badge>
                }

                <label class="ai-sr-only" for="ai-mode-select">Mode</label>
                <select
                  id="ai-mode-select"
                  class="ai-select ai-composer-pill"
                  name="mode"
                  [disabled]="system.stopActive() || conversations.busy()"
                  [ngModel]="conversations.mode()"
                  (ngModelChange)="setMode($event)"
                >
                  <option value="auto">Auto</option>
                  <option value="conversation">Conversation</option>
                  <option value="action">Action</option>
                </select>

                <button
                  id="ai-system-health-btn"
                  type="button"
                  class="ai-btn ai-btn--ghost ai-btn--sm ai-hide-sm"
                  [disabled]="system.stopActive() || conversations.busy()"
                  (click)="runHealthCheck()"
                  title="Run policy-checked offline system health task"
                >
                  <ai-icon name="shield" /> Health
                </button>
              </div>

              <div class="ai-row">
                <span class="ai-hint ai-mono ai-hide-sm">{{ conversations.draft().length }} / 4000</span>

                @if (system.voice(); as voice) {
                  <button
                    type="button"
                    class="ai-btn ai-btn--ghost ai-btn--icon"
                    aria-label="Push to talk"
                    [title]="voice.input_enabled ? 'Start local voice capture' : ('Voice unavailable: ' + voice.reason)"
                    [disabled]="!voice.input_enabled || system.stopActive() || conversations.busy() || Boolean(conversations.voiceLease())"
                    (click)="conversations.startVoice()"
                  >
                    <ai-icon name="mic" />
                  </button>
                }

                @if (conversations.activeTurn()) {
                  <button
                    id="ai-stop-generation"
                    type="button"
                    class="ai-btn ai-btn--danger-outline ai-composer-send"
                    aria-label="Stop generation"
                    title="Stop generation"
                    [disabled]="conversations.stopping()"
                    (click)="conversations.stopActiveTurn()"
                  >
                    <ai-icon name="stop" />
                  </button>
                } @else {
                  <button
                    id="ai-send-btn"
                    type="submit"
                    class="ai-btn ai-btn--primary ai-composer-send"
                    [class.ai-composer-send--labeled]="conversations.requiresCloudConsent()"
                    [attr.aria-label]="conversations.requiresCloudConsent() ? 'Review & Send' : 'Send message'"
                    [title]="conversations.requiresCloudConsent() ? 'Review & Send' : 'Send message (Enter)'"
                    [disabled]="!ready()"
                  >
                    <ai-icon name="send" />
                    @if (conversations.requiresCloudConsent()) { <span>Review &amp; Send</span> }
                  </button>
                }
              </div>
            </div>
          </div>

          <div class="ai-between ai-hint" role="status" aria-live="polite">
            <span>{{ conversations.statusMessage() || helperText() }}</span>
          </div>
        </form>
      </div>
    </div>
  `,
})
export class ChatComponent {
  protected readonly conversations = inject(ConversationStore);
  protected readonly system = inject(SystemStore);
  protected readonly research = inject(ResearchStore);
  private readonly prefs = inject(PreferencesStore);
  private readonly toasts = inject(ToastStore);

  private readonly transcriptEl = viewChild<ElementRef<HTMLDivElement>>('transcriptEl');

  protected readonly starters = STARTERS;
  protected readonly composing = signal(false);
  protected readonly showJumpToLatest = signal(false);
  protected readonly Boolean = Boolean;

  private readonly workflow = viewChild(WorkflowComponent);
  private readonly coordinate = computed(() => this.conversations.mode() !== 'conversation' &&
    !this.conversations.draft().trim().startsWith('/task ') && !this.conversations.voiceLease());
  protected readonly ready = computed(() => !this.workflow()?.busy() &&
    (this.coordinate() ? this.conversations.draft().trim().length <= 2000 && !!this.conversations.draft().trim() && !!this.conversations.activeId() &&
      !this.system.stopActive() && !this.conversations.busy() : this.conversations.canSend()));

  /** Planning requests and their raw replies. The checked plan is shown in the workflow panel. */
  protected readonly planningIds = computed(() => {
    const ids = new Set<string>();
    let open = false;
    for (const message of this.conversations.detail()?.messages ?? []) {
      if (message.role === 'user') open = message.content.startsWith(PLANNING_MARKER);
      if (open && message.role !== 'status') ids.add(message.id);
    }
    return ids;
  });

  private nearBottom = true;

  protected readonly helperText = computed(() => {
    if (this.system.stopActive()) return 'Emergency Stop is active. Reset Stop explicitly to resume.';
    if (this.coordinate() && this.conversations.draft().trim().length > 2000) {
      return 'Workflow requests support 2,000 characters. Shorten your draft or choose Conversation for longer messages.';
    }
    if (this.conversations.admissionReason() && this.conversations.draft().trim()) return this.conversations.admissionReason();
    if (this.coordinate()) return 'Ordinary messages open chat review. Action requests show a plan before execution.';
    if (this.conversations.requiresCloudConsent()) {
      return 'Review & Send lets you inspect the exact context and reservation before confirming.';
    }
    if (this.system.mockMode() && this.system.availableModels().length === 0) {
      return 'Synthetic offline mode · Responses use a local fixture ($0.00).';
    }
    return 'Enter sends · Shift+Enter adds a newline · Explicit consent required for cloud providers.';
  });

  constructor() {
    effect(() => {
      // Track message list length & streaming text to auto-scroll when near bottom
      const _msgCount = this.conversations.detail()?.messages.length ?? 0;
      const _stream = this.conversations.streamingText();
      if ((_msgCount > 0 || _stream.length > 0) && this.nearBottom) {
        queueMicrotask(() => this.scrollToBottom(false));
      }
    });
  }

  protected isCloudProvider(provider: string | null): boolean {
    return provider === 'openai' || provider === 'gemini' || provider === 'deepseek';
  }

  protected setMode(mode: TurnMode): void {
    this.conversations.setMode(mode);
  }

  protected onScroll(): void {
    const el = this.transcriptEl()?.nativeElement;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    this.nearBottom = distance < 96;
    this.showJumpToLatest.set(!this.nearBottom && el.scrollHeight > el.clientHeight + 120);
  }

  protected scrollToBottom(smooth: boolean): void {
    const el = this.transcriptEl()?.nativeElement;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
    this.nearBottom = true;
    this.showJumpToLatest.set(false);
  }

  protected onKeydown(event: KeyboardEvent): void {
    if (
      event.key === 'Enter' &&
      !event.shiftKey &&
      !event.isComposing &&
      !this.composing() &&
      !event.repeat &&
      !event.ctrlKey &&
      !event.altKey &&
      !event.metaKey
    ) {
      event.preventDefault();
      if (this.ready()) {
        void this.submit();
      }
    }
  }

  protected async submit(): Promise<void> {
    if (!this.ready()) return;
    if (this.coordinate()) {
      await this.workflow()?.preview();
      this.scrollToBottom(false);
      return;
    }
    await this.conversations.sendMessage();
  }

  protected async runHealthCheck(): Promise<void> {
    await this.conversations.sendMessage(undefined, true);
  }

  protected openSourcesPanel(): void {
    this.prefs.setRightPanelTab('sources');
  }

  protected async copyText(text: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      this.toasts.push('Response copied.', 'success', 2000);
    } catch {
      this.toasts.push('Clipboard unavailable. Select text manually to copy.', 'warning');
    }
  }
}
