import { Injectable, computed, signal } from '@angular/core';

export type CodingCapabilityState =
  | 'not_installed'
  | 'detected'
  | 'configured'
  | 'evaluation_only'
  | 'blocked'
  | 'qualified';

export interface CodingAgentRecord {
  agentId: string;
  displayName: string;
  command: string;
  capabilityState: CodingCapabilityState;
  executionPermitted: false;
  osIsolationVerified: false;
  reason: string;
  sandboxNote: string;
}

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

/**
 * Mirrors ADR-0013 real coding-agent capability boundaries.
 * Real specialist agents remain strictly BLOCKED pending P3-04B OS isolation
 * (AGENT-ISO-01 filesystem/secret isolation, AGENT-ISO-02 network egress).
 * Fixture preview data is strictly synthetic, offline-only, and opt-in.
 */
const REAL_AGENTS: CodingAgentRecord[] = [
  {
    agentId: 'codex',
    displayName: 'OpenAI Codex CLI',
    command: 'codex',
    capabilityState: 'blocked',
    executionPermitted: false,
    osIsolationVerified: false,
    reason: 'Blocked: AGENT-ISO-01 & AGENT-ISO-02 not commissioned in HTTP runtime.',
    sandboxNote: 'Selected P3-04B candidate (native Windows mxc sandbox).',
  },
  {
    agentId: 'gemini_cli',
    displayName: 'Google Gemini CLI',
    command: 'gemini',
    capabilityState: 'blocked',
    executionPermitted: false,
    osIsolationVerified: false,
    reason: 'Blocked: OS isolation uncommissioned; Docker deferred (no ADR).',
    sandboxNote: 'Pluggable CodingAgentAdapter.',
  },
  {
    agentId: 'claude_code',
    displayName: 'Anthropic Claude Code',
    command: 'claude',
    capabilityState: 'blocked',
    executionPermitted: false,
    osIsolationVerified: false,
    reason: 'Blocked: App-level permission flags only; OS kernel sandbox pending.',
    sandboxNote: 'Pluggable CodingAgentAdapter.',
  },
  {
    agentId: 'antigravity',
    displayName: 'Google Antigravity CLI',
    command: 'agy',
    capabilityState: 'blocked',
    executionPermitted: false,
    osIsolationVerified: false,
    reason: 'Blocked: Coupled to interactive personal session credentials.',
    sandboxNote: 'Pluggable CodingAgentAdapter.',
  },
];

const SYNTHETIC_FIXTURE_FILES: FixtureFileEntry[] = [
  {
    path: 'calc.py',
    change: 'modified',
    verified: true,
    sha256Before: '4f2a8c19d70b',
    sha256After: 'a1c9e3045b2f',
    diff: [
      'diff --git a/calc.py b/calc.py',
      '--- a/calc.py',
      '+++ b/calc.py',
      '@@ -10,5 +10,7 @@ def add(a: float, b: float) -> float:',
      '     return a + b',
      ' ',
      ' def divide(a: float, b: float) -> float:',
      '     """Return the quotient of a and b."""',
      '-    return a / b',
      '+    if b == 0:',
      '+        raise ValueError("Cannot divide by zero")',
      '+    return a / b',
    ].join('\n'),
  },
  {
    path: 'test_calc.py',
    change: 'added',
    verified: true,
    sha256Before: '—',
    sha256After: '7e8b21d49c01',
    diff: [
      'diff --git a/test_calc.py b/test_calc.py',
      '--- /dev/null',
      '+++ b/test_calc.py',
      '@@ -0,0 +1,8 @@',
      '+import unittest',
      '+from calc import divide',
      '+',
      '+class TestCalc(unittest.TestCase):',
      '+    def test_divide_by_zero_raises(self):',
      '+        with self.assertRaises(ValueError):',
      '+            divide(10, 0)',
    ].join('\n'),
  },
  {
    path: 'README.md',
    change: 'unchanged',
    verified: true,
    sha256Before: '9b44ef120c7a',
    sha256After: '9b44ef120c7a',
    diff: '@@ -1,3 +1,3 @@\n # Synthetic Calculator Fixture\n Offline disposable repository used for previewing verification layout.\n (No changes proposed.)',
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
  workspaceName: 'synthetic-calc-sandbox (fixture)',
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
  readonly realAgents = signal<CodingAgentRecord[]>(REAL_AGENTS).asReadonly();
  readonly fixtureFiles = signal<FixtureFileEntry[]>(SYNTHETIC_FIXTURE_FILES).asReadonly();
  readonly fixtureChecks = signal<FixtureVerificationCheck[]>(SYNTHETIC_CHECKS).asReadonly();
  readonly fixtureTelemetry = signal<FixtureTelemetry>(SYNTHETIC_TELEMETRY).asReadonly();

  private readonly _fixturePreviewEnabled = signal(false);
  private readonly _selectedFilePath = signal('calc.py');

  readonly fixturePreviewEnabled = this._fixturePreviewEnabled.asReadonly();
  readonly selectedFilePath = this._selectedFilePath.asReadonly();

  readonly selectedFile = computed(
    () =>
      SYNTHETIC_FIXTURE_FILES.find((f) => f.path === this._selectedFilePath()) ??
      SYNTHETIC_FIXTURE_FILES[0],
  );

  setFixturePreviewEnabled(enabled: boolean): void {
    this._fixturePreviewEnabled.set(enabled);
  }

  selectFile(path: string): void {
    this._selectedFilePath.set(path);
  }
}
