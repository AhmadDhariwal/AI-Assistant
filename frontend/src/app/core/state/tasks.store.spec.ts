import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../api/api-client.service';
import { ApprovalView } from '../api/api.models';
import { TasksStore } from './tasks.store';

describe('TasksStore single-use approvals', () => {
  let store: TasksStore;
  let decideSpy: ReturnType<typeof vi.fn>;

  const sampleApproval: ApprovalView = {
    approval_id: 'apr-123',
    task_id: 'task-1',
    step_id: 'step-1',
    version: 3,
    tool_id: 'system_health',
    tool_version: '1',
    risk: 'R2',
    reviewed_args: { check: true },
    fingerprint: 'f'.repeat(64),
    status: 'PENDING',
    expires_at: '2026-12-22T00:00:00Z',
  };

  beforeEach(() => {
    decideSpy = vi.fn().mockResolvedValue({ ...sampleApproval, status: 'APPROVED' });
    TestBed.configureTestingModule({
      providers: [
        {
          provide: ApiClientService,
          useValue: {
            decideApproval: decideSpy,
            listApprovals: vi.fn().mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 }),
          },
        },
      ],
    });
    store = TestBed.inject(TasksStore);
  });

  it('submits exact fingerprint and expected_version on approval decision', async () => {
    const ok = await store.decideApproval(sampleApproval, 'approve', 'Verified safe');
    expect(ok).toBe(true);
    expect(decideSpy).toHaveBeenCalledWith('apr-123', {
      decision: 'approve',
      fingerprint: 'f'.repeat(64),
      expected_version: 3,
      reason: 'Verified safe',
    });
  });
});
