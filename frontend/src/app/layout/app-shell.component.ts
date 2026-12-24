import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  HostListener,
  OnDestroy,
  OnInit,
  ViewEncapsulation,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { filter, map } from 'rxjs';
import { ApiClientService } from '../core/api/api-client.service';
import { AuthService } from '../core/auth/auth.service';
import { ConversationStore } from '../core/state/conversation.store';
import { PreferencesStore, RightPanelTab, ThemeMode } from '../core/state/preferences.store';
import { ResearchStore } from '../core/state/research.store';
import { SystemStore } from '../core/state/system.store';
import { TasksStore } from '../core/state/tasks.store';
import { ToastStore } from '../core/state/toast.store';
import { lockBodyScroll, unlockBodyScroll } from '../core/utils/body-scroll-lock';
import { formatMicroUsd, formatShortSha } from '../core/utils/format.util';
import { isSafeHttpsUrl } from '../core/utils/markdown.util';
import { NewConversationDialogComponent } from '../shared/components/new-conversation-dialog.component';
import { ShortcutsDialogComponent } from '../shared/components/shortcuts-dialog.component';
import { UiBadgeComponent } from '../shared/components/ui-badge.component';
import { UiBudgetMeterComponent } from '../shared/components/ui-budget-meter.component';
import { IconName, UiIconComponent } from '../shared/components/ui-icon.component';
import { UiToastContainerComponent } from '../shared/components/ui-toast-container.component';
import { UiDialogService } from '../shared/services/ui-dialog.service';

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
  template: `
    <a class="ai-skip-link" href="#ai-main-workspace">Skip to workspace</a>

    <div
      class="ai-shell"
      [class.is-sidebar-collapsed]="prefs.prefs().sidebarCollapsed"
    >
      <div
        class="ai-drawer-backdrop"
        [class.is-open]="mobileMenuOpen()"
        (click)="closeMobileMenu()"
        aria-hidden="true"
      ></div>

      <div
        class="ai-inspector-backdrop"
        [class.is-open]="prefs.prefs().rightPanelOpen"
        (click)="prefs.setRightPanelOpen(false)"
        aria-hidden="true"
      ></div>

      <!-- 3-Mode Deep Forest Pine Navigation Sidebar -->
      <aside
        #sidebarEl
        id="ai-primary-nav"
        class="ai-sidebar"
        [class.is-mobile-open]="mobileMenuOpen()"
        aria-label="Primary navigation and conversations"
      >
        <div class="ai-sidebar__brand">
          <div class="ai-sidebar__logo" aria-hidden="true">
            <ai-icon name="bot" />
          </div>
          <div class="ai-sidebar__brand-text">
            <span class="ai-sidebar__name">AI Assistant</span>
            <span class="ai-sidebar__tag">Precision Agent Workstation</span>
          </div>
          <button
            #drawerCloseBtn
            type="button"
            class="ai-sidebar__drawer-close"
            aria-label="Close navigation menu"
            (click)="closeMobileMenu()"
          >
            <ai-icon name="x" />
          </button>
        </div>

        <div class="ai-sidebar__cta">
          <button
            type="button"
            class="ai-btn ai-btn--primary ai-btn--full"
            [disabled]="conversations.creating() || system.stopActive()"
            (click)="openNewConversation()"
            aria-label="New conversation"
            title="New conversation (Ctrl+Shift+N)"
          >
            <ai-icon name="plus" />
            <span class="ai-sidebar__cta-label">New conversation</span>
          </button>
        </div>

        <nav class="ai-sidebar__nav" aria-label="Workspace routes">
          @for (group of navGroups; track group.label) {
            <span class="ai-sidebar__section-label">{{ group.label }}</span>
            @for (item of group.items; track item.route) {
              <a
                class="ai-sidebar__link"
                [routerLink]="item.route"
                routerLinkActive="is-active"
                (click)="closeMobileMenu()"
                [attr.aria-label]="item.label"
              >
                <ai-icon [name]="item.icon" />
                <span class="ai-sidebar__link-label">{{ item.label }}</span>
                @if (item.showApprovalCount && tasks.pendingApprovalCount() > 0) {
                  <ai-badge variant="warning">{{ tasks.pendingApprovalCount() }}</ai-badge>
                }
                <span class="ai-sidebar__rail-tooltip" role="tooltip">{{ item.label }}</span>
              </a>
            }
          }
        </nav>

        <section class="ai-sidebar__history" aria-label="Conversation history">
          <span class="ai-sidebar__history-title">Conversations</span>
          <div class="ai-search-wrap">
            <span class="ai-search-wrap__icon" aria-hidden="true">
              <ai-icon name="search" />
            </span>
            <input
              #searchInput
              type="search"
              class="ai-input"
              placeholder="Filter chats (Ctrl+K)…"
              aria-label="Filter conversations"
              [ngModel]="conversations.searchQuery()"
              (ngModelChange)="conversations.setSearchQuery($event)"
              (keydown.escape)="conversations.setSearchQuery('')"
            />
            @if (conversations.searchQuery()) {
              <button
                type="button"
                class="ai-search-wrap__clear"
                aria-label="Clear conversation filter"
                (click)="conversations.setSearchQuery('')"
              >
                <ai-icon name="x" />
              </button>
            }
          </div>
          <div class="ai-sidebar__history-list">
            @for (chat of conversations.filteredConversations(); track chat.id) {
              <button
                type="button"
                class="ai-sidebar__chat-item"
                [class.is-active]="chat.id === conversations.activeId()"
                [attr.aria-current]="chat.id === conversations.activeId() ? 'true' : null"
                (click)="selectChat(chat.id)"
              >
                {{ chat.title || 'Untitled conversation' }}
              </button>
            } @empty {
              <p class="ai-sidebar__empty">No matching conversations.</p>
            }
          </div>
        </section>

        <footer class="ai-sidebar__footer">
          <div class="ai-sidebar__footer-row">
            <div class="ai-theme-switch" role="group" aria-label="Theme">
              @for (mode of themeModes; track mode.id) {
                <button
                  type="button"
                  class="ai-theme-switch__btn"
                  [class.is-active]="prefs.prefs().theme === mode.id"
                  [attr.aria-pressed]="prefs.prefs().theme === mode.id"
                  (click)="prefs.setTheme(mode.id)"
                >
                  {{ mode.label }}
                </button>
              }
            </div>
            <button
              type="button"
              class="ai-btn ai-btn--ghost ai-btn--sm ai-btn--icon"
              aria-label="Keyboard shortcuts"
              title="Keyboard shortcuts (Shift+?)"
              (click)="openShortcuts()"
            >
              <ai-icon name="keyboard" />
            </button>
          </div>
          <button
            type="button"
            class="ai-sidebar__signout"
            (click)="signOut()"
          >
            <ai-icon name="logout" />
            <span>Sign out</span>
          </button>
        </footer>
      </aside>

      <!-- Main Column -->
      <div class="ai-main">
        <header class="ai-topbar">
          <div class="ai-topbar__left">
            <button
              #mobileMenuBtn
              type="button"
              class="ai-btn ai-btn--ghost ai-btn--icon ai-mobile-menu-btn"
              aria-label="Open navigation menu"
              aria-controls="ai-primary-nav"
              [attr.aria-expanded]="mobileMenuOpen()"
              (click)="openMobileMenu()"
            >
              <ai-icon name="menu" />
            </button>
            <button
              type="button"
              class="ai-btn ai-btn--ghost ai-btn--icon ai-desktop-collapse-btn"
              [attr.aria-label]="prefs.prefs().sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'"
              [attr.aria-expanded]="!prefs.prefs().sidebarCollapsed"
              title="Toggle sidebar (Ctrl+B)"
              (click)="prefs.toggleSidebar()"
            >
              <ai-icon name="sidebar" />
            </button>
            <div class="ai-topbar__heading">
              <span class="ai-topbar__eyebrow">Workstation</span>
              <h1 class="ai-topbar__title">{{ currentTitle() }}</h1>
            </div>
            @if (isChatRoute() && conversations.detail()) {
              <button
                id="ai-rename-chat-btn"
                type="button"
                class="ai-btn ai-btn--ghost ai-btn--sm ai-hide-sm"
                aria-label="Rename conversation"
                title="Rename conversation"
                (click)="openRenameConversation()"
              >
                Rename
              </button>
            }
            <ai-badge [variant]="attributionBadgeVariant()" class="ai-hide-sm">
              {{ conversations.headerAttribution() }}
            </ai-badge>
            <span class="ai-row ai-hide-sm ai-text-xs ai-text-secondary">
              <i [class]="connectionDotClass()"></i>
              {{ connectionLabel() }}
            </span>
          </div>

          <div class="ai-topbar__right">
            <span class="ai-topbar__budget-pill" title="Remaining operational ceiling and protected safety reserve">
              {{ budgetPillText() }}
            </span>

            @if (!system.stopActive()) {
              <button
                id="ai-emergency-stop"
                type="button"
                class="ai-btn ai-btn--stop-soft ai-btn--sm"
                [disabled]="system.stopBusy()"
                (click)="activateStop()"
                aria-label="Emergency Stop"
              >
                <ai-icon name="stop" />
                <span><span class="ai-hide-sm">Emergency </span>Stop</span>
              </button>
            } @else {
              <button
                id="ai-reset-stop"
                type="button"
                class="ai-btn ai-btn--sm"
                [disabled]="system.stopBusy()"
                (click)="resetStop()"
                aria-label="Reset Stop"
              >
                <ai-icon name="reset" />
                <span>Reset Stop</span>
              </button>
            }

            <button
              type="button"
              class="ai-btn ai-btn--ghost ai-btn--icon"
              [attr.aria-label]="prefs.prefs().rightPanelOpen ? 'Hide inspector panel' : 'Show inspector panel'"
              [attr.aria-expanded]="prefs.prefs().rightPanelOpen"
              title="Toggle inspector (Ctrl+.)"
              (click)="prefs.toggleRightPanel()"
            >
              <ai-icon name="panel-right" />
            </button>

            <button
              type="button"
              class="ai-btn ai-btn--ghost ai-btn--sm ai-hide-sm"
              (click)="signOut()"
              aria-label="Sign out"
            >
              <ai-icon name="logout" />
              <span>Sign out</span>
            </button>
          </div>
        </header>

        @if (system.stopActive()) {
          <div id="ai-stop-banner" class="ai-stop-strip" role="alert">
            <span class="ai-row">
              <ai-icon name="alert" />
              Emergency Stop is active (gen {{ system.stopGeneration() }}). Generation, retrieval, research, and task dispatch are latched off until explicitly reset.
            </span>
            <button
              type="button"
              class="ai-btn ai-btn--sm"
              [disabled]="system.stopBusy()"
              (click)="resetStop()"
            >
              Reset Stop
            </button>
          </div>
        }

        <ai-toast-container />

        <main id="ai-main-workspace" class="ai-content" tabindex="-1">
          <router-outlet />
        </main>
      </div>

      <!-- Optional Slide-Over Contextual Right Inspector -->
      @if (prefs.prefs().rightPanelOpen) {
        <aside class="ai-right-panel" aria-label="Contextual inspector">
          <div class="ai-right-panel__tabs" role="tablist">
            @for (tab of rightTabs; track tab.id) {
              <button
                type="button"
                role="tab"
                class="ai-right-panel__tab"
                [class.is-active]="prefs.prefs().rightPanelTab === tab.id"
                [attr.aria-selected]="prefs.prefs().rightPanelTab === tab.id"
                (click)="prefs.setRightPanelTab(tab.id)"
              >
                {{ tab.label }}
              </button>
            }
            <button
              type="button"
              class="ai-btn ai-btn--ghost ai-btn--icon"
              aria-label="Close inspector panel"
              (click)="prefs.setRightPanelOpen(false)"
            >
              <ai-icon name="x" />
            </button>
          </div>

          <div class="ai-right-panel__body">
            @switch (prefs.prefs().rightPanelTab) {
              @case ('sources') {
                @if (research.evidence(); as ev) {
                  <div class="ai-between">
                    <span class="ai-label">{{ ev.sourceKind === 'research' ? 'Research Sources' : 'Workspace Sources' }}</span>
                    <ai-badge variant="local">{{ ev.citations.length }}</ai-badge>
                  </div>
                  @for (cite of ev.citations; track cite.citation_id) {
                    <article class="ai-source-card">
                      <div class="ai-source-card__head">
                        <strong class="ai-mono">[{{ cite.citation_id }}]</strong>
                        <ai-badge variant="local">{{ cite.trust }}</ai-badge>
                      </div>
                      @if (isSafeUrl(cite.source_url || cite.origin)) {
                        <a
                          [href]="cite.source_url || cite.origin"
                          target="_blank"
                          rel="noopener noreferrer"
                          class="ai-hint"
                        >{{ cite.source_url || cite.origin }}</a>
                      } @else {
                        <span class="ai-hint ai-mono">{{ cite.origin }}</span>
                      }
                      <p class="ai-source-card__excerpt">{{ cite.preview || cite.excerpt }}</p>
                      <div class="ai-spec-grid">
                        <div class="ai-spec-grid__row">
                          <span class="ai-spec-grid__k">SHA-256</span>
                          <span class="ai-spec-grid__v ai-mono">{{ shortSha(cite.content_sha256) }}</span>
                        </div>
                        @if (cite.line_start) {
                          <div class="ai-spec-grid__row">
                            <span class="ai-spec-grid__k">Lines</span>
                            <span class="ai-spec-grid__v ai-mono">{{ cite.line_start }}–{{ cite.line_end || cite.line_start }}</span>
                          </div>
                        }
                      </div>
                    </article>
                  } @empty {
                    <p class="ai-hint">No verified citations in the current turn.</p>
                  }
                } @else {
                  <p class="ai-hint">Run Workspace Retrieval or Public Research to inspect verified citations and SHA-256 digests here.</p>
                }
              }

              @case ('activity') {
                <span class="ai-label">Pending Approvals</span>
                @for (app of tasks.approvals(); track app.approval_id) {
                  @if (app.status === 'PENDING') {
                    <div class="ai-source-card">
                      <div class="ai-between">
                        <strong class="ai-mono">{{ app.tool_id }}</strong>
                        <ai-badge variant="warning">{{ app.risk }}</ai-badge>
                      </div>
                      <span class="ai-hint ai-mono">{{ shortSha(app.fingerprint) }}</span>
                      <a routerLink="/approvals" class="ai-btn ai-btn--sm">Review</a>
                    </div>
                  }
                }
                <span class="ai-label ai-mt-2">Recent Tasks</span>
                @for (task of tasks.tasks().slice(0, 5); track task.task_id) {
                  <a routerLink="/tasks" class="ai-source-card ai-no-underline">
                    <div class="ai-between">
                      <span class="ai-mono ai-hint">{{ shortSha(task.task_id, 8) }}</span>
                      <ai-badge [variant]="task.status === 'SUCCEEDED' ? 'success' : task.status === 'FAILED' ? 'danger' : 'neutral'">
                        {{ task.status }}
                      </ai-badge>
                    </div>
                  </a>
                } @empty {
                  <p class="ai-hint">No tasks submitted yet.</p>
                }
              }

              @case ('system') {
                <span class="ai-label">Runtime Diagnostics</span>
                @if (system.status(); as s) {
                  <div class="ai-spec-grid">
                    <div class="ai-spec-grid__row">
                      <span class="ai-spec-grid__k">Month (UTC)</span>
                      <span class="ai-spec-grid__v ai-mono">{{ s.month_utc }}</span>
                    </div>
                    <div class="ai-spec-grid__row">
                      <span class="ai-spec-grid__k">Queued Tasks</span>
                      <span class="ai-spec-grid__v ai-mono">{{ s.queued_tasks }}</span>
                    </div>
                    <div class="ai-spec-grid__row">
                      <span class="ai-spec-grid__k">Active Local</span>
                      <span class="ai-spec-grid__v ai-mono">{{ s.active_local_executions }}</span>
                    </div>
                    <div class="ai-spec-grid__row">
                      <span class="ai-spec-grid__k">Stop Gen</span>
                      <span class="ai-spec-grid__v ai-mono">{{ s.stop_generation }}</span>
                    </div>
                  </div>
                }
                <span class="ai-label ai-mt-2">Tavily Free Tier</span>
                @if (system.tavilyAccount(); as tav) {
                  <div class="ai-source-card">
                    <div class="ai-between">
                      <strong>{{ tav.plan }}</strong>
                      <ai-badge [variant]="tav.free_tier_eligible ? 'success' : 'danger'">
                        {{ tav.free_tier_eligible ? 'Eligible' : 'Blocked' }}
                      </ai-badge>
                    </div>
                    <span class="ai-hint ai-mono">
                      {{ tav.plan_usage }} / {{ tav.plan_limit }} used · {{ tav.remaining_credits }} remaining
                    </span>
                    <span class="ai-hint">
                      PAYG: {{ tav.paygo_limit === 0 && tav.paygo_usage === 0 ? 'Off ($0.00)' : 'Enabled (BLOCKED)' }}
                    </span>
                  </div>
                } @else {
                  <p class="ai-hint">
                    {{ system.publicResearchConfigured() ? 'Not verified yet. Open Research to verify free tier.' : 'Tavily API key not configured.' }}
                  </p>
                }
              }
            }
          </div>

          <footer class="ai-right-panel__footer">
            <ai-budget-meter
              label="Operational Budget"
              [settledMicroUsd]="system.settledMicroUsd()"
              [heldMicroUsd]="system.heldMicroUsd()"
              [availableMicroUsd]="system.availableMicroUsd()"
              [ceilingMicroUsd]="system.ceilingMicroUsd()"
              [reserveMicroUsd]="system.reserveMicroUsd()"
            />
          </footer>
        </aside>
      }
    </div>
  `,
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
