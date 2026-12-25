import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { Workflow } from '../../../core/api/workflows';
import { SystemStore } from '../../../core/state/system.store';
import { WorkflowEditorComponent } from './workflow-editor.component';

const SAMPLE_PLAN: Workflow = {
  id: 'wf-1',
  conversation_id: 'c-1',
  objective: 'Inspect docs and research improvements',
  intent: 'plan',
  provider: null,
  model: null,
  workspace_id: null,
  previous_id: null,
  status: 'preview',
  reason: '',
  steps: [
    {
      action: 'retrieve',
      status: 'pending',
      permission: 'local',
      verification: 'Verify hashes',
      result: '',
      reference: null,
      depends_on: [],
      purpose: 'Read docs',
      instruction: 'Find auth documentation',
      evidence: [],
      evidence_expires_at: null,
      limits: { max_cost_micro_usd: 0, max_requests: 1, max_credits: 0, timeout_seconds: 15 },
      settled_micro_usd: 0,
    },
  ],
  created_at: '2026-12-24T10:00:00Z',
  updated_at: '2026-12-24T10:00:00Z',
  deadline: '2026-12-24T11:00:00Z',
  cost_cap_micro_usd: 1229,
  revision: 1,
  allowed: ['retrieve', 'research', 'synthesize'],
  planning: null,
  candidates: [],
};

describe('WorkflowEditorComponent', () => {
  it('renders step instructions and supports adding and removing steps', async () => {
    await TestBed.configureTestingModule({
      imports: [WorkflowEditorComponent],
      providers: [
        { provide: SystemStore, useValue: { availableModels: signal([]) } },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(WorkflowEditorComponent);
    fixture.componentRef.setInput('plan', SAMPLE_PLAN);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('textarea').length).toBe(1);
    expect((el.querySelector('textarea') as HTMLTextAreaElement).value).toBe('Find auth documentation');

    fixture.componentInstance.add('research');
    fixture.detectChanges();
    expect(fixture.componentInstance.steps().length).toBe(2);

    fixture.componentInstance.remove(1);
    fixture.detectChanges();
    expect(fixture.componentInstance.steps().length).toBe(1);
  });
});
