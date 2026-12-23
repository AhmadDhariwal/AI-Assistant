export interface WorkflowStep {
  action: string;
  status: string;
  permission: string;
  verification: string;
  result: string;
  reference: string | null;
}

export interface Workflow {
  id: string;
  conversation_id: string;
  objective: string;
  intent: string;
  planning_prompt?: string | null;
  provider: string | null;
  model: string | null;
  workspace_id: string | null;
  status: string;
  reason: string;
  steps: WorkflowStep[];
  created_at: string;
  updated_at: string;
  deadline: string;
  cost_cap_micro_usd: number | null;
}

export function workflowQuery(id?: string): string {
  return id ? '?workflow_id=' + encodeURIComponent(id) : '';
}

export function waitingRoute(plan: Workflow): string | null {
  if (plan.status !== 'waiting') return null;
  const step = plan.steps.find(s => s.status === 'waiting');
  switch (step?.action) {
    case 'research':
    case 'synthesize':
      return '/research';
    case 'code':
      return '/coding';
    default:
      return null;
  }
}

export function isChatOnly(plan: Workflow): boolean {
  return plan.steps.length === 1 && plan.steps[0].action === 'chat';
}
