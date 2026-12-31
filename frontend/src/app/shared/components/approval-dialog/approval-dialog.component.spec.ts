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

  const change = (tool_id: string, reviewed_args: Record<string, unknown>): ApprovalView => ({
    approval_id: 'ap-2', task_id: 't-2', step_id: 's-2', version: 1, tool_id, tool_version: '1', risk: 'R3',
    reviewed_args, fingerprint: 'b'.repeat(64), status: 'PENDING', expires_at: '2026-12-31T12:00:00Z',
  });
  const show = async (approval: ApprovalView) => {
    await TestBed.configureTestingModule({
      imports: [ApprovalDialogComponent],
      providers: [
        { provide: UiDialogRef, useValue: { close: vi.fn() } },
        { provide: UI_DIALOG_DATA, useValue: approval },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ApprovalDialogComponent);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  };

  it('shows the exact places of a move in plain words, as text only', async () => {
    const el = await show(change('computer_move', {
      operation: 'move, never replace', kind: 'folder', item: 'Work/<b>Drafts</b>', becomes: 'Archive/Drafts',
      source: 'C:\\Work\\<b>Drafts</b>', target: 'C:\\Archive\\Drafts', item_identity: '1-2', source_folder_identity: '1-3',
      target_folder_identity: '1-4', bytes: 1234, modified: '2026-12-30T10:00:00+00:00', entries: 7, state: 'c'.repeat(64),
    }));
    const box = el.querySelector('[data-change]')!;
    expect(box.textContent).toContain('move, never replace');
    expect(box.textContent).toContain('C:\\Work\\<b>Drafts</b>');
    expect(box.textContent).toContain('C:\\Archive\\Drafts');
    expect(box.textContent).toContain('7 files and folders inside');
    expect(box.textContent).toContain('1-2');
    expect(box.querySelector('b')).toBeNull();
    // Everything that is bound stays visible too.
    expect(el.querySelector('pre')?.textContent).toContain('"target_folder_identity": "1-4"');
  });

  it.each([
    ['computer_copy', 'copy, never replace'],
    ['computer_undo', 'undo the last move, never replace'],
  ])('shows the places of %s in plain words', async (tool, operation) => {
    const el = await show(change(tool, {
      operation, kind: 'file', source: 'C:\\Archive\\a.pdf', target: 'C:\\Work\\a.pdf', item_identity: '1-2',
      target_folder_identity: '1-4', bytes: 10, modified: '2026-12-30T10:00:00+00:00', entries: 0,
    }));
    const box = el.querySelector('[data-change]')!;
    expect(box.textContent).toContain(operation);
    expect(box.textContent).toContain('C:\\Archive\\a.pdf');
    expect(box.textContent).toContain('C:\\Work\\a.pdf');
  });

  it('shows the person, the full number and the exact text of a message, as text only', async () => {
    const text = 'two  spaces & <b>bold</b> میں';
    const el = await show(change('computer_whatsapp', {
      operation: 'open the chat with this text, never send', person: 'Sara', number: '+447700900123', text,
    }));
    const values = [...el.querySelectorAll('[data-change] .ai-kv__v')].map((item) => item.textContent);
    expect(values).toEqual(['open the chat with this text, never send', 'Sara', '+447700900123', text]);
    expect(el.querySelector('[data-change] b')).toBeNull();
    // Each value finds its own direction, so a text from right to left does not move the number.
    expect([...el.querySelectorAll('[data-change] .ai-kv__v')].every((item) => item.getAttribute('dir') === 'auto')).toBe(true);
    expect(el.querySelector('pre')?.textContent).toContain('"number": "+447700900123"');
  });

  it('shows a new folder without a source, and nothing extra for other tools', async () => {
    const el = await show(change('computer_create_folder', {
      operation: 'create a folder', becomes: 'Work/2027', target: 'C:\\Work\\2027', target_folder_identity: '1-4',
    }));
    const box = el.querySelector('[data-change]')!;
    expect(box.textContent).toContain('C:\\Work\\2027');
    expect(box.textContent).not.toContain('From');
    TestBed.resetTestingModule();
    const other = await show(change('computer_open_address', { url: 'https://a.org/', source: 'x', target: 'y' }));
    expect(other.querySelector('[data-change]')).toBeNull();
  });
});
