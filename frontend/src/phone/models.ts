import type { Change, Review } from './work/approval.component';

export interface Times {
  seconds_left: number;
  idle_seconds_left: number;
  stage?: number;
  chat_write?: boolean;
  chat_create?: boolean;
  chat_cloud?: boolean;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface ConversationSummary {
  id: string;
  title: string;
  state: 'OPEN' | 'ARCHIVED';
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface MessageView {
  id: string;
  sequence: number;
  role: 'user' | 'assistant' | 'status';
  content: string;
  disposition: string;
  provider: string | null;
  model: string | null;
  linked_task_id: string | null;
}

export interface TurnView {
  turn_id: string;
  user_message_id: string | null;
  state: string;
  conversation_revision: number;
  linked_task_id: string | null;
}

export interface ConversationDetail extends ConversationSummary {
  messages: MessageView[];
  active_turn: TurnView | null;
}

export interface TaskSummary {
  task_id: string;
  status: string;
  version: number;
  created_at: string;
  updated_at: string;
  error_code: string | null;
}

export interface StepSummary {
  step_id: string;
  ordinal: number;
  tool_id: string;
  status: string;
  outcome: string | null;
}

export interface TaskDetail extends TaskSummary {
  steps: StepSummary[];
  pending_approval_ids: string[];
  verifier_outcome_code: string | null;
  cancellation_status: string;
  input_question: { question_id: string; text: string } | null;
  usage_micro_usd: number;
}

export interface AuditView {
  sequence: number;
  timestamp: string;
  event_code: string;
  step_id: string | null;
  outcome_code: string | null;
}

export interface CodingTaskSummary {
  task_id: string;
  agent_id: string;
  workspace_name: string;
  goal: string;
  status: string;
  simulated_provider: boolean;
  changed_file_count: number;
  verification_passed: boolean | null;
  settled_micro_usd: number;
  created_at: string;
  updated_at: string;
}

export interface CodingSummaryDetail extends CodingTaskSummary {
  display_name: string;
  verification_profile: string;
  spend_cap_micro_usd: number;
  error_code: string | null;
  /** Only from Stage 5 on: complete, or ``laptop_only``. */
  approval?: Review;
  changes?: Change[];
  laptop_only?: boolean;
}

export interface WorkflowStepView {
  action: string;
  status: string;
  permission: string;
  verification: string;
  settled_micro_usd: number;
  /** Only from Stage 5 on. */
  instruction?: string;
  depends_on?: number[];
  limits?: { max_cost_micro_usd: number };
}

export interface WorkflowView {
  id: string;
  conversation_id: string;
  objective: string;
  intent: string;
  status: string;
  revision: number;
  cost_cap_micro_usd: number | null;
  created_at: string;
  updated_at: string;
  deadline: string;
  steps: WorkflowStepView[];
  /** Only from Stage 5 on. */
  planning?: string | null;
  laptop_only?: boolean;
}

export interface SystemStatusView {
  stop_active: boolean;
  stop_generation: number;
  active_local_executions: number;
  unresolved_local_executions: number;
  queued_tasks: number;
  month_utc: string;
  ceiling_micro_usd: number;
  monthly_budget_micro_usd: number;
  safety_reserve_micro_usd: number;
  settled_micro_usd: number;
  held_micro_usd: number;
  available_micro_usd: number;
  budget_status: string;
}

export interface StopResponse {
  stop_active: boolean;
  stop_generation: number;
  cancellation_requested_count: number;
  active_local_executions: number;
  unresolved_local_executions: number;
}

export interface PhoneModelOption {
  profile_key: string;
  provider: string;
  model: string;
  label: string;
  kind: 'cloud' | 'local' | 'mock';
  max_reservation_micro_usd: number;
  price_expired: boolean;
  price_expires_at: string | null;
}

export interface ExpiredModelOption {
  profile_key: string;
  provider: string;
  model: string;
  expires_at: string;
}

export interface PhoneModelsResponse {
  mock: boolean;
  explicit_selection: boolean;
  models: PhoneModelOption[];
  expired_models: ExpiredModelOption[];
}

export interface ChatConsentReview {
  provider: string;
  model: string;
  conversation_revision: number;
  context_digest: string;
  max_reservation_micro_usd: number;
  messages: { role: string; text: string }[];
}

export interface ChatConsentResponse {
  consent_id: string;
  profile_key: string;
  provider: string;
  model: string;
  conversation_revision: number;
  included_message_count: number;
  context_digest: string;
  expires_at: string;
}

export interface SseEvent {
  id: number | null;
  event: string;
  data: string;
}

export type PhoneTab = 'chats' | 'tasks' | 'coding' | 'workflows' | 'status';
