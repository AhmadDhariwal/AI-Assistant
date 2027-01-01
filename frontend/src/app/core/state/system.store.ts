import { Injectable, computed, inject, signal } from '@angular/core';
import { ApiClientService } from '../api/api-client.service';
import {
  ApiError,
  EnvironmentInfoResponse,
  ModelOption,
  SystemStatus,
  TavilyUsageView,
  VoiceAvailability,
} from '../api/api.models';
import { ToastStore } from './toast.store';

export type ConnectionState = 'unpaired' | 'connecting' | 'connected' | 'reconnecting' | 'disconnected';

export const DEFAULT_CEILING_MICRO_USD = 27_000_000;
export const DEFAULT_RESERVE_MICRO_USD = 3_000_000;
export const DEFAULT_TOTAL_BUDGET_MICRO_USD = 30_000_000;

@Injectable({ providedIn: 'root' })
export class SystemStore {
  private readonly api = inject(ApiClientService);
  private readonly toasts = inject(ToastStore);

  private readonly _status = signal<SystemStatus | null>(null);
  private readonly _environment = signal<EnvironmentInfoResponse | null>(null);
  private readonly _voice = signal<VoiceAvailability | null>(null);
  private readonly _tavilyAccount = signal<TavilyUsageView | null>(null);
  private readonly _connection = signal<ConnectionState>('unpaired');
  private readonly _stopBusy = signal(false);
  private readonly _loading = signal(false);
  private readonly _error = signal<string | null>(null);

  readonly status = this._status.asReadonly();
  readonly environment = this._environment.asReadonly();
  readonly voice = this._voice.asReadonly();
  readonly tavilyAccount = this._tavilyAccount.asReadonly();
  readonly connection = this._connection.asReadonly();
  readonly stopBusy = this._stopBusy.asReadonly();
  readonly loading = this._loading.asReadonly();
  readonly error = this._error.asReadonly();

  readonly stopActive = computed(() => Boolean(this._status()?.stop_active));
  readonly stopGeneration = computed(() => this._status()?.stop_generation ?? 0);
  readonly budgetStatus = computed(() => this._status()?.budget_status ?? 'disabled');

  readonly priceWarnings = computed(() => this._status()?.price_warnings ?? []);

  readonly settledMicroUsd = computed(() => this._status()?.settled_micro_usd ?? 0);
  readonly heldMicroUsd = computed(() => this._status()?.held_micro_usd ?? 0);
  readonly ceilingMicroUsd = computed(
    () => this._status()?.ceiling_micro_usd ?? DEFAULT_CEILING_MICRO_USD,
  );
  readonly reserveMicroUsd = computed(
    () => this._status()?.safety_reserve_micro_usd ?? DEFAULT_RESERVE_MICRO_USD,
  );
  readonly totalBudgetMicroUsd = computed(
    () => this._status()?.monthly_budget_micro_usd ?? DEFAULT_TOTAL_BUDGET_MICRO_USD,
  );
  readonly availableMicroUsd = computed(
    () => this._status()?.available_micro_usd ?? DEFAULT_CEILING_MICRO_USD,
  );

  readonly workspaceRetrievalEnabled = computed(
    () => this._status()?.workspace_retrieval_enabled !== false,
  );
  readonly publicResearchConfigured = computed(
    () => Boolean(this._status()?.public_research_configured),
  );
  readonly mockMode = computed(() => Boolean(this._status()?.configured_providers?.['mock']));
  readonly liveChatEnabled = computed(() => Boolean(this._status()?.live_chat_enabled));
  readonly localChatEnabled = computed(() => Boolean(this._status()?.local_chat_enabled));
  readonly explicitModelSelection = computed(() =>
    Boolean(this._status()?.explicit_model_selection),
  );

