import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, inject, signal } from '@angular/core';
import { PreferencesStore, ThemeMode } from '../../core/state/preferences.store';
import { SystemStore } from '../../core/state/system.store';
import { formatMicroUsd } from '../../core/utils/format.util';
import { BadgeVariant, UiBadgeComponent } from '../../shared/components/ui-badge.component';
import { UiBudgetMeterComponent } from '../../shared/components/ui-budget-meter.component';
import { IconName, UiIconComponent } from '../../shared/components/ui-icon.component';

import { AccountComponent } from './account.component';
type SettingsTab = 'budget' | 'models' | 'system' | 'appearance';

@Component({
  selector: 'ai-settings',
  standalone: true,
  imports: [AccountComponent, UiBadgeComponent, UiBudgetMeterComponent, UiIconComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ai-page">
      <header class="ai-page-head">
        <div class="ai-page-head__text">
          <span class="ai-page-head__eyebrow">System</span>
          <h2 class="ai-page-head__title">Settings, Models &amp; Diagnostics</h2>
          <p class="ai-page-head__lede">Read-only security policies cannot be disabled or bypassed from the browser interface.</p>
        </div>
        <button type="button" class="ai-btn ai-btn--sm" (click)="refreshAll()">
          <ai-icon name="refresh" /> Refresh status
        </button>
      </header>

      <ai-account />
      <nav class="ai-tabs" role="tablist" aria-label="Settings sections">
        @for (t of tabs; track t.id) {
          <button
            type="button"
            role="tab"
            class="ai-tabs__btn"
            [class.is-active]="activeTab() === t.id"
            [attr.aria-selected]="activeTab() === t.id"
            (click)="activeTab.set(t.id)"
          >
            {{ t.label }}
          </button>
        }
      </nav>

      @switch (activeTab()) {
        @case ('budget') {
          <div class="ai-kpi-grid" aria-label="Monthly budget summary">
            <div class="ai-kpi-card">
              <span class="ai-icon-well" aria-hidden="true"><ai-icon name="shield" /></span>
              <div class="ai-kpi-card__body">
                <span class="ai-kpi-card__label">Available</span>
                <span class="ai-kpi-card__value">{{ fmtUsdShort(system.availableMicroUsd()) }}</span>
              </div>
            </div>
            <div class="ai-kpi-card">
              <span class="ai-icon-well ai-icon-well--info" aria-hidden="true"><ai-icon name="activity" /></span>
              <div class="ai-kpi-card__body">
                <span class="ai-kpi-card__label">Settled</span>
                <span class="ai-kpi-card__value">{{ fmtUsdShort(system.settledMicroUsd()) }}</span>
              </div>
            </div>
            <div class="ai-kpi-card">
              <span class="ai-icon-well ai-icon-well--warning" aria-hidden="true"><ai-icon name="lock" /></span>
              <div class="ai-kpi-card__body">
                <span class="ai-kpi-card__label">Active Holds</span>
                <span class="ai-kpi-card__value">{{ fmtUsdShort(system.heldMicroUsd()) }}</span>
              </div>
            </div>
            <div class="ai-kpi-card">
              <span class="ai-icon-well ai-icon-well--neutral" aria-hidden="true"><ai-icon name="cpu" /></span>
              <div class="ai-kpi-card__body">
                <span class="ai-kpi-card__label">Safety Reserve</span>
                <span class="ai-kpi-card__value">{{ fmtUsdShort(system.reserveMicroUsd()) }}</span>
              </div>
            </div>
          </div>

          <section class="ai-card ai-card--sectioned">
            <header class="ai-card__header">
              <div class="ai-card__title-group">
                <span class="ai-icon-well" aria-hidden="true"><ai-icon name="shield" /></span>
                <div>
                  <h3 class="ai-card__title">Budget &amp; Spend Governance</h3>
                  <p class="ai-card__subtitle">
                    Shared UTC ledger enforcing the $27.00 operational ceiling and $3.00 protected safety reserve ($30.00 monthly total).
                  </p>
                </div>
              </div>
              <ai-badge [variant]="budgetBadge()">{{ system.budgetStatus() }}</ai-badge>
            </header>
            <div class="ai-card__body">

            <ai-budget-meter
              label="Operational Ceiling & Protected Reserve"
              [settledMicroUsd]="system.settledMicroUsd()"
              [heldMicroUsd]="system.heldMicroUsd()"
              [availableMicroUsd]="system.availableMicroUsd()"
              [ceilingMicroUsd]="system.ceilingMicroUsd()"
              [reserveMicroUsd]="system.reserveMicroUsd()"
            />

            <div class="ai-kv-grid">
              <div class="ai-kv">
                <span class="ai-kv__k">Month (UTC)</span>
                <span class="ai-kv__v ai-mono">{{ system.status()?.month_utc || '—' }}</span>
              </div>
              <div class="ai-kv">
                <span class="ai-kv__k">Settled</span>
                <span class="ai-kv__v ai-mono">{{ fmtUsd(system.settledMicroUsd()) }}</span>
              </div>
              <div class="ai-kv">
                <span class="ai-kv__k">Active Holds</span>
                <span class="ai-kv__v ai-mono">{{ fmtUsd(system.heldMicroUsd()) }}</span>
              </div>
              <div class="ai-kv">
                <span class="ai-kv__k">Available</span>
                <span class="ai-kv__v ai-mono">{{ fmtUsd(system.availableMicroUsd()) }}</span>
              </div>
            </div>
            </div>
          </section>

          <section class="ai-card">
            <header class="ai-card__header">
              <h3 class="ai-card__title">Tavily Research Credits</h3>
              @if (system.tavilyAccount(); as tav) {
                <ai-badge [variant]="tav.free_tier_eligible ? 'local' : 'danger'">
                  {{ tav.free_tier_eligible ? 'Free Tier Eligible' : 'Blocked' }}
                </ai-badge>
              } @else {
                <ai-badge variant="neutral">Not verified</ai-badge>
              }
            </header>
            @if (system.tavilyAccount(); as tav) {
              <div class="ai-kv-grid">
                <div class="ai-kv"><span class="ai-kv__k">Plan</span><span class="ai-kv__v">{{ tav.plan }}</span></div>
                <div class="ai-kv"><span class="ai-kv__k">Used / Limit</span><span class="ai-kv__v ai-mono">{{ tav.plan_usage }} / {{ tav.plan_limit }}</span></div>
                <div class="ai-kv"><span class="ai-kv__k">Remaining</span><span class="ai-kv__v ai-mono">{{ tav.remaining_credits }}</span></div>
                <div class="ai-kv"><span class="ai-kv__k">PAYG</span><span class="ai-kv__v">{{ tav.paygo_limit === 0 && tav.paygo_usage === 0 ? 'Off ($0.00)' : 'Enabled (Blocked)' }}</span></div>
              </div>
            } @else {
              <p class="ai-hint">
                {{ system.publicResearchConfigured() ? 'Click Verify Free Tier on the Research screen to check live quota.' : 'Tavily API key is not configured in this runtime.' }}
              </p>
            }
          </section>
        }

        @case ('models') {
          <section class="ai-card">
            <header class="ai-card__header">
              <h3 class="ai-card__title">Provider Capability Matrix</h3>
              <ai-badge variant="neutral">{{ system.status()?.provider_capabilities?.length || 0 }} indexed</ai-badge>
            </header>

            <div class="ai-table-wrap">
              <table class="ai-table">
                <thead>
                  <tr><th>Provider</th><th>Model</th><th>State</th><th>Eligible</th><th>Reason</th></tr>
                </thead>
                <tbody>
                  @for (cap of system.status()?.provider_capabilities || []; track cap.profile_key) {
                    <tr>
                      <td class="ai-mono">{{ cap.provider }}</td>
                      <td class="ai-mono">{{ cap.model }}</td>
                      <td>
                        <ai-badge [variant]="capabilityVariant(cap.state)">{{ cap.state }}</ai-badge>
                      </td>
                      <td>{{ cap.eligible ? 'Yes' : 'No' }}</td>
                      <td class="ai-hint">{{ cap.reason || '—' }}</td>
                    </tr>
                  } @empty {
                    <tr><td colspan="5" class="ai-hint">No live provider capabilities reported in this offline runtime.</td></tr>
                  }
                </tbody>
              </table>
            </div>
          </section>

          <section class="ai-card">
            <h3 class="ai-card__title">Local Models &amp; Profiles</h3>
            <div class="ai-table-wrap">
              <table class="ai-table">
                <thead>
                  <tr><th>Provider</th><th>Model</th><th>State</th><th>Candidate</th></tr>
                </thead>
                <tbody>
                  @for (m of system.status()?.local_models || []; track m.model) {
                    <tr>
                      <td class="ai-mono">{{ m.provider }}</td>
                      <td class="ai-mono">{{ m.model }}</td>
                      <td><ai-badge variant="local">{{ m.state }}</ai-badge></td>
                      <td>{{ m.candidate ? 'Yes' : 'No' }}</td>
                    </tr>
                  } @empty {
                    <tr><td colspan="4" class="ai-hint">Local service status: {{ system.status()?.local_service || 'not_checked' }}.</td></tr>
                  }
                </tbody>
              </table>
            </div>
          </section>
        }

        @case ('system') {
          <section class="ai-card">
            <header class="ai-card__header">
              <h3 class="ai-card__title">Runtime Diagnostics</h3>
              <ai-badge [variant]="system.stopActive() ? 'danger' : 'success'">
                {{ system.stopActive() ? 'Emergency Stop Active' : 'Normal Operation' }}
              </ai-badge>
            </header>
            @if (system.status(); as s) {
              <div class="ai-kv-grid">
                <div class="ai-kv"><span class="ai-kv__k">Stop Generation</span><span class="ai-kv__v ai-mono">{{ s.stop_generation }}</span></div>
                <div class="ai-kv"><span class="ai-kv__k">Queued Tasks</span><span class="ai-kv__v ai-mono">{{ s.queued_tasks }}</span></div>
                <div class="ai-kv"><span class="ai-kv__k">Active Local Execs</span><span class="ai-kv__v ai-mono">{{ s.active_local_executions }}</span></div>
                <div class="ai-kv"><span class="ai-kv__k">Unresolved Execs</span><span class="ai-kv__v ai-mono">{{ s.unresolved_local_executions }}</span></div>
                <div class="ai-kv"><span class="ai-kv__k">Inference Busy</span><span class="ai-kv__v">{{ s.inference_busy ? 'Yes' : 'No' }}</span></div>
                <div class="ai-kv"><span class="ai-kv__k">Local Voice</span><span class="ai-kv__v ai-mono">{{ system.voice()?.state || 'unknown' }}</span></div>
              </div>
            }
          </section>

          <section class="ai-card">
            <header class="ai-card__header">
              <h3 class="ai-card__title">Hardware Profile &amp; Portable Installation Readiness</h3>
              @if (system.environment(); as env) {
                <ai-badge [variant]="env.ui_frontend_active === 'angular' ? 'success' : 'neutral'">
                  Active UI: {{ env.ui_frontend_active }}
                </ai-badge>
              }
            </header>

            @if (system.environment(); as env) {
              <div class="ai-kv-grid">
                <div class="ai-kv">
                  <span class="ai-kv__k">OS / Build</span>
                  <span class="ai-kv__v ai-mono">{{ env.hardware.os_name }} {{ env.hardware.windows_build ?? env.hardware.os_version }} ({{ env.hardware.architecture }})</span>
                </div>
                <div class="ai-kv">
                  <span class="ai-kv__k">CPU Cores</span>
                  <span class="ai-kv__v ai-mono">{{ env.hardware.cpu_logical_cores }} logical</span>
                </div>
                <div class="ai-kv">
                  <span class="ai-kv__k">Memory (RAM)</span>
                  <span class="ai-kv__v ai-mono">{{ env.hardware.available_ram_mib }} / {{ env.hardware.total_ram_mib }} MiB avail</span>
                </div>
                <div class="ai-kv">
                  <span class="ai-kv__k">Disk ({{ env.hardware.disk_drive }})</span>
                  <span class="ai-kv__v ai-mono">{{ env.hardware.disk_free_mib }} / {{ env.hardware.disk_total_mib }} MiB free</span>
                </div>
                <div class="ai-kv">
                  <span class="ai-kv__k">Hardware Tier</span>
                  <span class="ai-kv__v ai-mono">{{ env.recommendation.tier }} ({{ env.recommendation.recommended_mode }})</span>
                </div>
                <div class="ai-kv">
                  <span class="ai-kv__k">Angular Build</span>
                  <span class="ai-kv__v">{{ env.angular_build_available ? 'Ready' : 'Missing' }}{{ env.angular_fallback_active ? ' (fallback active)' : '' }}</span>
                </div>
              </div>

              @if (env.hardware.gpus.length > 0) {
                <p class="ai-hint">
                  GPUs:
                  @for (g of env.hardware.gpus; track g.name) {
                    <span class="ai-mono">{{ g.name }} ({{ g.acceleration }})</span>
                  }
                </p>
              }

              <div class="ai-table-wrap">
                <table class="ai-table">
                  <thead>
                    <tr><th>Step</th><th>Capability</th><th>Action</th><th>Detail</th></tr>
                  </thead>
                  <tbody>
                    @for (step of env.provisioning.steps; track step.step_id) {
                      <tr>
                        <td class="ai-mono">{{ step.step_id }}</td>
                        <td class="ai-mono">{{ step.capability }}</td>
                        <td>
                          <ai-badge [variant]="step.action === 'skip_compatible' ? 'success' : step.action === 'blocked' ? 'blocked' : 'warning'">
                            {{ step.action }}
                          </ai-badge>
                        </td>
                        <td class="ai-hint">{{ step.description }}</td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            } @else {
              <p class="ai-hint">Hardware and provisioning preview not loaded yet. Click Refresh status above.</p>
            }

            <pre class="ai-code-box">.\scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,frontend,coding-agent -Json</pre>
            <div class="ai-alert ai-alert--info">
              <ai-icon name="lock" />
              <span>Security controls (pairing, consent binding, single-use approvals, Emergency Stop, $27 ceiling, no auto-fallback) are authoritative on the backend and read-only here.</span>
            </div>
          </section>
        }

        @case ('appearance') {
          <section class="ai-card">
            <h3 class="ai-card__title">Theme</h3>
            <div class="ai-theme-grid">
              @for (th of themes; track th.id) {
                <button
                  type="button"
                  class="ai-theme-card"
                  [class.is-active]="prefs.prefs().theme === th.id"
                  (click)="prefs.setTheme(th.id)"
                >
                  <span class="ai-row"><ai-icon [name]="th.icon" /> {{ th.label }}</span>
                  @if (prefs.prefs().theme === th.id) {
                    <ai-icon name="check" />
                  }
                </button>
              }
            </div>
          </section>

          <section class="ai-card">
            <h3 class="ai-card__title">Accessibility &amp; Layout Preferences</h3>
            <p class="ai-hint">Only non-sensitive interface preferences are saved in browser storage.</p>

            <div class="ai-between">
              <span>Text size</span>
              <div class="ai-row">
                <button
                  type="button"
                  class="ai-btn ai-btn--sm"
                  [class.ai-btn--primary]="prefs.prefs().textSize === 'regular'"
                  (click)="prefs.setTextSize('regular')"
                >Regular</button>
                <button
                  type="button"
                  class="ai-btn ai-btn--sm"
                  [class.ai-btn--primary]="prefs.prefs().textSize === 'large'"
                  (click)="prefs.setTextSize('large')"
                >Large</button>
              </div>
            </div>

            <label class="ai-checkbox-row">
              <input
                type="checkbox"
                [checked]="prefs.prefs().reducedMotion"
                (change)="toggleReducedMotion($event)"
              />
              <span>Force reduced motion (overrides CSS transition durations to near-zero)</span>
            </label>
          </section>
        }
      }
    </div>
  `,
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
