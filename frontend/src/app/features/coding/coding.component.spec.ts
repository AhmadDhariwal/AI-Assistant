import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { CodingStore } from '../../core/state/coding.store';
import { CodingComponent } from './coding.component';

describe('CodingComponent P3-04C gating and workflow', () => {
  it('loads real blocked discovery from backend and hides fixture workbench until opted in', async () => {
    const mockApi = {
      getCodingAgents: vi.fn().mockResolvedValue({
        real_execution_permitted: false,
        isolation_summary: 'Codex runtime attestation failed (WFP_POLICY_MISSING).',
        workspaces: [],
        workflow_stages: [
          { stage_id: 'user_request', label: 'User request', status: 'ready', detail: 'Goal submitted.' },
          { stage_id: 'task_proposal', label: 'Task proposal', status: 'ready', detail: 'Dry-run preview.' },
          { stage_id: 'owner_approval', label: 'Owner approval', status: 'blocked', detail: 'Needs R3 binding.' },
          { stage_id: 'isolated_execution', label: 'Isolated execution', status: 'blocked', detail: 'Needs WFP.' },
          { stage_id: 'independent_verification', label: 'Independent verification', status: 'pending_commissioning', detail: 'Snapshot & tests.' },
          { stage_id: 'diff_review', label: 'Diff review', status: 'pending_commissioning', detail: 'Unified diff.' },
          { stage_id: 'explicit_application', label: 'Explicit application', status: 'pending_commissioning', detail: 'No auto-apply.' },
        ],
        agents: [
          {
            agent_id: 'codex',
            display_name: 'OpenAI Codex CLI',
            capability_state: 'not_installed',
            detected: false,
            executable_name: null,
            executable_sha256: null,
            trust_verified: false,
            os_isolation_verified: false,
            execution_permitted: false,
            blocked_reason: 'CLI not installed on this host.',
            install_hint: 'Owner-approved manual install only.',
            official_docs_url: 'https://developers.openai.com/codex/cli/',
            estimated_download_mb: 400,
            estimated_disk_mb: 550,
            requires_admin: false,
          },
        ],
      }),
      getCodingProposals: vi.fn().mockResolvedValue({
        real_execution_permitted: false,
        blocked_reason: 'No live specialist coding-agent runs exist.',
        proposals: [],
        verification_results: [],
      }),
      listCodingTasks: vi.fn().mockResolvedValue([]),
    };

    await TestBed.configureTestingModule({
      imports: [CodingComponent],
      providers: [{ provide: ApiClientService, useValue: mockApi }],
    }).compileComponents();

    const fixture = TestBed.createComponent(CodingComponent);
    fixture.detectChanges();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;

    expect(mockApi.getCodingAgents).toHaveBeenCalled();
    expect(mockApi.getCodingProposals).toHaveBeenCalled();
    expect(el.textContent).toContain('OpenAI Codex CLI');
    expect(el.textContent).toContain('NOT INSTALLED · BLOCKED');
    expect(el.textContent).toContain('Real coding-agent execution is disabled.');
    expect(el.textContent).toContain('P3-04C Execution Workflow Pipeline');
    expect(el.textContent).toContain('1. User request');
    expect(el.textContent).toContain('7. Explicit application');
    expect(el.querySelector('.ai-coding-workbench')).toBeNull();
    const agentButtons = Array.from(el.querySelectorAll('.ai-agent-strip button')) as HTMLButtonElement[];
    expect(agentButtons.length).toBeGreaterThan(0);
    expect(agentButtons.every((b) => b.disabled)).toBe(true);

    const toggle = el.querySelector('#ai-coding-fixture-toggle') as HTMLInputElement;
    toggle.click();
    fixture.detectChanges();

    expect(el.textContent).toContain('SIMULATED');
    expect(el.querySelector('.ai-coding-workbench')).not.toBeNull();
  });

  describe('eligible 7-stage real Codex flow', () => {
    const baseTask = {
      task_id: 'task-1',
      agent_id: 'codex',
      display_name: 'OpenAI Codex CLI',
      workspace_id: 'ws0123456789abcd',
      workspace_name: 'demo-pricing',
      goal: 'Fix divisor bug in pricing_calc.py',
      target_paths: ['pricing_calc.py'],
      verification_profile: 'unittest' as const,
      spend_cap_micro_usd: 50_000,
      simulated_provider: true,
      created_at: '2026-12-22T19:00:00Z',
      updated_at: '2026-12-22T19:00:01Z',
      execution_approval: {
        approval_id: 'app-exec-1',
        stage: 'isolated_execution' as const,
        status: 'PENDING' as const,
        fingerprint: 'a'.repeat(64),
        expires_at: '2026-12-22T19:05:00Z',
        summary: {
          model: 'gpt-6-luna',
          max_requests: 3,
          timeout_seconds: 60,
          max_actual_input_tokens: 20_000,
          max_admitted_input_tokens: 30_000,
          max_total_output_tokens: 1_000,
        },
      },
      apply_approval: null,
      patch_digest: null,
      proposed_changes: [],
      verification: null,
      telemetry: null,
      summary: '',
      error_code: null,
      error_message: null,
      can_rollback: false,
      backup_id: null,
      events: [{ timestamp: '2026-12-22T19:00:00Z', stage: 'proposal_created', message: 'Created.' }],
      workflow_stages: [
        { stage_id: 'owner_approval', label: 'Owner approval', status: 'active' as const, detail: 'Pending.' },
      ],
    };

    const reviewTask = {
      ...baseTask,
      status: 'ready_for_review' as const,
      execution_approval: { ...baseTask.execution_approval, status: 'CONSUMED' as const },
      apply_approval: {
        approval_id: 'app-apply-1',
        stage: 'explicit_application' as const,
        status: 'PENDING' as const,
        fingerprint: 'b'.repeat(64),
        expires_at: '2026-12-22T19:15:00Z',
        summary: {},
      },
      patch_digest: 'c'.repeat(64),
      proposed_changes: [
        {
          path: 'pricing_calc.py',
          kind: 'modify' as const,
          before_sha256: '1'.repeat(64),
          after_sha256: '2'.repeat(64),
          unified_diff: '--- a/pricing_calc.py\n+++ b/pricing_calc.py\n@@ -1 +1 @@\n-x // 10\n+x // 100',
          added_lines: 1,
          removed_lines: 1,
        },
      ],
      verification: {
        passed: true,
        checks: [{ label: 'Independent tests (unittest)', passed: true, detail: 'exit_code=0' }],
        failure_reasons: [],
        unexpected_paths: [],
        escape_detected: false,
        git_config_unchanged: true,
        test_profile: 'unittest' as const,
        test_passed: true,
        test_exit_code: 0,
        test_output_excerpt: 'Ran 3 tests\nOK',
      },
      telemetry: {
        duration_ms: 1500,
        exit_code: 0,
        timed_out: false,
        cancelled: false,
        process_tree_quiesced: true,
        thread_id: 'thr_1',
        event_count: 5,
        requests_forwarded: 2,
        requests_denied: 0,
        incomplete_responses: 0,
        input_tokens: 1000,
        cached_input_tokens: 200,
        output_tokens: 50,
        reserved_micro_usd: 4000,
        settled_micro_usd: 100,
        uncertain_holds: 0,
        simulated_provider: true,
      },
    };

    const appliedTask = {
      ...reviewTask,
      status: 'applied' as const,
      apply_approval: { ...reviewTask.apply_approval, status: 'CONSUMED' as const },
      can_rollback: true,
      backup_id: 'backup123456',
    };

    const rolledBackTask = {
      ...appliedTask,
      status: 'rolled_back' as const,
      can_rollback: false,
    };

    beforeEach(() => {
      TestBed.resetTestingModule();
    });

    it('walks proposal -> R3 approve -> diff review -> apply -> rollback', async () => {
      const mockApi = {
        getCodingAgents: vi.fn().mockResolvedValue({
          real_execution_permitted: true,
          isolation_summary: 'Real Codex attested & eligible.',
          attestation: {
            eligible: true,
            executable_sha256: 'e'.repeat(64),
            enforcer_sha256: 'f'.repeat(64),
            appcontainer_profile: 'AI.Assistant.Codex',
            appcontainer_sid: 'S-1-15-2-1',
            broker_endpoint: 'http://127.0.0.1:49871/v1',
            wfp_verified: true,
            wfp_sublayer_weight: 65532,
            expected_sublayer_weight: 65532,
            wfp_filter_count: 7,
            wfp_policy_digest: 'd'.repeat(64),
            clear_action_right: false,
            external_preempting_permits: 0,
            attested_at: '2026-12-22T19:00:00Z',
            blockers: [],
          },
          workspaces: [
            {
              workspace_id: 'ws0123456789abcd',
              name: 'demo-pricing',
              file_count: 2,
              has_git: true,
              sample_files: ['pricing_calc.py', 'test_pricing_calc.py'],
            },
          ],
          workflow_stages: [
            { stage_id: 'user_request', label: 'User request', status: 'ready', detail: 'Ready.' },
          ],
          agents: [
            {
              agent_id: 'codex',
              display_name: 'OpenAI Codex CLI',
              capability_state: 'available',
              detected: true,
              executable_name: 'codex.exe',
              executable_sha256: 'e'.repeat(64),
              trust_verified: true,
              os_isolation_verified: true,
              execution_permitted: true,
              blocked_reason: 'Commissioned.',
              install_hint: '',
              official_docs_url: '',
              estimated_download_mb: 0,
              estimated_disk_mb: 0,
              requires_admin: false,
            },
            {
              agent_id: 'gemini_cli',
              display_name: 'Google Gemini CLI',
              capability_state: 'not_installed',
              detected: false,
              executable_name: null,
              executable_sha256: null,
              trust_verified: false,
              os_isolation_verified: false,
              execution_permitted: false,
              blocked_reason: 'Not commissioned.',
              install_hint: '',
              official_docs_url: '',
              estimated_download_mb: 50,
              estimated_disk_mb: 120,
              requires_admin: false,
            },
          ],
        }),
        getCodingProposals: vi.fn().mockResolvedValue({
          real_execution_permitted: true,
          blocked_reason: 'Ready.',
          proposals: [],
          verification_results: [],
        }),
        listCodingTasks: vi.fn().mockResolvedValue([]),
        createCodingTask: vi.fn().mockResolvedValue({ ...baseTask, status: 'awaiting_execution_approval' }),
        decideCodingExecution: vi.fn().mockResolvedValue(reviewTask),
        applyCodingPatch: vi.fn().mockResolvedValue(appliedTask),
        rollbackCodingPatch: vi.fn().mockResolvedValue(rolledBackTask),
      };

      await TestBed.configureTestingModule({
        imports: [CodingComponent],
        providers: [{ provide: ApiClientService, useValue: mockApi }],
      }).compileComponents();

      const fixture = TestBed.createComponent(CodingComponent);
      const store = TestBed.inject(CodingStore);
      fixture.detectChanges();
      await new Promise((r) => setTimeout(r, 0));
      fixture.detectChanges();

      const el = fixture.nativeElement as HTMLElement;
      expect(el.textContent).toContain('AVAILABLE · ATTESTED');
      expect(el.textContent).toContain('Sublayer: 65532');
      // Only codex is enabled; gemini_cli remains disabled.
      const agentBtns = Array.from(el.querySelectorAll('.ai-agent-strip button')) as HTMLButtonElement[];
      expect(agentBtns[0].disabled).toBe(false);
      expect(agentBtns[1].disabled).toBe(true);

      await store.createTask({
        agent_id: 'codex',
        workspace_id: 'ws0123456789abcd',
        goal: 'Fix divisor bug in pricing_calc.py',
        target_paths: ['pricing_calc.py'],
        verification_profile: 'unittest',
        requested_spend_cap_micro_usd: 50_000,
      });
      fixture.detectChanges();
      const approval = el.querySelector('#ai-coding-exec-approval-card')?.textContent ?? '';
      expect(approval).toContain('3 requests / 60s / 0 retries');
      expect(approval).toContain('20,000 used / 30,000 with estimates');
      expect(approval).toContain('1,000');

      await store.decideExecution('approve');
      fixture.detectChanges();
      expect(el.querySelector('#ai-coding-apply-approval-card')).not.toBeNull();
      expect(el.textContent).toContain('Untrusted Diff');
      expect(el.textContent).toContain('PASSED');

      await store.applyPatch('apply');
      fixture.detectChanges();
      expect(el.querySelector('#ai-coding-rollback-btn')).not.toBeNull();

      await store.rollbackPatch();
      fixture.detectChanges();
      expect(el.textContent).toContain('ROLLED_BACK');
    });
  });
});
