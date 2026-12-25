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
import { UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';
import { UiMarkdownComponent } from '../../shared/components/ui-markdown/ui-markdown.component';
import { UiSkeletonComponent } from '../../shared/components/ui-skeleton/ui-skeleton.component';

import { WorkflowComponent } from '../../shared/components/workflow/workflow.component';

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
  templateUrl: './chat.component.html',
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
