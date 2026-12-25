import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { ApiClientService } from '../api/api-client.service';
import { ApiError, ConversationSummary } from '../api/api.models';
import { ConversationStore } from './conversation.store';
import { ToastStore } from './toast.store';

const chat = (n: number): ConversationSummary => ({
  id: `c${n}`, title: `Chat ${n}`, state: 'OPEN', revision: n, created_at: '', updated_at: '',
});
const gone = () => new ApiError('This chat was deleted. Choose or start another chat.', 404, 'CONVERSATION_DELETED');

describe('ConversationStore deletion and paging', () => {
  let saved: ConversationSummary[];
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let answer: boolean | undefined;
  let dialog: { open: ReturnType<typeof vi.fn> };
  let store: ConversationStore;
  let toasts: ToastStore;

  const messages = () => toasts.items().map((t) => t.message);

  beforeEach(() => {
    saved = [1, 2, 3].map(chat);
    answer = true;
    dialog = { open: vi.fn().mockImplementation(() => ({ closed: of(answer) })) };
    api = {
      listConversations: vi.fn().mockImplementation(async (limit: number, offset: number) => ({
        items: saved.slice(offset, offset + limit), total: saved.length, limit, offset,
      })),
      getConversation: vi.fn().mockImplementation(async (id: string) => {
        const found = saved.find((c) => c.id === id);
        if (!found) throw gone();
        return { ...found, messages: [], active_turn: null };
      }),
      reviewConversationDeletion: vi.fn().mockImplementation(async (id: string) => ({
        approval_id: 'approval', conversation_id: id, title: 'Reviewed title', revision: 7, expires_at: '',
      })),
      deleteConversation: vi.fn().mockImplementation(async (id: string) => {
        saved = saved.filter((c) => c.id !== id);
      }),
    };
    TestBed.configureTestingModule({
      providers: [
        { provide: ApiClientService, useValue: api },
        { provide: UiDialogService, useValue: dialog },
      ],
    });
    store = TestBed.inject(ConversationStore);
    toasts = TestBed.inject(ToastStore);
  });

  it('names the chat, says what stays, starts on Cancel and binds the reviewed revision', async () => {
    await store.loadConversations();
    await store.selectConversation('c2');
    expect(await store.deleteConversation('c2')).toBe(true);

    const data = dialog.open.mock.calls[0][1].data;
    expect(data.message).toContain('“Reviewed title”');
    expect(data.message).toContain('permanently removed');
    for (const kept of ['Costs', 'audit records', 'coding task history', 'existing backups']) {
      expect(data.note).toContain(kept);
    }
    expect(data).toMatchObject({ danger: true, focusCancel: true });
    expect(api['deleteConversation']).toHaveBeenCalledWith('c2', { approval_id: 'approval', expected_revision: 7 });
    expect(store.conversations().map((c) => c.id)).toEqual(['c1', 'c3']);
    expect(store.activeId()).toBe('c3');
  });

  it('deletes nothing when the owner cancels', async () => {
    answer = false;
    await store.loadConversations();
    await store.selectConversation('c2');
    expect(await store.deleteConversation('c2')).toBe(false);
    expect(api['deleteConversation']).not.toHaveBeenCalled();
    expect(store.activeId()).toBe('c2');
    expect(messages()).toEqual([]);
  });

  it('selects the previous chat after the last one, keeps another open chat, and ends empty', async () => {
    await store.loadConversations();
    await store.selectConversation('c3');
    await store.deleteConversation('c3');
    expect(store.activeId()).toBe('c2');
    await store.deleteConversation('c1');
    expect(store.activeId()).toBe('c2');
    await store.deleteConversation('c2');
    expect(store.activeId()).toBeNull();
    expect(store.detail()).toBeNull();
    expect(store.conversations()).toEqual([]);
  });

  it('shows why a busy or changed chat was not deleted', async () => {
    await store.loadConversations();
    await store.selectConversation('c1');
    api['reviewConversationDeletion'].mockRejectedValueOnce(
      new ApiError('This chat is still generating a reply.', 409, 'CHAT_BUSY'));
    expect(await store.deleteConversation('c1')).toBe(false);
    expect(dialog.open).not.toHaveBeenCalled();
    expect(messages()).toContain('This chat is still generating a reply.');

    api['deleteConversation'].mockRejectedValueOnce(
      new ApiError('This chat changed after you reviewed it. Review it again.', 409, 'STALE_VERSION'));
    expect(await store.deleteConversation('c1')).toBe(false);
    expect(messages()).toContain('This chat changed after you reviewed it. Review it again.');
    expect(store.activeId()).toBe('c1');
    expect(store.deleting()).toBe(false);
  });

  it('explains a chat deleted in another tab and moves on', async () => {
    await store.loadConversations();
    await store.selectConversation('c1');
    saved = saved.filter((c) => c.id !== 'c2');
    await store.selectConversation('c2');
    expect(store.activeId()).toBe('c3');
    expect(store.conversations().map((c) => c.id)).toEqual(['c1', 'c3']);
    expect(toasts.items().map((t) => t.level)).toEqual(['info']);
    expect(messages()[0]).toContain('deleted in another tab');
  });

  it('reaches chats after the first page and keeps them on refresh', async () => {
    saved = Array.from({ length: 120 }, (_, i) => chat(i));
    await store.loadConversations();
    expect(store.conversations().length).toBe(50);
    expect(store.remaining()).toBe(70);
    await store.loadMoreConversations();
    expect(store.conversations().length).toBe(100);
    await store.loadConversations();
    expect(store.conversations().length).toBe(100);
    await store.loadMoreConversations();
    expect(store.conversations().length).toBe(120);
    expect(store.hasMore()).toBe(false);
    expect(new Set(store.conversations().map((c) => c.id)).size).toBe(120);
  });
});
