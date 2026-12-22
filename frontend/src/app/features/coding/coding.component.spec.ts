import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { CodingComponent } from './coding.component';

describe('CodingComponent ADR-0013 gating', () => {
  const mockApi = {
    getCodingAgents: vi.fn().mockResolvedValue({
      real_execution_permitted: false,
      isolation_summary: 'Zero-capability LPAC probe verified; real CLIs remain blocked.',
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
    prepareCodingTask: vi.fn().mockResolvedValue({
      agent_id: 'codex',
      display_name: 'OpenAI Codex CLI',
      execution_permitted: false,
      status: 'blocked',
      blocked_code: 'AGENT_NOT_INSTALLED',
      blocked_reason: 'OpenAI Codex CLI is not installed on this host.',
      normalized_target_paths: ['pricing_calc.py'],
      policy_summary: { allow_git_mutations: false },
      budget_preview: {
        requested_spend_cap_micro_usd: 50_000,
        available_micro_usd: 26_998_430,
        safety_reserve_micro_usd: 3_000_000,
      },
      approval_requirements: [],
      proposed_changes: [],
      verification_results: [],
    }),
  };

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [CodingComponent],
      providers: [{ provide: ApiClientService, useValue: mockApi }],
    }).compileComponents();
  });

  it('loads real blocked discovery from backend and hides fixture workbench until opted in', async () => {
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
    expect(el.textContent).toContain('P3-04C Execution Workflow Contract');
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
});
