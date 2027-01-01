import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { signal } from '@angular/core';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { ComputerStore } from '../../core/state/computer.store';
import { ConversationStore } from '../../core/state/conversation.store';
import { ChatComponent } from './chat.component';

describe('ChatComponent', () => {
  it('renders the chat composer input and send button', async () => {
    await TestBed.configureTestingModule({
      imports: [ChatComponent],
      providers: [
        provideRouter([]),
        {
          provide: ApiClientService,
          useValue: {
            request: vi.fn().mockResolvedValue([]),
            getSystemStatus: vi.fn().mockResolvedValue({
              stop_active: false,
              stop_generation: 0,
              active_local_executions: 0,
              unresolved_local_executions: 0,
              queued_tasks: 0,
              month_utc: '2026-12',
              ceiling_micro_usd: 27_000_000,
              monthly_budget_micro_usd: 30_000_000,
              safety_reserve_micro_usd: 3_000_000,
              settled_micro_usd: 0,
              held_micro_usd: 0,
              available_micro_usd: 27_000_000,
              budget_status: 'ok',
              configured_providers: { mock: true },
              live_chat_enabled: false,
              live_chat_profiles: [],
              local_chat_enabled: false,
              local_chat_profiles: [],
              local_models: [],
              local_service: 'not_checked',
              explicit_model_selection: false,
              local_provider_requested: false,
              cloud_provider_requested: false,
              inference_busy: false,
              provider_capabilities: [],
              workspace_retrieval_enabled: true,
              public_research_configured: false,
              tavily_account: null,
            }),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ChatComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#ai-composer-input')).not.toBeNull();
    expect(el.querySelector('#ai-send-btn')).not.toBeNull();
  });
});

describe('ChatComponent and computer commands', () => {
  async function render(on = true, isCommand = true, admissionReasonText = '') {
    const draft = signal('');
    const mode = signal('auto');
    const admissionReason = signal(admissionReasonText);
    const sendMessage = vi.fn().mockResolvedValue(true);
    const ask = vi.fn().mockResolvedValue(isCommand);
    const line = signal<unknown>(null);
    const unanswered = vi.fn(() => false);
    const startAfresh = vi.fn(function (this: { typed: string; foreign: boolean }) {
      this.typed = '';
      this.foreign = false;
    });
    await TestBed.configureTestingModule({
      imports: [ChatComponent],
      providers: [
        provideRouter([]),
        { provide: ApiClientService, useValue: { request: vi.fn().mockResolvedValue([]) } },
        { provide: ComputerStore, useValue: { on: () => on, busy: signal(false), line, ask, unanswered, typed: '', foreign: false, startAfresh, load: vi.fn(), review: vi.fn() } },
        {
          provide: ConversationStore,
          useValue: {
            draft, mode, setDraft: (text: string) => draft.set(text), sendMessage, activeId: signal('chat'),
            detail: signal(null), busy: signal(false), posting: signal(false), canSend: () => !admissionReasonText && !!draft().trim(),
            voiceLease: signal(null), voiceStatus: signal(''), streamingText: signal(''), switching: signal(false),
            creating: signal(false), requiresCloudConsent: signal(false), selectedModel: signal(null), activeTurn: signal(null),
            statusMessage: signal(''), admissionReason, selectedProfileKey: signal(''), includeHistory: signal(true), handleDeleted: () => false,
          },
        },
      ],
    }).compileComponents();
    return { ...(await mount()), draft, mode, line, ask, unanswered, startAfresh, sendMessage, admissionReason };
  }

  async function mount() {
    const fixture = TestBed.createComponent(ChatComponent);
    const settle = async () => {
      fixture.detectChanges();
      await fixture.whenStable();
      fixture.detectChanges();
    };
    await settle();
    const el = fixture.nativeElement as HTMLElement;
    (el.querySelector('.ai-chat__transcript') as HTMLElement).scrollTo = vi.fn();
    const input = el.querySelector<HTMLTextAreaElement>('#ai-composer-input')!;
    const type = async (text: string) => {
      input.value = text;
      input.dispatchEvent(new Event('input'));
      await settle();
    };
    const send = async () => {
      el.querySelector('form.ai-chat__composer')!.dispatchEvent(new Event('submit'));
      await settle();
    };
    return { el, input, type, send, settle, leave: () => fixture.destroy() };
  }

  it('asks Studio first and gives a command to nobody else', async () => {
    const { ask, draft, sendMessage, line, type, send, settle, el } = await render();
    line.set({ chat: 'chat', said: 'lock the laptop', state: 'done', text: 'The laptop was locked.', task: 't' });
    await type('lock the laptop');
    await send();
    expect(ask).toHaveBeenCalledWith('chat', 'lock the laptop');
    expect(sendMessage).not.toHaveBeenCalled();
    expect(draft()).toBe('');
    await settle();
    expect(el.querySelector('.ai-chat__computer')?.textContent).toContain('The laptop was locked.');
    line.set({ chat: 'another', said: 'x', state: 'done', text: 'y', task: 't' });
    await settle();
    expect(el.querySelector('.ai-chat__computer')).toBeNull();
  });

  it('does not ask when the switches are off, or in Conversation mode', async () => {
    const off = await render(false);
    await off.type('lock the laptop');
    await off.send();
    expect(off.ask).not.toHaveBeenCalled();
    TestBed.resetTestingModule();
    const chat = await render();
    chat.mode.set('conversation');
    await chat.type('lock the laptop');
    await chat.send();
    expect(chat.ask).not.toHaveBeenCalled();
    expect(chat.sendMessage).toHaveBeenCalled();
  });

  it('never takes a command from text that the owner did not type', async () => {
    const { ask, draft, input, type, send, settle } = await render();
    // From a plan: "Edit as new request".
    draft.set('lock the laptop');
    await settle();
    await send();
    expect(ask).not.toHaveBeenCalled();
    // Pasted.
    draft.set('');
    await settle();
    input.dispatchEvent(new Event('paste'));
    await type('lock the laptop');
    await send();
    expect(ask).not.toHaveBeenCalled();
    // Dropped behind typed text.
    draft.set('');
    await settle();
    await type('lock ');
    input.dispatchEvent(new Event('drop'));
    await type('lock the laptop');
    await send();
    expect(ask).not.toHaveBeenCalled();
    // The owner's own words again. A pasted address after a typed "open" is fine.
    draft.set('');
    await settle();
    await type('open ');
    input.setSelectionRange(5, 5);
    input.dispatchEvent(new Event('paste'));
    await type('open https://docs.python.org/');
    await send();
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it('does not take an edited plan for the owner\'s own words', async () => {
    const { ask, draft, type, send, settle } = await render();
    draft.set('lock the lapto');
    await settle();
    await type('lock the laptop');
    await send();
    expect(ask).not.toHaveBeenCalled();
  });

  it('still knows after another page which words were typed', async () => {
    const first = await render();
    await first.type('lock the laptop');
    first.leave();
    const second = await mount();
    await second.send();
    expect(first.ask).toHaveBeenCalledTimes(1);
    first.draft.set('open youtube');
    await second.settle();
    second.leave();
    const third = await mount();
    await third.type('open youtube.');
    await third.send();
    expect(first.ask).toHaveBeenCalledTimes(1);
  });

  it('asks Studio again after a lost answer, whatever was switched meanwhile', async () => {
    const { ask, unanswered, startAfresh, mode, type, send, sendMessage } = await render(false);
    await type('lock the laptop');
    unanswered.mockReturnValue(true);
    mode.set('conversation');
    startAfresh.mockClear();
    await send();
    expect(ask).toHaveBeenCalledTimes(1);
    expect(startAfresh).not.toHaveBeenCalled(); // The line stays in the box.
    expect(sendMessage).not.toHaveBeenCalled();
  });

  it('explains pasted text and hides Choose a model while typing a command', async () => {
    const pastedMsg = 'Pasted text is not a command. Empty the box and type it.';
    const { el, input, type, send, ask, sendMessage, line, draft, settle, mode } = await render(true, true, 'Choose a model.');
    const helper = () => el.querySelector('.ai-chat__composer > .ai-between.ai-hint')?.textContent?.trim() ?? '';

    // Typing a command with Computer Control on hides "Choose a model."
    await type('lock the laptop');
    expect(helper()).not.toContain('Choose a model');

    // Pasting into an empty box shows the clear pasted-text message instead.
    draft.set('');
    await settle();
    input.dispatchEvent(new Event('paste'));
    await type('lock the laptop');
    expect(helper()).toBe(pastedMsg);
    expect(helper()).not.toContain('Choose a model');

    // Submitting pasted text never runs it and shows the message in chat.
    await send();
    expect(ask).not.toHaveBeenCalled();
    expect(sendMessage).not.toHaveBeenCalled();
    expect(el.querySelector('.ai-chat__computer')?.textContent).toContain(pastedMsg);

    // Emptying the box and typing clears the pasted flag and lets the command through.
    line.set(null);
    await type('');
    await type('lock the laptop');
    expect(helper()).not.toBe(pastedMsg);
    expect(helper()).not.toContain('Choose a model');
    await send();
    expect(ask).toHaveBeenCalledWith('chat', 'lock the laptop');

    // Conversation mode still shows "Choose a model."
    mode.set('conversation');
    await type('hello');
    expect(helper()).toContain('Choose a model');
  });

  it('still shows Choose a model when Computer Control is off', async () => {
    const { el, type } = await render(false, true, 'Choose a model.');
    const helper = () => el.querySelector('.ai-chat__composer > .ai-between.ai-hint')?.textContent?.trim() ?? '';
    await type('hello');
    expect(helper()).toContain('Choose a model');
  });

  it('blocks prefix-char paste-then-delete bypass and deleting allowed open prefix', async () => {
    const { ask, draft, input, type, send, settle } = await render();
    // Bypass attempt: type "x", paste "open youtube", delete "x".
    await type('x');
    input.setSelectionRange(1, 1);
    input.dispatchEvent(new Event('paste'));
    await type('xopen youtube');
    await type('open youtube');
    await send();
    expect(ask).not.toHaveBeenCalled();

    // Allowed paste after "open ", then deleting "open " invalidates the command.
    draft.set('');
    await settle();
    await type('open ');
    input.setSelectionRange(5, 5);
    input.dispatchEvent(new Event('paste'));
    await type('open https://docs.python.org/');
    await type('https://docs.python.org/');
    await send();
    expect(ask).not.toHaveBeenCalled();
  });

  it('does not shadow real admission errors or claim pasted text is blocked when a model is active', async () => {
    const { el, input, type, admissionReason } = await render(true, true, 'Budget unavailable for this request.');
    const helper = () => el.querySelector('.ai-chat__composer > .ai-between.ai-hint')?.textContent?.trim() ?? '';
    input.dispatchEvent(new Event('paste'));
    await type('open youtube');
    expect(helper()).toBe('Budget unavailable for this request.');

    admissionReason.set('');
    await type('open youtube');
    expect(helper()).toBe('Pasted text will not run as a computer command. Empty the box and type it to run a command.');
  });
});
