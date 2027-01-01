import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../api/api-client.service';
import { SystemStatus } from '../api/api.models';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { TurnStreamService } from '../streaming/turn-stream.service';
import { ConversationStore } from './conversation.store';
import { SystemStore } from './system.store';

function makeLiveStatus(overrides: Partial<SystemStatus> = {}): SystemStatus {
  return {
    stop_active: false,
    stop_generation: 0,
    active_local_executions: 0,
    unresolved_local_executions: 0,
    queued_tasks: 0,
    month_utc: '2026-12',
    ceiling_micro_usd: 27_000_000,
    monthly_budget_micro_usd: 30_000_000,
    safety_reserve_micro_usd: 3_000_000,
    settled_micro_usd: 1570,
    held_micro_usd: 0,
    available_micro_usd: 26_998_430,
    budget_status: 'ok',
    configured_providers: { mock: false, deepseek: true },
    live_chat_enabled: true,
    live_chat_profiles: [
      {
        profile_key: 'deepseek-flash',
        provider: 'deepseek',
        model: 'deepseek-chat',
        label: 'DeepSeek Flash',
        input_tokens: 8000,
        output_tokens: 2048,
        max_reservation_micro_usd: 250_000,
      },
    ],
    local_chat_enabled: false,
    local_chat_profiles: [],
    local_models: [],
    local_service: 'not_checked',
    explicit_model_selection: true,
    local_provider_requested: false,
    cloud_provider_requested: true,
    inference_busy: false,
    provider_capabilities: [],
    workspace_retrieval_enabled: true,
    public_research_configured: true,
    tavily_account: null,
    ...overrides,
  };
}

describe('ConversationStore consent & stop gating', () => {
  let store: ConversationStore;
  let system: SystemStore;
  let apiMock: Partial<ApiClientService>;

  beforeEach(() => {
    apiMock = {
      getSystemStatus: vi.fn().mockResolvedValue(makeLiveStatus()),
      emergencyStop: vi.fn().mockResolvedValue({
        stop_active: true,
        stop_generation: 1,
        cancellation_requested_count: 0,
        active_local_executions: 0,
        unresolved_local_executions: 0,
      }),
    };
    TestBed.configureTestingModule({
      providers: [{ provide: ApiClientService, useValue: apiMock }],
    });
    system = TestBed.inject(SystemStore);
    store = TestBed.inject(ConversationStore);
  });

  it('allows review before authorization, including after draft and context changes', async () => {
    await system.refreshStatus();
    store.setSelectedProfileKey('deepseek-flash');
    store.setDraft('Hello synthetic world');

    expect(store.requiresCloudConsent()).toBe(true);
    expect(store.canSend()).toBe(true);

    expect(store.canSend()).toBe(true);

    // Edits remain reviewable and do not confer authorization
    store.setDraft('Hello edited world');
    expect(store.canSend()).toBe(true);

    store.setIncludeHistory(false);
  });

  it('blocks send when Emergency Stop is active', async () => {
    await system.refreshStatus();
    store.setSelectedProfileKey('deepseek-flash');
    store.setDraft('Test');
    expect(store.canSend()).toBe(true);

    (apiMock.getSystemStatus as ReturnType<typeof vi.fn>).mockResolvedValueOnce(
      makeLiveStatus({ stop_active: true, stop_generation: 1 }),
    );
    await system.activateEmergencyStop();
    expect(system.stopActive()).toBe(true);
    expect(store.canSend()).toBe(false);
  });

  it('awaits an in-flight createConversation inside ensureActiveConversation', async () => {
    const summary = {
      id: 'c-inflight-1',
      title: '',
      state: 'OPEN' as const,
      revision: 1,
      created_at: '2026-12-23T09:00:00Z',
      updated_at: '2026-12-23T09:00:00Z',
    };
    const detail = {
      ...summary,
      messages: [],
      active_turn: null,
    };
    let resolveCreate!: (value: typeof summary) => void;
    const createPromise = new Promise<typeof summary>((resolve) => {
      resolveCreate = resolve;
    });
    apiMock.createConversation = vi.fn().mockReturnValue(createPromise);
    apiMock.getConversation = vi.fn().mockResolvedValue(detail);
    apiMock.listConversations = vi.fn().mockResolvedValue({
      items: [summary],
      total: 1,
      limit: 50,
      offset: 0,
    });

    const firstCreate = store.createConversation('');
    const ensured = store.ensureActiveConversation();
    resolveCreate(summary);

    const [createdResult, ensuredResult] = await Promise.all([firstCreate, ensured]);
    expect(createdResult?.id).toBe('c-inflight-1');
    expect(ensuredResult?.id).toBe('c-inflight-1');
    expect(apiMock.createConversation).toHaveBeenCalledTimes(1);
  });
});

