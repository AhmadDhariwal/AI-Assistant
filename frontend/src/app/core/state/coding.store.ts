import { Injectable, computed, inject, signal } from '@angular/core';
import { ApiClientService } from '../api/api-client.service';
import {
  ApiError,
  CodingAgentView,
  CodingPrepareRequest,
  CodingPrepareResponse,
  CodingProposalsResponse,
  CodingWorkflowStageView,
} from '../api/api.models';

export interface FixtureFileEntry {
  path: string;
  change: 'modified' | 'added' | 'unchanged';
  verified: boolean;
  diff: string;
  sha256Before: string;
  sha256After: string;
}

export interface FixtureVerificationCheck {
  label: string;
  detail: string;
  status: 'pass' | 'info';
}

export interface FixtureTelemetry {
  workspaceName: string;
  revision: string;
  agentLabel: string;
  durationSeconds: number;
  exitCode: number;
  activePidsAfter: number;
  testsPassed: number;
  testsTotal: number;
  costMicroUsd: number;
}

const SYNTHETIC_FIXTURE_FILES: FixtureFileEntry[] = [
  {
    path: 'pricing_calc.py',
    change: 'modified',
    verified: true,
    sha256Before: '4f2a8c19d70b',
    sha256After: 'a1c9e3045b2f',
    diff: [
      'diff --git a/pricing_calc.py b/pricing_calc.py',
      '--- a/pricing_calc.py',
      '+++ b/pricing_calc.py',
      '@@ -4,3 +4,3 @@ def apply_discount(cents: int, percent: int) -> int:',
      '     """Apply integer percentage discount to cents."""',
      '-    return cents - (cents * percent) // 10',
      '+    return cents - (cents * percent) // 100',
    ].join('\n'),
  },
  {
    path: 'test_pricing_calc.py',
    change: 'added',
    verified: true,
    sha256Before: '—',
    sha256After: '7e8b21d49c01',
    diff: [
      'diff --git a/test_pricing_calc.py b/test_pricing_calc.py',
      '--- /dev/null',
      '+++ b/test_pricing_calc.py',
      '@@ -0,0 +1,6 @@',
      '+import unittest',
      '+from pricing_calc import apply_discount',
      '+class TestPricing(unittest.TestCase):',
      '+    def test_ten_percent(self):',
      '+        self.assertEqual(apply_discount(1000, 10), 900)',
    ].join('\n'),
  },
  {
    path: 'EXPECTED_SPEC.md',
    change: 'unchanged',
    verified: true,
    sha256Before: '9b44ef120c7a',
    sha256After: '9b44ef120c7a',
    diff: '@@ -1,2 +1,2 @@\n # Qualification Spec\n apply_discount divides by 100 (integer percent).',
  },
];

const SYNTHETIC_CHECKS: FixtureVerificationCheck[] = [
  {
    label: 'Snapshot SHA-256 integrity',
    detail: 'Declared vs. actual workspace hashes match',
    status: 'pass',
  },
  {
    label: 'Symlink / junction / hardlink guard',
    detail: 'Zero reparse points or multi-link files detected',
    status: 'pass',
  },
  {
    label: 'Protected .git / .env isolation',
    detail: 'No mutations outside allowed_paths',
    status: 'pass',
  },
  {
    label: 'Secret leak scan on diff & summary',
    detail: 'No credential patterns observed',
    status: 'pass',
  },
  {
    label: 'No auto-apply / no Git mutation',
    detail: 'allow_git_mutations=false, allow_auto_apply=false',
    status: 'info',
  },
];

const SYNTHETIC_TELEMETRY: FixtureTelemetry = {
  workspaceName: 'synthetic-pricing-sandbox (fixture)',
  revision: 'HEAD~0 (disposable temp copy)',
  agentLabel: 'MockCodingAgentAdapter (simulated=true)',
  durationSeconds: 1.42,
  exitCode: 0,
  activePidsAfter: 0,
  testsPassed: 4,
  testsTotal: 4,
  costMicroUsd: 0,
};

@Injectable({ providedIn: 'root' })
export class CodingStore {
  private readonly api = inject(ApiClientService);

  private readonly _agents = signal<CodingAgentView[]>([]);
  private readonly _isolationSummary = signal<string>(
    'Loading live coding-agent discovery from backend…',
  );
  private readonly _proposals = signal<CodingProposalsResponse | null>(null);
  private readonly _prepareResult = signal<CodingPrepareResponse | null>(null);
  private readonly _workflowStages = signal<CodingWorkflowStageView[]>([]);
  private readonly _loading = signal(false);
  private readonly _preparing = signal(false);
  private readonly _error = signal<string | null>(null);

  readonly agents = this._agents.asReadonly();
  readonly isolationSummary = this._isolationSummary.asReadonly();
  readonly proposals = this._proposals.asReadonly();
  readonly prepareResult = this._prepareResult.asReadonly();
  readonly workflowStages = this._workflowStages.asReadonly();
  readonly loading = this._loading.asReadonly();
  readonly preparing = this._preparing.asReadonly();
  readonly error = this._error.asReadonly();

  readonly fixtureFiles = signal<FixtureFileEntry[]>(SYNTHETIC_FIXTURE_FILES).asReadonly();
  readonly fixtureChecks = signal<FixtureVerificationCheck[]>(SYNTHETIC_CHECKS).asReadonly();
  readonly fixtureTelemetry = signal<FixtureTelemetry>(SYNTHETIC_TELEMETRY).asReadonly();

  private readonly _fixturePreviewEnabled = signal(false);
  private readonly _selectedFilePath = signal('pricing_calc.py');

  readonly fixturePreviewEnabled = this._fixturePreviewEnabled.asReadonly();
  readonly selectedFilePath = this._selectedFilePath.asReadonly();

  readonly selectedFile = computed(
    () =>
      SYNTHETIC_FIXTURE_FILES.find((f) => f.path === this._selectedFilePath()) ??
      SYNTHETIC_FIXTURE_FILES[0],
  );

  async refresh(): Promise<void> {
    this._loading.set(true);
    this._error.set(null);
    try {
      const [agentsRes, proposalsRes] = await Promise.all([
        this.api.getCodingAgents(),
        this.api.getCodingProposals(),
      ]);
      this._agents.set(agentsRes.agents);
      this._isolationSummary.set(agentsRes.isolation_summary);
      this._workflowStages.set(agentsRes.workflow_stages ?? []);
      this._proposals.set(proposalsRes);
    } catch (err) {
      this._error.set(
        err instanceof ApiError ? err.message : 'Unable to load coding-agent discovery status.',
      );
    } finally {
      this._loading.set(false);
    }
  }

  async prepareTask(req: CodingPrepareRequest): Promise<CodingPrepareResponse | null> {
    this._preparing.set(true);
    this._error.set(null);
    try {
      const res = await this.api.prepareCodingTask(req);
      this._prepareResult.set(res);
      if (res.workflow_stages?.length) {
        this._workflowStages.set(res.workflow_stages);
      }
      return res;
    } catch (err) {
      this._error.set(
        err instanceof ApiError ? err.message : 'Unable to prepare coding task policy preview.',
      );
      return null;
    } finally {
      this._preparing.set(false);
    }
  }

  setFixturePreviewEnabled(enabled: boolean): void {
    this._fixturePreviewEnabled.set(enabled);
  }

  selectFile(path: string): void {
    this._selectedFilePath.set(path);
  }
}