  readonly availableModels = computed<ModelOption[]>(() => {
    const s = this._status();
    if (!s) return [];
    const list: ModelOption[] = [];
    if (s.local_chat_enabled) {
      for (const p of s.local_chat_profiles) {
        list.push({
          profile_key: p.profile_key,
          provider: p.provider,
          model: p.model,
          label: p.label,
          isCloud: false,
          evaluationOnly: Boolean(p.evaluation_only),
          maxReservationMicroUsd: 0,
        });
      }
    }
    if (s.live_chat_enabled) {
      for (const p of s.live_chat_profiles) {
        list.push({
          profile_key: p.profile_key,
          provider: p.provider,
          model: p.model,
          label: p.label,
          isCloud: true,
          evaluationOnly: false,
          maxReservationMicroUsd: p.max_reservation_micro_usd,
        });
      }
    }
    return list;
  });

  readonly synthesisModels = computed<ModelOption[]>(() => [
    ...this.availableModels(),
    {
      profile_key: 'mock',
      provider: 'mock',
      model: 'fixture',
      label: 'Offline mock · $0.00',
      isCloud: false,
      evaluationOnly: true,
      maxReservationMicroUsd: 0,
    },
  ]);

  setConnection(state: ConnectionState): void {
    this._connection.set(state);
  }

  setTavilyAccount(account: TavilyUsageView | null): void {
    this._tavilyAccount.set(account);
  }

  async refreshStatus(): Promise<SystemStatus | null> {
    this._loading.set(true);
    this._error.set(null);
    try {
      const status = await this.api.getSystemStatus();
      this._status.set(status);
      if (status.tavily_account) {
        this._tavilyAccount.set(status.tavily_account);
      }
      this._connection.set('connected');
      return status;
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Unable to load system status.';
      this._error.set(message);
      if (!(err instanceof ApiError && err.status === 401)) {
        this._connection.set('disconnected');
      }
      return null;
    } finally {
      this._loading.set(false);
    }
  }

  async refreshVoice(): Promise<VoiceAvailability | null> {
    try {
      const v = await this.api.getVoiceAvailability();
      this._voice.set(v);
      return v;
    } catch {
      return null;
    }
  }

  async refreshEnvironment(): Promise<EnvironmentInfoResponse | null> {
    try {
      const env = await this.api.getEnvironmentInfo();
      this._environment.set(env);
      return env;
    } catch {
      return null;
    }
  }

  async activateEmergencyStop(reason?: string): Promise<boolean> {
    if (this._stopBusy() || this.stopActive()) return false;
    this._stopBusy.set(true);
    try {
      const res = await this.api.emergencyStop({ action: 'activate', reason: reason ?? null });
      this._status.update((s) =>
        s ? { ...s, stop_active: res.stop_active, stop_generation: res.stop_generation } : s,
      );
      await this.refreshStatus();
      this.toasts.push(
        'Emergency Stop activated. Reset Stop explicitly when ready to resume.',
        'warning',
        7000,
      );
      return true;
    } catch (err) {
      this.toasts.push(
        err instanceof ApiError ? err.message : 'Failed to activate Emergency Stop.',
        'error',
      );
      return false;
    } finally {
      this._stopBusy.set(false);
    }
  }

  async resetEmergencyStop(reason?: string): Promise<boolean> {
    if (this._stopBusy() || !this.stopActive()) return false;
    this._stopBusy.set(true);
    try {
      const res = await this.api.emergencyStop({
        action: 'reset',
        expected_generation: this.stopGeneration(),
        reason: reason ?? null,
      });
      this._status.update((s) =>
        s ? { ...s, stop_active: res.stop_active, stop_generation: res.stop_generation } : s,
      );
      await this.refreshStatus();
      this.toasts.push('Emergency Stop reset. Workstation ready.', 'success');
      return true;
    } catch (err) {
      this.toasts.push(
        err instanceof ApiError ? err.message : 'Failed to reset Emergency Stop.',
        'error',
      );
      return false;
    } finally {
      this._stopBusy.set(false);
    }
  }

  reset(): void {
    this._status.set(null);
    this._environment.set(null);
    this._voice.set(null);
    this._tavilyAccount.set(null);
    this._connection.set('unpaired');
    this._stopBusy.set(false);
    this._loading.set(false);
    this._error.set(null);
  }
}
