import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Subject } from 'rxjs';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../../core/api/api-client.service';
import { Workflow, WorkflowStep, canContinue, reviewedStep } from '../../../core/api/workflows';
import { ConversationStore } from '../../../core/state/conversation.store';
import { SystemStore } from '../../../core/state/system.store';
import { UiDialogService } from '../../services/ui-dialog.service';
import { WorkflowComponent } from './workflow.component';
import { WorkflowEditorComponent } from '../workflow-editor/workflow-editor.component';

function step(action: string, status = 'pending', depends_on: number[] = []): WorkflowStep {
  return {
    action, status, depends_on, permission: 'Rule', verification: 'Check', result: '', reference: null, purpose: '',
    instruction: `${action} text`, evidence: [], evidence_expires_at: null, settled_micro_usd: 0,
    limits: { max_cost_micro_usd: 0, max_requests: 0, max_credits: 0, timeout_seconds: 15 },
  };
}

function plan(overrides: Partial<Workflow> = {}): Workflow {
  return {
    id: 'plan', conversation_id: 'chat', objective: 'Inspect and fix', intent: 'multi_step', provider: null, model: null,
    workspace_id: null, previous_id: null, status: 'preview', reason: '', created_at: '2026-12-23T09:00:00Z',
    updated_at: '2026-12-23T09:00:00Z', deadline: '2026-12-23T09:20:00Z', cost_cap_micro_usd: 0, revision: 3,
    allowed: ['health', 'tasks', 'retrieve', 'research', 'synthesize', 'code'], candidates: [],
    planning: { state: 'available', detail: '', provider: null, model: null, cap_micro_usd: 0, settled_micro_usd: 0 },
    steps: [step('retrieve'), step('code', 'pending', [0])], ...overrides,
  };
}

const planner = {
  target: 'planning', kind: 'cloud_model', provider: 'deepseek', model: 'deepseek-flash', profile_key: 'flash',
  label: 'DeepSeek', state: 'available', eligible: true, recommended: true, max_cost_micro_usd: 1229,
  input_limit_bytes: 1792, reasons: ['Verified tariff.'],
};

describe('Workflow planning and revision binding', () => {
  let api: { request: ReturnType<typeof vi.fn> };
  let answer: Subject<boolean>;
  let dialog: { open: ReturnType<typeof vi.fn> };
  let current: Workflow;
  const calls = (suffix: string) => api.request.mock.calls.filter(c => String(c[0]).endsWith(suffix));

  beforeEach(() => {
    current = plan();
    answer = new Subject<boolean>();
    dialog = { open: vi.fn().mockReturnValue({ closed: answer }) };
    api = { request: vi.fn().mockImplementation((path: string) => {
      if (path.includes('?conversation_id')) return Promise.resolve([current]);
      if (path.endsWith('/recommendations')) return Promise.resolve([planner]);
      if (path.endsWith('/planning/review')) {
        return Promise.resolve({ provider: 'deepseek', model: 'deepseek-flash', context_digest: 'd'.repeat(64),
          max_reservation_micro_usd: 1229, messages: [{ role: 'user', text: 'Exact prompt' }] });
      }
      return Promise.resolve({ ...current, revision: current.revision + 1 });
    }) };
    TestBed.configureTestingModule({ imports: [WorkflowComponent], providers: [
      provideRouter([]),
      { provide: ApiClientService, useValue: api },
      { provide: UiDialogService, useValue: dialog },
      { provide: SystemStore, useValue: { stopActive: signal(false), mockMode: signal(false), availableModels: signal([]),
        synthesisModels: signal([]), refreshStatus: vi.fn() } },
      { provide: ConversationStore, useValue: { activeId: signal('chat'), busy: signal(false), draft: signal(''),
        mode: signal('auto'), selectedModel: signal(null), setDraft: vi.fn(),
        refreshActive: vi.fn().mockResolvedValue({ revision: 7 }) } },
    ] });
  });

  async function open() {
    const fixture = TestBed.createComponent(WorkflowComponent);
    fixture.componentRef.setInput('scope', 'chat');
    fixture.detectChanges();
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(fixture.componentInstance.selected()?.id).toBe('plan');
      expect(fixture.componentInstance.advice()).toHaveLength(1);
    });
    fixture.detectChanges();
    return fixture;
  }

  it('starts only the revision that was reviewed', async () => {
    const fixture = await open();
    await fixture.componentInstance.act('advance');
    expect(calls('/advance')[0][1]).toEqual({ method: 'POST', body: { revision: 3 } });
  });

  it('never preselects a planner and sends nothing when the review is cancelled', async () => {
    const fixture = await open();
    expect(fixture.componentInstance.planner()).toBe('');
    fixture.componentInstance.planner.set('flash');
    const pending = fixture.componentInstance.propose();
    await vi.waitFor(() => expect(dialog.open).toHaveBeenCalledTimes(1));
    expect(dialog.open.mock.calls[0][1].data.context).toEqual([{ role: 'user', text: 'Exact prompt' }]);
    answer.next(false);
    await pending;
    expect(calls('/planning')).toHaveLength(0);
    expect(fixture.componentInstance.busy()).toBe('');
  });

  it('sends one planning request bound to the reviewed digest', async () => {
    const fixture = await open();
    fixture.componentInstance.planner.set('flash');
    const pending = fixture.componentInstance.propose();
    await fixture.componentInstance.propose();
    await vi.waitFor(() => expect(dialog.open).toHaveBeenCalledTimes(1));
    answer.next(true);
    await pending;
    expect(calls('/planning')).toHaveLength(1);
    expect(calls('/planning')[0][1].body).toEqual({ revision: 3, conversation_revision: 7, profile_key: 'flash',
      confirmed: true, review_digest: 'd'.repeat(64) });
    expect(calls('/advance')).toHaveLength(0);
  });

  it('offers continuation as a new request for unfinished work', async () => {
    current = plan({ status: 'interrupted', planning: null });
    const fixture = TestBed.createComponent(WorkflowComponent);
    fixture.componentRef.setInput('scope', 'chat');
    fixture.detectChanges();
    await vi.waitFor(() => expect(fixture.componentInstance.selected()).not.toBeNull());
    fixture.detectChanges();
    (fixture.nativeElement.querySelector('#ai-plan-continue') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(calls('/workflows')).toHaveLength(1));
    expect(calls('/workflows')[0][1].body).toMatchObject({ previous_id: 'plan', objective: 'Continue the previous task.' });
    expect(canContinue(plan({ status: 'completed' }))).toBe(false);
  });

  it('keeps dependencies valid while steps are added and removed', () => {
    const fixture = TestBed.createComponent(WorkflowEditorComponent);
    fixture.componentRef.setInput('plan', plan());
    fixture.detectChanges();
    const editor = fixture.componentInstance;
    editor.add('research');
    expect(editor.steps().map(s => [s.action, s.depends_on])).toEqual([['retrieve', []], ['research', []], ['code', [0, 1]]]);
    editor.add('synthesize');
    expect(editor.steps().map(s => [s.action, s.depends_on])).toEqual(
      [['retrieve', []], ['research', []], ['synthesize', [0, 1]], ['code', [0, 1, 2]]]);
    editor.remove(0);
    expect(editor.steps().map(s => s.depends_on)).toEqual([[], [0], [0, 1]]);
  });

  it('shows a decision only for the step whose prerequisites are complete', () => {
    expect(reviewedStep(plan())).toBeNull();
    const waiting = plan({ status: 'waiting', steps: [step('retrieve', 'completed'), step('code', 'waiting', [0])] });
    expect(reviewedStep(waiting)?.action).toBe('code');
  });
});
