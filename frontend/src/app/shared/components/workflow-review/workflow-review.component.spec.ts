import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../../core/api/api-client.service';
import { Workflow } from '../../../core/api/workflows';
import { CodingStore } from '../../../core/state/coding.store';
import { ConversationStore } from '../../../core/state/conversation.store';
import { ResearchStore } from '../../../core/state/research.store';
import { SystemStore } from '../../../core/state/system.store';
import { WorkflowReviewComponent } from './workflow-review.component';

const PREVIEW_PLAN: Workflow = {
  id: 'wf-2',
  conversation_id: 'c-1',
  objective: 'Review plan',
  intent: 'plan',
  provider: null,
  model: null,
  workspace_id: null,
  previous_id: null,
  status: 'preview',
  reason: '',
  steps: [],
  created_at: '2026-12-24T10:00:00Z',
  updated_at: '2026-12-24T10:00:00Z',
  deadline: '2026-12-24T11:00:00Z',
  cost_cap_micro_usd: 1229,
  revision: 1,
  allowed: [],
  planning: null,
  candidates: [],
};

describe('WorkflowReviewComponent', () => {
  it('creates cleanly without dispatching live requests while in preview state', async () => {
    const request = vi.fn();
    await TestBed.configureTestingModule({
      imports: [WorkflowReviewComponent],
      providers: [
        { provide: ApiClientService, useValue: { request } },
        { provide: SystemStore, useValue: { stopActive: signal(false) } },
        {
          provide: ResearchStore,
          useValue: {
            runningResearch: signal(false),
            runningSynthesis: signal(false),
            tavilyEligible: signal(false),
            lastError: signal(null),
            useHandoff: vi.fn(),
            verifyTavily: vi.fn(),
            setResearchConsent: vi.fn(),
            setSynthesisConsent: vi.fn(),
            runPublicResearch: vi.fn(),
            runGroundedSynthesis: vi.fn(),
          },
        },
        {
          provide: CodingStore,
          useValue: {
            activeTask: signal(null),
            submitting: signal(false),
            error: signal(null),
            selectTask: vi.fn(),
            createTask: vi.fn(),
          },
        },
        {
          provide: ConversationStore,
          useValue: { refreshActive: vi.fn(), stopActiveTurn: vi.fn() },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(WorkflowReviewComponent);
    fixture.componentRef.setInput('plan', PREVIEW_PLAN);
    fixture.detectChanges();

    expect(fixture.componentInstance).toBeTruthy();
    expect(request).not.toHaveBeenCalled();
  });
});
