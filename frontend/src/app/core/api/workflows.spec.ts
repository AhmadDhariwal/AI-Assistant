import { describe, expect, it } from 'vitest';
import { isChatOnly, waitingRoute, workflowQuery, Workflow, WorkflowStep } from './workflows';

function plan(action: string, status = 'waiting'): Workflow {
  const step: WorkflowStep = { action, status, permission: '', verification: '', result: '', reference: null };
  return {
    id: 'a', conversation_id: 'b', intent: 'test', objective: 'Test',
    steps: [step], status, reason: '', provider: null, model: null, workspace_id: null,
    cost_cap_micro_usd: null, created_at: '', updated_at: '', deadline: '',
  };
}

describe('Workflow handoff policy', () => {
  it('keeps specialist dispatch behind server decisions', () => {
    expect(waitingRoute(plan('code'))).toBe('/coding');
    expect(waitingRoute(plan('research'))).toBe('/research');
    expect(waitingRoute(plan('synthesize'))).toBe('/research');
    expect(waitingRoute(plan('code', 'preview'))).toBeNull();
    expect(waitingRoute(plan('https://example.invalid/'))).toBeNull();
    expect(waitingRoute({ ...plan('code'), status: 'cancelled' })).toBeNull();
  });

  it('does not interpret mixed work as ordinary chat', () => {
    const mixed = plan('chat');
    expect(isChatOnly(mixed)).toBe(true);
    mixed.steps.push(...plan('code').steps);
    expect(isChatOnly(mixed)).toBe(false);
  });

  it('keeps standalone routes unchanged and encodes the plan association', () => {
    expect(workflowQuery()).toBe('');
    expect(workflowQuery('id&approve=true')).toBe('?workflow_id=id%26approve%3Dtrue');
  });
});
