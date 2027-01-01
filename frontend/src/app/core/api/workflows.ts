import { CitationView, CodingTaskDetail } from './api.models';

export type WorkflowCapability = 'health' | 'tasks' | 'retrieve' | 'research' | 'synthesize' | 'code';

export interface WorkflowLimits {
  max_cost_micro_usd: number;
  max_requests: number;
  max_credits: number;
  timeout_seconds: number;
}

export interface WorkflowEvidence {
  citation_id: string;
  kind: 'workspace' | 'public';
  origin: string;
  url: string | null;
  start_line: number;
  end_line: number;
  content_sha256: string;
  excerpt_sha256: string;
}

export interface WorkflowStep {
  action: string;
  status: string;
  permission: string;
  verification: string;
  result: string;
  reference: string | null;
  depends_on: number[];
  purpose: string;
  instruction: string;
  evidence: WorkflowEvidence[];
  evidence_expires_at: string | null;
  limits: WorkflowLimits;
  settled_micro_usd: number;
}

export interface WorkflowPlanning {
  state: 'available' | 'running' | 'applied' | 'rejected' | 'failed';
  detail: string;
  provider: string | null;
  model: string | null;
  cap_micro_usd: number;
  settled_micro_usd: number;
}

export interface WorkflowCandidate {
  id: string;
  objective: string;
  status: string;
  updated_at: string;
}

export interface Workflow {
  id: string;
  conversation_id: string;
  objective: string;
  intent: string;
  provider: string | null;
  model: string | null;
  workspace_id: string | null;
  previous_id: string | null;
  status: string;
  reason: string;
  steps: WorkflowStep[];
  created_at: string;
  updated_at: string;
  deadline: string;
  cost_cap_micro_usd: number | null;
  revision: number;
  allowed: string[];
  planning: WorkflowPlanning | null;
  candidates: WorkflowCandidate[];
}

export interface WorkflowRecommendation {
  target: 'planning' | 'synthesize' | 'research' | 'code';
  kind: 'cloud_model' | 'local_model' | 'search' | 'specialist' | 'fixture';
  provider: string;
  model: string | null;
  profile_key: string | null;
  label: string;
  state: string;
  eligible: boolean;
  recommended: boolean;
  max_cost_micro_usd: number;
  input_limit_bytes: number | null;
  reasons: string[];
}

/** Reviewed input for the next step, revalidated by the server. It grants nothing. */
export interface WorkflowHandoff {
  workflow_id: string;
  revision: number;
  action: string;
  ready: boolean;
  reason: string;
  query: string;
  origins: string[];
  evidence_id: string | null;
  evidence_expires_at: string | null;
  citations: CitationView[];
  selected_citation_ids: string[];
  question: string;
  profile_key: string | null;
  workspace_id: string | null;
  workspace_name: string | null;
  target_paths: string[];
  goal: string;
  agent_id: string | null;
  agent_name: string | null;
  verification_profile: 'pytest' | 'unittest';
  max_cost_micro_usd: number;
  task: CodingTaskDetail | null;
}

export interface WorkflowEdit {
  revision: number;
  steps: { action: WorkflowCapability; instruction: string; depends_on: number[] }[];
  provider?: string;
  model?: string;
}

export const WORKFLOWS = '/api/v1/workflows';
export const PLANNING_MARKER = '[Workflow planning request]';

const LABELS: Record<string, string> = {
  health: 'Check system health',
  tasks: 'List open tasks',
  changes: 'Explain recorded changes',
  patch: 'Check the proposed patch',
  retrieve: 'Search the workspace',
  research: 'Research public sources',
  synthesize: 'Summarize with citations',
  code: 'Propose and test a code change',
  chat: 'Reply in chat',
  clarify: 'Clarify the request',
  restricted: 'Not permitted',
};

export function stepLabel(action: string): string {
  return LABELS[action] ?? action;
}

export function workflowPath(id: string, action = ''): string {
  return `${WORKFLOWS}/${encodeURIComponent(id)}${action ? '/' + action : ''}`;
}

export function workflowQuery(id?: string): string {
  return id ? '?workflow_id=' + encodeURIComponent(id) : '';
}

/** The step that needs an owner decision. Its prerequisites are complete. */
export function reviewedStep(plan: Workflow): WorkflowStep | null {
  if (plan.status !== 'waiting' && plan.status !== 'running') return null;
  return plan.steps.find(s => (s.status === 'waiting' || s.status === 'running') &&
    ['research', 'synthesize', 'code'].includes(s.action)) ?? null;
}

export function waitingRoute(plan: Workflow): string | null {
  if (plan.status !== 'waiting') return null;
  switch (plan.steps.find(s => s.status === 'waiting')?.action) {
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

export function canContinue(plan: Workflow): boolean {
  return ['failed', 'blocked', 'cancelled', 'interrupted'].includes(plan.status) &&
    plan.steps.some(s => ['retrieve', 'research', 'synthesize', 'code'].includes(s.action));
}
