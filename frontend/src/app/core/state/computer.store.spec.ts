import { TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { ApiClientService } from '../api/api-client.service';
import { ApiError } from '../api/api.models';
import { ComputerStore } from './computer.store';
import { TasksStore } from './tasks.store';

const reply = (state: string, extra = {}) => ({ state, text: 'Text', code: '', task_id: null, approval_id: null, ...extra });

describe('ComputerStore', () => {
  const request = vi.fn();
  const listApprovals = vi.fn();
  const decideApproval = vi.fn();
  const closed = new Subject<unknown>();
  const open = vi.fn(() => ({ closed }));
  let store: ComputerStore;

  beforeEach(() => {
    vi.useFakeTimers();
    for (const mock of [request, listApprovals, decideApproval, open]) mock.mockClear();
    request.mockReset();
    TestBed.configureTestingModule({
      providers: [
        { provide: ApiClientService, useValue: { request, listApprovals } },
        { provide: TasksStore, useValue: { decideApproval } },
        { provide: UiDialogService, useValue: { open } },
      ],
    });
    store = TestBed.inject(ComputerStore);
  });
  afterEach(() => vi.useRealTimers());

  it('is off without a clear answer', async () => {
    for (const answer of [null, [], {}, { available: false, open: true, power: true, sites: [] }, { available: true, sites: [] }]) {
      request.mockResolvedValueOnce(answer);
      await store.load();
      expect(store.on()).toBe(false);
    }
    request.mockRejectedValueOnce(new Error('offline'));
    await store.load();
    expect(store.on()).toBe(false);
    request.mockResolvedValueOnce({ available: true, open: true, power: false, sites: [] });
    await store.load();
    expect(store.on()).toBe(true);
  });

  it('is on with only the switch for changes, and saves that switch', async () => {
    const settings = { available: true, damaged: false, revision: 1, open: false, power: false, change: true, sites: [], programs: [], folders: [] };
    request.mockResolvedValue(settings);
    await store.load();
    expect(store.on()).toBe(true);
    await store.save(settings);
    expect(request.mock.calls[1][1].body.change).toBe(true);
  });

  it('is on with only the switch for WhatsApp, and saves the people', async () => {
    const people = [{ name: 'Sara', number: '+447700900123' }];
    const saved = { available: true, damaged: false, revision: 1, open: false, power: false, whatsapp: true, sites: [], programs: [], folders: [], people };
    request.mockResolvedValue(saved);
    await store.load();
    expect(store.on()).toBe(true);
    await store.save(store.settings()!);
    expect(request.mock.calls[1][1].body).toMatchObject({ whatsapp: true, people });
  });

  it('gives ordinary text back to the chat', async () => {
    request.mockResolvedValueOnce(reply('not_a_command'));
    expect(await store.ask('c', 'hello')).toBe(false);
    expect(store.line()).toBeNull();
  });

  it('follows one action to its result', async () => {
    request.mockResolvedValueOnce(reply('working', { task_id: 't' })).mockResolvedValueOnce(reply('done', { task_id: 't', text: 'The laptop was locked.' }));
    expect(await store.ask('c', 'lock the laptop')).toBe(true);
    await vi.advanceTimersByTimeAsync(500);
    expect(store.line()?.text).toBe('The laptop was locked.');
    await vi.advanceTimersByTimeAsync(5000);
    expect(request).toHaveBeenCalledTimes(2);
  });

  it('never lets a model have the words if Studio did not answer, and repeats the same request', async () => {
    request.mockRejectedValueOnce(new TypeError('network')).mockResolvedValueOnce(reply('done', { task_id: 't' }));
    expect(await store.ask('c', 'open youtube')).toBe(true);
    expect(store.line()?.state).toBe('unclear');
    await store.ask('c', 'open youtube');
    const keys = request.mock.calls.map(([, options]) => options.headers['Idempotency-Key']);
    expect(keys[0]).toBe(keys[1]);
    request.mockRejectedValueOnce(new ApiError('Please retry later.', 429));
    expect(await store.ask('c', 'open google')).toBe(true);
    expect(store.line()?.text).toContain('Nothing was done.');
    expect(request.mock.calls[2][1].headers['Idempotency-Key']).not.toBe(keys[0]);
  });

  it('does not call a server error or a refused second try "nothing was done"', async () => {
    request.mockRejectedValueOnce(new ApiError('Internal error.', 500));
    await store.ask('c', 'lock the laptop');
    expect(store.line()?.state).toBe('unclear');
    expect(store.unanswered('lock the laptop')).toBe(true);
    expect(store.unanswered('open youtube')).toBe(false);
    request.mockRejectedValueOnce(new ApiError('Please retry later.', 429));
    await store.ask('c', 'lock the laptop');
    expect(store.line()?.state).toBe('unclear');
    request.mockResolvedValueOnce(reply('done', { task_id: 't' }));
    await store.ask('c', 'lock the laptop');
    expect(new Set(request.mock.calls.map(([, options]) => options.headers['Idempotency-Key'])).size).toBe(1);
    expect(store.unanswered('lock the laptop')).toBe(false);
  });

  it('takes the same words for a new request after the box was emptied', async () => {
    request.mockRejectedValueOnce(new TypeError('network')).mockResolvedValueOnce(reply('done', { task_id: 't' }));
    await store.ask('c', 'lock the laptop');
    store.startAfresh();
    expect(store.unanswered('lock the laptop')).toBe(false);
    await store.ask('c', 'lock the laptop');
    const keys = request.mock.calls.map(([, options]) => options.headers['Idempotency-Key']);
    expect(keys[0]).not.toBe(keys[1]);
  });

  it('never shows an old result for a line that was sent again much later', async () => {
    request.mockRejectedValueOnce(new TypeError('network'));
    await store.ask('c', 'lock the laptop');
    vi.advanceTimersByTime(121_000);
    expect(await store.ask('c', 'lock the laptop')).toBe(true);
    expect(request).toHaveBeenCalledTimes(1);
    expect(store.line()?.state).toBe('unclear');
    expect(store.line()?.text).toContain('nothing was sent now');
  });

  it('uses the existing approval view, once, and sends only the owner\'s decision', async () => {
    const approval = { approval_id: 'a', task_id: 't' };
    listApprovals.mockResolvedValue({ items: [approval] });
    request.mockResolvedValue(reply('approval', { task_id: 't', approval_id: 'a' }));
    await store.ask('c', 'put the laptop to sleep');
    await vi.advanceTimersByTimeAsync(2000);
    expect(open).toHaveBeenCalledTimes(1);
    expect(decideApproval).not.toHaveBeenCalled();
    closed.next({ decision: 'approve', reason: '' });
    expect(decideApproval).toHaveBeenCalledWith(approval, 'approve', '');
  });

  it('does not send twice while the first is on its way', async () => {
    let answer!: (value: unknown) => void;
    request.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const first = store.ask('c', 'lock the laptop');
    expect(await store.ask('c', 'lock the laptop')).toBe(true);
    answer(reply('done', { task_id: 't' }));
    await first;
    expect(request).toHaveBeenCalledTimes(1);
  });
});
