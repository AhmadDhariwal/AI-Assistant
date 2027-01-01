import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  HostListener,
  OnDestroy,
  OnInit,
  ViewEncapsulation,
  computed,
  effect,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { DatePipe } from '@angular/common';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { filter, map } from 'rxjs';
import { ApiClientService } from '../../core/api/api-client.service';
import { AuthService } from '../../core/auth/auth.service';
import { ConversationStore } from '../../core/state/conversation.store';
import { PreferencesStore, RightPanelTab, ThemeMode } from '../../core/state/preferences.store';
import { ResearchStore } from '../../core/state/research.store';
import { SystemStore } from '../../core/state/system.store';
import { TasksStore } from '../../core/state/tasks.store';
import { ToastStore } from '../../core/state/toast.store';
import { lockBodyScroll, unlockBodyScroll } from '../../core/utils/body-scroll-lock';
import { formatMicroUsd, formatShortSha } from '../../core/utils/format.util';
import { isSafeHttpsUrl } from '../../core/utils/markdown.util';
import { NewConversationDialogComponent } from '../../shared/components/new-conversation-dialog/new-conversation-dialog.component';
import { ShortcutsDialogComponent } from '../../shared/components/shortcuts-dialog/shortcuts-dialog.component';
import { UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiBudgetMeterComponent } from '../../shared/components/ui-budget-meter/ui-budget-meter.component';
import { IconName, UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';
import { UiToastContainerComponent } from '../../shared/components/ui-toast-container/ui-toast-container.component';
import { UiDialogService } from '../../shared/services/ui-dialog.service';

interface NavEntry {
  label: string;
  route: string;
  icon: IconName;
  showApprovalCount?: boolean;
}

interface NavGroup {
  label: string;
  items: NavEntry[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    label: 'Assistant',
    items: [
      { label: 'Chat', route: '/chat', icon: 'chat' },
      { label: 'Research', route: '/research', icon: 'search' },
      { label: 'Workspace', route: '/workspace', icon: 'folder' },
    ],
  },
  {
    label: 'Operations',
    items: [
      { label: 'Tasks', route: '/tasks', icon: 'tasks' },
      { label: 'Approvals', route: '/approvals', icon: 'shield', showApprovalCount: true },
      { label: 'Coding', route: '/coding', icon: 'code' },
    ],
  },
  {
    label: 'System',
    items: [{ label: 'Settings', route: '/settings', icon: 'settings' }],
  },
];

@Component({
  selector: 'ai-app-shell',
  standalone: true,
  imports: [
    DatePipe,
    FormsModule,
    RouterLink,
    RouterLinkActive,
    RouterOutlet,
    UiIconComponent,
    UiBadgeComponent,
    UiBudgetMeterComponent,
    UiToastContainerComponent,
  ],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './app-shell.component.html',
})
export class AppShellComponent implements OnInit, OnDestroy {
  protected readonly prefs = inject(PreferencesStore);
  protected readonly system = inject(SystemStore);
  protected readonly conversations = inject(ConversationStore);
  protected readonly research = inject(ResearchStore);
  protected readonly tasks = inject(TasksStore);
  private readonly auth = inject(AuthService);
  private readonly api = inject(ApiClientService);
  private readonly router = inject(Router);
  private readonly dialog = inject(UiDialogService);
  private readonly toasts = inject(ToastStore);

  private readonly searchInput = viewChild<ElementRef<HTMLInputElement>>('searchInput');
  private readonly sidebarEl = viewChild<ElementRef<HTMLElement>>('sidebarEl');
  private readonly sidebarScroll = viewChild<ElementRef<HTMLElement>>('sidebarScroll');
  private readonly drawerCloseBtn = viewChild<ElementRef<HTMLButtonElement>>('drawerCloseBtn');
  private readonly mobileMenuBtn = viewChild<ElementRef<HTMLButtonElement>>('mobileMenuBtn');

  protected readonly navGroups = NAV_GROUPS;
  protected readonly themeModes: { id: ThemeMode; label: string }[] = [
    { id: 'light', label: 'Light' },
    { id: 'dark', label: 'Dark' },
    { id: 'system', label: 'System' },
  ];
  protected readonly rightTabs: { id: RightPanelTab; label: string }[] = [
    { id: 'sources', label: 'Sources' },
    { id: 'activity', label: 'Activity' },
    { id: 'system', label: 'System' },
  ];
  protected readonly mobileMenuOpen = signal(false);

  private readonly currentUrl = toSignal(
    this.router.events.pipe(
      filter((event): event is NavigationEnd => event instanceof NavigationEnd),
      map((event) => event.urlAfterRedirects),
    ),
    { initialValue: this.router.url },
  );

  protected readonly currentTitle = computed(() => {
    const url = this.currentUrl();
    if (url.startsWith('/research')) return 'Public Research & Synthesis';
    if (url.startsWith('/tasks')) return 'Task Orchestration';
    if (url.startsWith('/coding')) return 'Coding-Agent Workspace';
    if (url.startsWith('/approvals')) return 'Approvals Queue';
    if (url.startsWith('/workspace')) return 'Workspace Retrieval';
    if (url.startsWith('/settings')) return 'Settings & Diagnostics';
    return this.conversations.detail()?.title || 'AI Assistant';
  });

  protected readonly attributionBadgeVariant = computed(() => {
    const m = this.conversations.selectedModel();
    if (!m) return 'offline';
    return m.isCloud ? 'cloud' : 'local';
  });

  protected readonly connectionDotClass = computed(() => {
    const c = this.system.connection();
    if (c === 'connected') return 'ai-dot ai-dot--success';
    if (c === 'reconnecting' || c === 'connecting') return 'ai-dot ai-dot--warning ai-dot--pulse';
    return 'ai-dot ai-dot--danger';
  });

  protected readonly connectionLabel = computed(() => {
    const c = this.system.connection();
    return c.charAt(0).toUpperCase() + c.slice(1);
  });

  protected readonly budgetPillText = computed(
    () =>
      `${formatMicroUsd(this.system.availableMicroUsd(), 2)} · ${formatMicroUsd(this.system.reserveMicroUsd(), 0)} res`,
  );

  protected readonly isChatRoute = computed(() => {
    const url = this.currentUrl();
    return url === '/' || url.startsWith('/chat');
  });

  protected readonly emptyListText = computed(() => {
    if (!this.conversations.searchQuery().trim()) return 'No conversations yet.';
    return this.conversations.hasMore()
      ? 'No match in the loaded chats. Load more to search older ones.'
      : 'No matching conversations.';
  });

  private revealedId: string | null = null;
  private hadChat = false;

  constructor() {
    // Bring the open chat into view once per change, so a list refresh never moves the reader.
    effect(() => {
      const id = this.conversations.activeId();
      this.conversations.conversations();
      this.prefs.prefs();
      this.mobileMenuOpen();
      if (!id) {
        // Sources of a deleted chat must not stay in the inspector.
        if (this.hadChat) this.research.clearEvidence();
        this.hadChat = false;
        this.revealedId = null;
        return;
      }
      this.hadChat = true;
      if (id !== this.revealedId) {
        setTimeout(() => this.revealActiveChat(id));
      }
    });
  }

  private revealActiveChat(id: string): void {
    const area = this.sidebarScroll()?.nativeElement;
    const row = area?.querySelector<HTMLElement>('.ai-sidebar__chat.is-active');
    if (!area || !row?.offsetParent || this.conversations.activeId() !== id) return;
    // Measured by hand: scrollIntoView could also scroll the page behind the closed drawer.
    const [box, view] = [row.getBoundingClientRect(), area.getBoundingClientRect()];
    if (view.right <= 0 && !this.mobileMenuOpen()) return; // Closed drawer. Opening it runs this again.
    this.revealedId = id;
    if (box.top < view.top) area.scrollTop -= view.top - box.top;
    else if (box.bottom > view.bottom) area.scrollTop += box.bottom - view.bottom;
  }

  private lastActivity = Date.now();
  private sessionCheck?: number;
  private drawerLocked = false;

  ngOnInit(): void {
    if (!this.auth.csrf()) return;
    this.sessionCheck = window.setInterval(() => {
      // Passive checks never extend idle time.
      void this.api.request('/api/v1/account/devices').catch(() => undefined);
    }, 60000);
  }

  ngOnDestroy(): void {
    window.clearInterval(this.sessionCheck);
    if (this.drawerLocked) {
      this.drawerLocked = false;
      unlockBodyScroll();
    }
  }

  protected openMobileMenu(): void {
    if (this.mobileMenuOpen()) return;
    this.mobileMenuOpen.set(true);
    this.drawerLocked = true;
    lockBodyScroll();
    queueMicrotask(() => this.drawerCloseBtn()?.nativeElement?.focus());
  }

  protected closeMobileMenu(restoreFocus = false): void {
    if (!this.mobileMenuOpen()) return;
    this.mobileMenuOpen.set(false);
    if (this.drawerLocked) {
      this.drawerLocked = false;
      unlockBodyScroll();
    }
    if (restoreFocus) {
      queueMicrotask(() => this.mobileMenuBtn()?.nativeElement?.focus());
    }
  }

  protected isSafeUrl(url: string | null | undefined): boolean {
    return isSafeHttpsUrl(url);
  }

  protected shortSha(value: string | null | undefined, length = 12): string {
    return formatShortSha(value, length);
  }

  protected openNewConversation(): void {
    const ref = this.dialog.open<string>(NewConversationDialogComponent);
    ref.closed.subscribe((title) => {
      if (title === undefined) return;
      this.closeMobileMenu();
      void this.conversations.createConversation(title).then(() => {
        void this.router.navigateByUrl('/chat');
      });
    });
  }

  protected openRenameConversation(): void {
    const current = this.conversations.detail();
    if (!current) return;
    const ref = this.dialog.open<string>(NewConversationDialogComponent, {
      data: {
        heading: 'Rename Conversation',
        initialTitle: current.title,
        confirmLabel: 'Save',
        requireNonEmpty: true,
      },
    });
    ref.closed.subscribe((title) => {
      if (!title || title === current.title) return;
      void this.conversations.renameConversation(current.id, title);
    });
  }

  protected async deleteChat(id: string): Promise<void> {
    if (!(await this.conversations.deleteConversation(id))) return;
    // The button that had the focus is gone. Continue from the chat that is open now.
    setTimeout(() => {
      if (document.activeElement && document.activeElement !== document.body) return;
      const row = this.sidebarScroll()?.nativeElement.querySelector<HTMLElement>('.ai-sidebar__chat-item.is-active');
      (row?.offsetParent ? row : document.getElementById('ai-main-workspace'))?.focus({ preventScroll: true });
    });
  }

  protected selectChat(id: string): void {
    this.closeMobileMenu();
    this.research.clearEvidence();
    void this.conversations.selectConversation(id).then(() => {
      void this.router.navigateByUrl('/chat');
    });
  }

  protected activateStop(): void {
    this.research.abortActive();
    void this.system.activateEmergencyStop();
  }

  protected resetStop(): void {
    void this.system.resetEmergencyStop();
  }

  protected openShortcuts(): void {
    this.dialog.open(ShortcutsDialogComponent);
  }

  @HostListener('window:storage', ['$event'])
  protected onStorage(event: StorageEvent): void {
    if (event.key === 'studio.csrf' && this.auth.csrf() && event.newValue !== this.auth.csrf()) {
      this.auth.clearSession('Session changed in another tab.');
    }
  }

  @HostListener('window:pointerdown', ['$event'])
  @HostListener('window:keydown', ['$event'])
  protected recordActivity(event: Event): void {
    if (!event.isTrusted || !this.auth.csrf() || Date.now() - this.lastActivity < 60000) return;
    this.lastActivity = Date.now();
    void this.api.request('/api/v1/account/activity', { method: 'POST', body: {} }).catch(() => undefined);
  }

  protected async signOut(): Promise<void> {
    this.closeMobileMenu();
    try {
      await this.api.revokeSession();
    } catch {
      if (this.auth.isPaired()) {
        this.auth.clearSession('Disconnected locally. Server revocation failed. Revoke this device after signing in.');
      }
    } finally {
      this.conversations.reset();
      this.research.reset();
      this.tasks.reset();
      this.system.reset();
      this.toasts.clear();
      if (this.auth.isPaired()) this.auth.clearSession('Signed out.');
    }
  }

  @HostListener('window:keydown', ['$event'])
  protected handleShortcut(event: KeyboardEvent): void {
    const isMod = event.ctrlKey || event.metaKey;
    const tag = (event.target as HTMLElement | null)?.tagName?.toLowerCase();
    const inEditable = tag === 'input' || tag === 'textarea' || tag === 'select';

    if (event.key === 'Escape' && this.mobileMenuOpen()) {
      event.preventDefault();
      this.closeMobileMenu(true);
      return;
    }

    if (event.key === 'Tab' && this.mobileMenuOpen()) {
      const root = this.sidebarEl()?.nativeElement;
      if (root) {
        const focusables = Array.from(
          root.querySelectorAll<HTMLElement>(
            'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((el) => el.offsetParent !== null);
        if (focusables.length > 0) {
          const first = focusables[0];
          const last = focusables[focusables.length - 1];
          if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last.focus();
          } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first.focus();
          }
        }
      }
      return;
    }

    if (isMod && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      if (this.prefs.prefs().sidebarCollapsed) this.prefs.setSidebarCollapsed(false);
      setTimeout(() => this.searchInput()?.nativeElement?.focus(), 0);
      return;
    }

    if (isMod && event.key.toLowerCase() === 'b') {
      event.preventDefault();
      this.prefs.toggleSidebar();
      return;
    }

    if (isMod && event.key === '.') {
      event.preventDefault();
      this.prefs.toggleRightPanel();
      return;
    }

    if (isMod && event.shiftKey && event.key.toLowerCase() === 'n') {
      event.preventDefault();
      this.openNewConversation();
      return;
    }

    if (!inEditable && event.shiftKey && event.key === '?') {
      event.preventDefault();
      this.openShortcuts();
    }
  }
}
