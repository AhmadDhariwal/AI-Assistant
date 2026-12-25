import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { describe, expect, it, vi } from 'vitest';
import { CodingStore } from '../../../core/state/coding.store';
import { UiDialogService } from '../../services/ui-dialog.service';
import { CodingTaskComponent, goalTitle, stageLabel } from './coding-task.component';

describe('CodingTaskComponent', () => {
  it('renders empty cleanly when no active coding task is selected', async () => {
    await TestBed.configureTestingModule({
      imports: [CodingTaskComponent],
      providers: [
        {
          provide: CodingStore,
          useValue: {
            activeTask: signal(null),
            selectedChange: signal(null),
            selectedChangePath: signal(null),
            submitting: signal(false),
            error: signal(null),
            selectChange: vi.fn(),
            approveAndRun: vi.fn(),
            rejectTask: vi.fn(),
            cancelTask: vi.fn(),
            applyPatch: vi.fn(),
            rejectPatch: vi.fn(),
            rollbackTask: vi.fn(),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(CodingTaskComponent);
    fixture.detectChanges();
    expect(fixture.componentInstance).toBeTruthy();
  });

  const change = {
    path: 'pricing_calc.py', kind: 'modify', before_sha256: 'a'.repeat(64), after_sha256: 'b'.repeat(64),
    unified_diff: '@@ -1 +1 @@\n-old\n+new\n', added_lines: 1, removed_lines: 1,
  };
  const review = {
    task_id: 't1', workspace_name: 'demo-pricing', goal: 'Fix the divisor', display_name: 'Codex',
    status: 'ready_for_review', target_paths: ['pricing_calc.py'], error_message: null,
    execution_approval: { status: 'CONSUMED', summary: {} },
    apply_approval: { approval_id: 'a1', status: 'PENDING', fingerprint: 'f'.repeat(64) },
    proposed_changes: [change], telemetry: null, summary: null,
    events: [
      { stage: 'running_tests', message: 'running_tests' },
      { stage: 'ready_for_review', message: 'Verified changes are ready.' },
    ],
    verification: {
      passed: false, test_output_excerpt: '',
      checks: [
        { label: 'Leak check', passed: true, detail: 'Clean' },
        { label: 'Tests', passed: false, detail: 'exit_code=1' },
      ],
    },
  };

  async function render(task: object, confirmed = true) {
    const selected = (task as typeof review).proposed_changes[0];
    const store = {
      activeTask: signal<unknown>(task), selectedChange: signal(selected), acting: signal(false),
      streaming: signal(false), applyPatch: vi.fn().mockResolvedValue(undefined), selectChange: vi.fn(),
    };
    const dialog = { open: vi.fn().mockImplementation(() => ({ closed: of(confirmed) })) };
    await TestBed.configureTestingModule({
      imports: [CodingTaskComponent],
      providers: [{ provide: CodingStore, useValue: store }, { provide: UiDialogService, useValue: dialog }],
    }).compileComponents();
    const fixture = TestBed.createComponent(CodingTaskComponent);
    fixture.detectChanges();
    return { el: fixture.nativeElement as HTMLElement, store, dialog };
  }

  it('asks before applying, names the workspace and files, and starts on Cancel', async () => {
    const { el, store, dialog } = await render(review);
    (el.querySelector('#ai-coding-apply-btn') as HTMLButtonElement).click();
    await Promise.resolve();
    const data = dialog.open.mock.calls[0][1].data;
    expect(data.message).toContain('demo-pricing');
    expect(data.items[0]).toContain('pricing_calc.py');
    expect(data.focusCancel).toBe(true);
    expect(store.applyPatch).toHaveBeenCalledExactlyOnceWith('apply');
  });

  it('applies nothing on Cancel and rejects with one click', async () => {
    const { el, store, dialog } = await render(review, false);
    (el.querySelector('#ai-coding-apply-btn') as HTMLButtonElement).click();
    await Promise.resolve();
    expect(store.applyPatch).not.toHaveBeenCalled();
    (el.querySelector('#ai-coding-reject-patch-btn') as HTMLButtonElement).click();
    expect(store.applyPatch).toHaveBeenCalledExactlyOnceWith('reject');
    expect(dialog.open).toHaveBeenCalledTimes(1);
  });

  it('shows failed checks first and each timeline text once', async () => {
    const { el } = await render(review);
    const labels = Array.from(el.querySelectorAll('.ai-check strong')).map((n) => n.textContent);
    expect(labels).toEqual(['Tests', 'Leak check']);
    const steps = Array.from(el.querySelectorAll('.ai-stepper__step')).map((n) => n.textContent?.trim());
    expect(steps[0]).toBe('Tests running');
    expect(steps[1]).toContain('Verified changes are ready.');
    expect(stageLabel('some_new_stage')).toBe('Some new stage');
  });

  it('explains a missing diff after a restart', async () => {
    const { el } = await render({ ...review, proposed_changes: [{ ...change, unified_diff: '' }] });
    expect(el.querySelector('.ai-diff')).toBeNull();
    expect(el.querySelector('.ai-diff-note')?.textContent).toBe(
      'The diff is not kept after a restart. File hashes and results are still available.');
  });

  it('shortens a long goal and keeps the full text in the open task', async () => {
    const goal = 'Correct the discount calculation '.repeat(12).trim();
    expect(goalTitle(goal).length).toBeLessThanOrEqual(120);
    expect(goalTitle(goal).endsWith('…')).toBe(true);
    const { el } = await render({ ...review, goal });
    expect(el.querySelector('.ai-coding-goal')?.textContent).toBe(goal);
  });
});
