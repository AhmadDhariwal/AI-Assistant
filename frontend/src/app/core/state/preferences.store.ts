import { Injectable, effect, signal } from '@angular/core';

export type ThemeMode = 'light' | 'dark' | 'system';
export type TextSizeMode = 'regular' | 'large';
export type RightPanelTab = 'sources' | 'activity' | 'system';

export interface UiPreferences {
  theme: ThemeMode;
  textSize: TextSizeMode;
  sidebarCollapsed: boolean;
  rightPanelOpen: boolean;
  rightPanelTab: RightPanelTab;
  reducedMotion: boolean;
}

const STORAGE_KEY = 'ai_assistant_ui_prefs_v1';

const DEFAULT_PREFS: UiPreferences = {
  theme: 'light',
  textSize: 'regular',
  sidebarCollapsed: false,
  rightPanelOpen: false,
  rightPanelTab: 'sources',
  reducedMotion: false,
};

function defaultRightPanelOpen(): boolean {
  return false;
}

function defaultSidebarCollapsed(): boolean {
  if (typeof window === 'undefined') return false;
  return window.innerWidth >= 768 && window.innerWidth <= 991;
}

function loadPrefs(): UiPreferences {
  const initialRightPanel = defaultRightPanelOpen();
  const initialCollapsed = defaultSidebarCollapsed();
  if (typeof localStorage === 'undefined') {
    return { ...DEFAULT_PREFS, sidebarCollapsed: initialCollapsed, rightPanelOpen: initialRightPanel };
  }
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) {
      return { ...DEFAULT_PREFS, sidebarCollapsed: initialCollapsed, rightPanelOpen: initialRightPanel };
    }
    const parsed = JSON.parse(raw) as Partial<UiPreferences>;
    return {
      theme:
        parsed.theme === 'light' || parsed.theme === 'dark' || parsed.theme === 'system'
          ? parsed.theme
          : DEFAULT_PREFS.theme,
      textSize:
        parsed.textSize === 'regular' || parsed.textSize === 'large'
          ? parsed.textSize
          : DEFAULT_PREFS.textSize,
      sidebarCollapsed:
        typeof parsed.sidebarCollapsed === 'boolean' ? parsed.sidebarCollapsed : initialCollapsed,
      rightPanelOpen:
        typeof parsed.rightPanelOpen === 'boolean' ? parsed.rightPanelOpen : initialRightPanel,
      rightPanelTab:
        parsed.rightPanelTab === 'sources' ||
        parsed.rightPanelTab === 'activity' ||
        parsed.rightPanelTab === 'system'
          ? parsed.rightPanelTab
          : DEFAULT_PREFS.rightPanelTab,
      reducedMotion: Boolean(parsed.reducedMotion),
    };
  } catch {
    return { ...DEFAULT_PREFS, rightPanelOpen: initialRightPanel };
  }
}

/**
 * Persists strictly non-sensitive interface preferences only.
 * NEVER stores auth tokens, pairing codes, provider keys, or conversation content.
 */
@Injectable({ providedIn: 'root' })
export class PreferencesStore {
  private readonly _prefs = signal<UiPreferences>(loadPrefs());

  readonly prefs = this._prefs.asReadonly();

  constructor() {
    effect(() => {
      const current = this._prefs();
      if (typeof document !== 'undefined') {
        const root = document.documentElement;
        root.setAttribute('data-theme', current.theme);
        root.setAttribute('data-text-size', current.textSize);
        root.setAttribute('data-reduced-motion', String(current.reducedMotion));
      }
      if (typeof localStorage !== 'undefined') {
        try {
          localStorage.setItem(STORAGE_KEY, JSON.stringify(current));
        } catch {
          // Ignore storage quota / privacy mode errors
        }
      }
    });
  }

  setTheme(theme: ThemeMode): void {
    this._prefs.update((p) => ({ ...p, theme }));
  }

  setTextSize(textSize: TextSizeMode): void {
    this._prefs.update((p) => ({ ...p, textSize }));
  }

  toggleSidebar(): void {
    this._prefs.update((p) => ({ ...p, sidebarCollapsed: !p.sidebarCollapsed }));
  }

  setSidebarCollapsed(collapsed: boolean): void {
    this._prefs.update((p) => ({ ...p, sidebarCollapsed: collapsed }));
  }

  toggleRightPanel(): void {
    this._prefs.update((p) => ({ ...p, rightPanelOpen: !p.rightPanelOpen }));
  }

  setRightPanelOpen(open: boolean): void {
    this._prefs.update((p) => ({ ...p, rightPanelOpen: open }));
  }

  setRightPanelTab(tab: RightPanelTab): void {
    this._prefs.update((p) => ({ ...p, rightPanelTab: tab, rightPanelOpen: true }));
  }

  setReducedMotion(reducedMotion: boolean): void {
    this._prefs.update((p) => ({ ...p, reducedMotion }));
  }
}
