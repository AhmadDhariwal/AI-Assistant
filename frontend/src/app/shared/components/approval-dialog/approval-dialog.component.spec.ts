import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { ApprovalView } from '../../../core/api/api.models';
import { UI_DIALOG_DATA, UiDialogRef } from '../../services/ui-dialog.service';
import { ApprovalDialogComponent } from './approval-dialog.component';

describe('ApprovalDialogComponent', () => {
  it('renders tool ID, fingerprint, and approve/reject actions', async () => {
    const close = vi.fn();
    const approval: ApprovalView = {
      approval_id: 'ap-1',
      task_id: 't-1',
      step_id: 's-1',
      version: 1,
      tool_id: 'workspace.read',
      tool_version: '1.0',
      risk: 'R3',
      reviewed_args: { path: 'README.md' },
      fingerprint: 'a'.repeat(64),
      status: 'PENDING',
      expires_at: '2026-12-24T12:00:00Z',
    };

    await TestBed.configureTestingModule({
      imports: [ApprovalDialogComponent],
      providers: [
        { provide: UiDialogRef, useValue: { close } },
        { provide: UI_DIALOG_DATA, useValue: approval },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ApprovalDialogComponent);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[role="dialog"]')).not.toBeNull();
    expect(el.textContent).toContain('workspace.read v1.0');
    expect(el.textContent).toContain('a'.repeat(64));

    const approveBtn = el.querySelector('footer .ai-btn--primary') as HTMLButtonElement;
    approveBtn.click();
    expect(close).toHaveBeenCalledWith({ decision: 'approve', reason: '' });
  });
});
