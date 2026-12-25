import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { WorkflowComponent } from './workflow.component';
import { ConversationStore } from '../../../core/state/conversation.store';
import { SystemStore } from '../../../core/state/system.store';
import { ApiClientService } from '../../../core/api/api-client.service';

describe('Workflow chat handoff', () => {
  const chatState = () => ({
    activeId:signal('chat'),mode:signal('auto'),includeHistory:signal(true),
    draft:signal('hello'),selectedModel:signal({profile_key:'cloud',provider:'deepseek',model:'flash'}),
    busy:signal(false),canSend:signal(true),admissionReason:signal(''),
    sendMessage:vi.fn().mockResolvedValue(true),setDraft:vi.fn(),
  });
  let chat: ReturnType<typeof chatState>;
  let api: { request: ReturnType<typeof vi.fn> };
  beforeEach(() => {
    chat = chatState();
    api={request:vi.fn().mockResolvedValue([])};
    TestBed.configureTestingModule({imports:[WorkflowComponent],providers:[
      {provide:ConversationStore,useValue:chat},{provide:SystemStore,useValue:{stopActive:signal(false),mockMode:signal(false)}},
      {provide:ApiClientService,useValue:api},
    ]});
  });

  it('uses shared submission for chat even when the preview requires model selection', async () => {
    const fixture=TestBed.createComponent(WorkflowComponent);
    fixture.componentRef.setInput('scope','chat');
    fixture.detectChanges();
    api.request.mockResolvedValue({id:'plan',status:'clarify',steps:[{action:'chat'}]});
    await fixture.componentInstance.preview();
    expect(chat['sendMessage']).toHaveBeenCalledWith(undefined,false,true);
    expect(chat['setDraft']).not.toHaveBeenCalled();
    expect(fixture.componentInstance.selected()).toBeNull();
  });

  it('does not dispatch a changed preview and cancels its own unused action plan', async () => {
    const fixture=TestBed.createComponent(WorkflowComponent);
    fixture.detectChanges();
    let resolve!: (value: unknown) => void;
    let requestedId = '';
    api.request.mockImplementation((path, options) => {
      if (path === '/api/v1/workflows' && options?.method === 'POST') {
        requestedId=options.body.request_id;
        return new Promise(r=>resolve=r);
      }
      return Promise.resolve({});
    });
    const pending=fixture.componentInstance.preview();
    await fixture.componentInstance.preview();
    chat['mode'].set('action');
    resolve({id:requestedId,status:'preview',steps:[{action:'health'}]});
    await pending;
    expect(chat['sendMessage']).not.toHaveBeenCalled();
    expect(api.request).toHaveBeenCalledWith('/api/v1/workflows/'+requestedId+'/cancel',
      {method:'POST',body:{}});
    expect(api.request.mock.calls.filter(c=>c[0]==='/api/v1/workflows' &&
      c[1]?.method==='POST')).toHaveLength(1);
  });
});