describe('Review & Send transaction', () => {
  let store: ConversationStore;
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let dialog: { open: ReturnType<typeof vi.fn> };
  let answer: import('rxjs').Subject<boolean>;
  const detail = {id:'chat-1', revision:1, title:'', state:'OPEN', messages:[], active_turn:null};
  beforeEach(async () => {
    const { Subject } = await import('rxjs');
    answer = new Subject<boolean>();
    dialog = {open:vi.fn().mockReturnValue({closed:answer})};
    api = {
      getSystemStatus:vi.fn().mockResolvedValue(makeLiveStatus()),
      getConversation:vi.fn().mockResolvedValue(detail),
      listConversations:vi.fn().mockResolvedValue({items:[],total:0}),
      request:vi.fn().mockResolvedValue({provider:'deepseek',model:'deepseek-flash',
        context_digest:'a'.repeat(64),max_reservation_micro_usd:1229,messages:[{role:'user',text:'hello'}]}),
      requestChatConsent:vi.fn().mockResolvedValue({consent_id:'consent',context_digest:'a'.repeat(64)}),
      sendMessage:vi.fn().mockResolvedValue({turn_id:'turn',state:'COMPLETED'}),
    };
    TestBed.configureTestingModule({providers:[
      {provide:ApiClientService,useValue:api}, {provide:UiDialogService,useValue:dialog}
    ]});
    store=TestBed.inject(ConversationStore);
    await TestBed.inject(SystemStore).refreshStatus();
    await store.selectConversation('chat-1');
    store.setSelectedProfileKey('deepseek-flash');
    store.setDraft('hello');
  });

  it('reviews exact context and reservation then dispatches once despite repeated sends', async () => {
    const pending=store.sendMessage();
    await vi.waitFor(()=>expect(dialog.open).toHaveBeenCalledTimes(1));
    expect(await store.sendMessage()).toBe(false);
    expect(api['requestChatConsent']).not.toHaveBeenCalled();
    expect(api['sendMessage']).not.toHaveBeenCalled();
    expect(dialog.open.mock.calls[0][1].data.context).toEqual([{role:'user',text:'hello'}]);
    answer.next(true);
    expect(await pending).toBe(true);
    expect(api['sendMessage']).toHaveBeenCalledTimes(1);
    expect(api['requestChatConsent'].mock.calls[0][1].review_digest).toBe('a'.repeat(64));
  });

  it('cancel preserves the draft and never grants consent', async () => {
    const pending=store.sendMessage();
    await vi.waitFor(()=>expect(dialog.open).toHaveBeenCalled());
    answer.next(false);
    expect(await pending).toBe(false);
    expect(store.draft()).toBe('hello');
    expect(api['requestChatConsent']).not.toHaveBeenCalled();
    expect(api['sendMessage']).not.toHaveBeenCalled();
  });

  it.each(['draft','mode','history','model','revision'])('rejects confirmation after %s changes', async field => {
    const pending=store.sendMessage();
    await vi.waitFor(()=>expect(dialog.open).toHaveBeenCalled());
    if(field==='draft') store.setDraft('changed');
    if(field==='mode') store.setMode('action');
    if(field==='history') store.setIncludeHistory(false);
    if(field==='model') store.setSelectedProfileKey('missing');
    if(field==='revision') {
      api['getConversation'].mockResolvedValue({...detail,revision:2});
      await store.refreshActive();
    }
    answer.next(true);
    expect(await pending).toBe(false);
    expect(api['requestChatConsent']).not.toHaveBeenCalled();
    expect(api['sendMessage']).not.toHaveBeenCalled();
  });

  it('explains blocked states without discarding the draft', async () => {
    store.setSelectedProfileKey('');
    expect(store.admissionReason()).toBe('Choose a model.');
    store.setSelectedProfileKey('missing');
    store.syncDefaultModel();
    expect(store.admissionReason()).toContain('unavailable');
    store.setSelectedProfileKey('deepseek-flash');
    store.setDraft('x'.repeat(4001));
    expect(store.admissionReason()).toContain('Input limit');
    store.setDraft('hello');
    api['getConversation'].mockResolvedValue({...detail,active_turn:{turn_id:'active'}});
    await store.refreshActive();
    expect(store.admissionReason()).toContain('still generating');
    expect(store.draft()).toBe('hello');
    api['getConversation'].mockResolvedValue(detail);
    await store.refreshActive();
    api['getSystemStatus'].mockResolvedValue(makeLiveStatus({available_micro_usd:0,budget_status:'exhausted'}));
    const system=TestBed.inject(SystemStore);
    await system.refreshStatus();
    expect(store.admissionReason()).toContain('Budget unavailable');
    system.setConnection('unpaired');
    expect(store.admissionReason()).toContain('Authentication expired');
    expect(api['sendMessage']).not.toHaveBeenCalled();
  });

  it('offline deterministic commands skip cloud review', async () => {
    store.setDraft('/task system_health');
    expect(await store.sendMessage()).toBe(true);
    expect(dialog.open).not.toHaveBeenCalled();
    expect(api['requestChatConsent']).not.toHaveBeenCalled();
    expect(api['sendMessage'].mock.calls[0][1].provider_profile).toBeUndefined();
  });

  it('never puts recognised text into the message box or sends a recording with it', async () => {
    const preview = {lease_id:'lease-1',phase:'preview',quiesced:false,preview:'/task system_health'};
    api['getVoiceAvailability'] = vi.fn().mockResolvedValue({input_enabled:true,playback_enabled:false});
    api['startVoiceCapture'] = vi.fn().mockResolvedValue(preview);
    api['getVoiceStatus'] = vi.fn().mockResolvedValue(preview);
    await TestBed.inject(SystemStore).refreshVoice();
    store.setDraft('');
    await store.startVoice();
    expect(store.voiceLease()?.phase).toBe('preview');
    expect(store.draft()).toBe('');

    store.setDraft('/task system_health');
    expect(await store.sendMessage()).toBe(true);
    expect(api['sendMessage']).toHaveBeenCalledTimes(1);
    expect(api['sendMessage'].mock.calls[0]).toHaveLength(3);
    // Typed text leaves the recording alone; it is not used up as spoken text.
    expect(store.voiceLease()?.lease_id).toBe('lease-1');
    store.leaveVoice(false);
  });

  describe('saved reply and live stream', () => {
    const active = {turn_id:'turn',events_path:'/events'};
    const reply = {id:'m2',sequence:2,role:'assistant',content:'Hi',disposition:'complete'};
    type Handlers = Parameters<TurnStreamService['subscribe']>[1];
    let subscribe: ReturnType<typeof vi.spyOn>;
    let handlers: () => Handlers;

    beforeEach(() => {
      const stream = TestBed.inject(TurnStreamService);
      subscribe = vi.spyOn(stream,'subscribe').mockReturnValue(undefined as never);
      handlers = () => subscribe.mock.calls[0][1] as Handlers;
      api['sendMessage'].mockResolvedValue({turn_id:'turn',state:'RUNNING',events_path:'/events'});
    });

    const send = async () => {
      const pending = store.sendMessage();
      await vi.waitFor(() => expect(dialog.open).toHaveBeenCalled());
      answer.next(true);
      return pending;
    };

    it('does not replay the stream of a reply that is already saved', async () => {
      const pending = store.sendMessage();
      await vi.waitFor(() => expect(dialog.open).toHaveBeenCalled());
      api['getConversation'].mockResolvedValue({...detail,revision:3,messages:[reply]});
      answer.next(true);
      expect(await pending).toBe(true);
      expect(subscribe).not.toHaveBeenCalled();
      expect(store.statusMessage()).toBe('Response complete.');
      expect(store.busy()).toBe(false);
    });

    it('reads the failure status of a turn that ended without a reply', async () => {
      const pending = store.sendMessage();
      await vi.waitFor(() => expect(dialog.open).toHaveBeenCalled());
      api['getConversation'].mockResolvedValue({...detail,revision:4,messages:[{...reply,role:'user'}]});
      answer.next(true);
      await pending;
      expect(subscribe).toHaveBeenCalledTimes(1);
      expect(store.statusMessage()).not.toBe('Response complete.');
    });

    it('swaps streamed text for the saved reply in one state change', async () => {
      const pending = store.sendMessage();
      await vi.waitFor(() => expect(dialog.open).toHaveBeenCalled());
      api['getConversation'].mockResolvedValue({...detail,revision:2,active_turn:active});
      answer.next(true);
      await pending;
      handlers().onFrame({event:'text_delta',data:{text:'Hi'}} as never);
      expect(store.streamingText()).toBe('Hi');

      let finish!: (value: unknown) => void;
      api['getConversation'].mockReturnValue(new Promise(resolve => finish = resolve));
      handlers().onComplete?.(true, true);
      // Until the saved reply arrives, the streamed text stays visible.
      expect(store.streamingText()).toBe('Hi');
      finish({...detail,revision:3,messages:[reply]});
      await vi.waitFor(() => expect(store.detail()?.messages).toHaveLength(1));
      expect(store.streamingText()).toBe('');
      handlers().onFrame({event:'text_delta',data:{text:' again'}} as never);
      expect(store.streamingText()).toBe('');
    });

    it('ignores an older conversation response that arrives late', async () => {
      await send();
      let late!: (value: unknown) => void;
      api['getConversation'].mockReturnValueOnce(new Promise(resolve => late = resolve));
      const older = store.refreshActive();
      api['getConversation'].mockResolvedValue({...detail,revision:3,messages:[reply]});
      await store.refreshActive();
      late({...detail,revision:2,active_turn:active});
      await older;
      expect(store.detail()?.revision).toBe(3);
      expect(store.busy()).toBe(false);
    });
  });
});
