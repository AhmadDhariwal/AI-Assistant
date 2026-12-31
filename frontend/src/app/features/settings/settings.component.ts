import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, inject, signal } from '@angular/core';
import { PreferencesStore, ThemeMode } from '../../core/state/preferences.store';
import { SystemStore } from '../../core/state/system.store';
import { formatMicroUsd } from '../../core/utils/format.util';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiBudgetMeterComponent } from '../../shared/components/ui-budget-meter/ui-budget-meter.component';
import { IconName, UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';

import { AccountComponent } from './account/account.component';
import { ComputerControlComponent } from './computer-control/computer-control.component';
import { RemoteAccessComponent } from './remote-access/remote-access.component';
type SettingsTab = 'budget' | 'models' | 'system' | 'appearance';

@Component({
  selector: 'ai-settings',
  standalone: true,
  imports: [AccountComponent, ComputerControlComponent, RemoteAccessComponent, UiBadgeComponent, UiBudgetMeterComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './settings.component.html',
})
export class SettingsComponent implements OnInit {
  protected readonly system = inject(SystemStore);
  protected readonly prefs = inject(PreferencesStore);

  ngOnInit(): void {
    void this.system.refreshEnvironment();
  }

  protected readonly activeTab = signal<SettingsTab>(window.location.hash === '#models' ? 'models' : 'budget');
  protected readonly tabs: { id: SettingsTab; label: string }[] = [
    { id: 'budget', label: 'Budget & Credits' },
    { id: 'models', label: 'Models & Providers' },
    { id: 'system', label: 'System Health & Install' },
    { id: 'appearance', label: 'Appearance' },
  ];

  protected readonly themes: { id: ThemeMode; label: string; icon: IconName }[] = [
    { id: 'light', label: 'Light', icon: 'sun' },
    { id: 'dark', label: 'Dark', icon: 'moon' },
    { id: 'system', label: 'System', icon: 'monitor' },
  ];

  protected budgetBadge(): BadgeVariant {
    const s = this.system.budgetStatus();
    if (s === 'ok') return 'success';
    if (s === 'advisory' || s === 'warning') return 'warning';
    if (s === 'exhausted') return 'danger';
    return 'neutral';
  }

  protected capabilityVariant(state: string): BadgeVariant {
    if (state === 'commissioned' || state === 'configured') return 'success';
    if (state === 'evaluation_only') return 'warning';
    if (state === 'blocked') return 'blocked';
    return 'neutral';
  }

  protected fmtUsd(microUsd: number): string {
    return formatMicroUsd(microUsd, 6);
  }

  protected fmtUsdShort(microUsd: number): string {
    return formatMicroUsd(microUsd, 2);
  }

  protected toggleReducedMotion(event: Event): void {
    this.prefs.setReducedMotion((event.target as HTMLInputElement).checked);
  }

  protected refreshAll(): void {
    void this.system.refreshStatus();
    void this.system.refreshVoice();
    void this.system.refreshEnvironment();
  }
}
