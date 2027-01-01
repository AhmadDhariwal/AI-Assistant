import { Injectable, inject, signal } from '@angular/core';
import { ApiClientService } from '../api/api-client.service';
import { ApiError, ApprovalView } from '../api/api.models';
import { generateIdempotencyKey } from '../utils/format.util';
import {
  ApprovalDialogComponent,
  ApprovalDialogResult,
} from '../../shared/components/approval-dialog/approval-dialog.component';
import { UiDialogService } from '../../shared/services/ui-dialog.service';
import { TasksStore } from './tasks.store';

/** Without `search`, YouTube and Google get their usual address. `null` means no search. */
export interface NamedAddress { name: string; url: string; search?: string | null; short?: string[] }
export interface NamedPath { name: string; path: string }
/** `change`: the owner's tick "May be changed". Opening a file does not need it. */
export interface NamedFolder extends NamedPath { change?: boolean }
/** For WhatsApp. `number` has a plus sign, the country code and no spaces. */
export interface Person { name: string; number: string }
export interface NamedProgram extends NamedPath { short?: string[] }

export interface ComputerSettings {
  available: boolean;
  damaged: boolean;
  revision: number;
  open: boolean;
  power: boolean;
  change?: boolean;
  whatsapp?: boolean;
  sites: NamedAddress[];
  programs: NamedProgram[];
  folders: NamedFolder[];
  people?: Person[];
}

type CommandState = 'not_a_command' | 'answer' | 'working' | 'approval' | 'done' | 'failed' | 'unclear';

interface CommandReply {
  state: CommandState;
  text: string;
  code: string;
  task_id: string | null;
  approval_id: string | null;
}

/** The one line in the chat. It is not stored and never sent to a model. */
export interface ComputerLine {
  chat: string;
  said: string;
  state: CommandState;
  text: string;
  task: string | null;
}

const PATH = '/api/v1/computer';
const POLL_MS = 400;
const RETRY_MS = 120_000;
const NO_ANSWER = 'Studio did not answer, so it is not clear whether this happened. Look at the laptop. ' +
  'As long as you leave the line in the box, sending it again only shows the result.';
const TOO_OLD = 'The answer to this line was lost some time ago, so nothing was sent now. Look at the laptop. ' +
  'To do it again, empty the box and type it.';

@Injectable({ providedIn: 'root' })
export class ComputerStore {
  private readonly api = inject(ApiClientService);
  private readonly tasks = inject(TasksStore);
  private readonly dialog = inject(UiDialogService);

  readonly settings = signal<ComputerSettings | null>(null);
  readonly line = signal<ComputerLine | null>(null);
  readonly busy = signal(false);
  private timer: ReturnType<typeof setTimeout> | null = null;
  private shown = '';
  /** Kept until an answer arrives, so that a second try is the same request and runs once. */
  private pending: { said: string; key: string; at: number; unclear: boolean } | null = null;
  /**
   * What the owner's own keys produced, and whether other text was mixed in. The draft outlives the
   * chat page, so this does too. A draft from anywhere else is never a computer command.
   */
  private readonly _typed = signal('');
  private readonly _foreign = signal(false);

  get typed(): string { return this._typed(); }
  set typed(value: string) { this._typed.set(value); }

  get foreign(): boolean { return this._foreign(); }
  set foreign(value: boolean) { this._foreign.set(value); }

  on(): boolean {
    const settings = this.settings();
    return !!settings?.available && (settings.open === true || settings.power === true || settings.change === true || settings.whatsapp === true);
  }

  /** These words went to Studio and no answer came. They may only be asked again, as the same request. */
  unanswered(said: string): boolean {
    return this.pending?.unclear === true && this.pending.said === said;
  }

  /** The message box is empty. The next words are a new request, also if they are the same. */
  startAfresh(): void {
    this.typed = '';
    this.foreign = false;
    this.pending = null;
  }

  async load(): Promise<void> {
    try {
      const settings = await this.api.request<ComputerSettings>(PATH);
      this.settings.set(settings && Array.isArray(settings.sites) ? settings : null);
    } catch {
      this.settings.set(null);
    }
  }

  async save(settings: ComputerSettings): Promise<void> {
    const { revision, open, power, change, whatsapp, sites, programs, folders, people } = settings;
    this.settings.set(
      await this.api.request<ComputerSettings>(`${PATH}/settings`, {
        method: 'POST',
        body: { revision, open, power, change, whatsapp, sites, programs, folders, people },
      }),
    );
  }

  /** True if the words were a command, or if that is not certain. Then nothing else may get them. */
  async ask(chat: string, said: string): Promise<boolean> {
    if (this.busy()) return true;
    this.stopWatching();
    if (this.unanswered(said) && Date.now() - this.pending!.at > RETRY_MS) {
      this.line.set({ chat, said, task: null, state: 'unclear', text: TOO_OLD });
      return true;
    }
    this.busy.set(true);
    const pending = this.pending?.said === said
      ? this.pending
      : { said, key: generateIdempotencyKey(), at: Date.now(), unclear: false };
    this.pending = pending;
    try {
      const reply = await this.api.request<CommandReply>(`${PATH}/commands`, {
        method: 'POST',
        headers: { 'Idempotency-Key': pending.key },
        body: { text: said },
      });
      this.pending = null;
      if (reply.state === 'not_a_command') {
        this.line.set(null);
        return false;
      }
      this.show(chat, said, reply);
      return true;
    } catch (error) {
      if (error instanceof ApiError && error.code === 'COMPUTER_NOT_AVAILABLE') {
        this.pending = null;
        this.settings.set(null);
        return false;
      }
      // A server error can come after the action was accepted, and a refused second try says nothing
      // about the first one.
      const refused = error instanceof ApiError && error.status >= 400 && error.status < 500 && !pending.unclear;
      if (refused) this.pending = null;
      else pending.unclear = true;
      this.line.set({
        chat, said, task: null, state: refused ? 'failed' : 'unclear',
        text: refused
          ? `Nothing was done. ${error.message}`
          : NO_ANSWER,
      });
      return true;
    } finally {
      this.busy.set(false);
    }
  }

  async review(task: string): Promise<void> {
    const page = await this.api.listApprovals('PENDING', task, 1, 0).catch(() => null);
    const approval = page?.items[0];
    if (!approval) return;
    const ref = this.dialog.open<ApprovalDialogResult, ApprovalView>(ApprovalDialogComponent, { data: approval });
    ref.closed.subscribe((result) => {
      if (result) void this.tasks.decideApproval(approval, result.decision, result.reason);
    });
  }

  private show(chat: string, said: string, reply: CommandReply): void {
    this.line.set({ chat, said, state: reply.state, text: reply.text, task: reply.task_id });
    const task = reply.task_id;
    if (!task || (reply.state !== 'working' && reply.state !== 'approval')) return;
    if (reply.approval_id && this.shown !== reply.approval_id) {
      this.shown = reply.approval_id;
      void this.review(task);
    }
    this.timer = setTimeout(() => void this.look(chat, said, task), POLL_MS);
  }

  private async look(chat: string, said: string, task: string): Promise<void> {
    try {
      const reply = await this.api.request<CommandReply>(`${PATH}/commands/${encodeURIComponent(task)}`);
      if (this.line()?.task === task) this.show(chat, said, reply);
    } catch {
      if (this.line()?.task !== task) return;
      this.line.set({
        chat, said, task, state: 'unclear',
        text: 'The result could not be read. Look at the laptop or at Tasks.',
      });
    }
  }

  private stopWatching(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }
}
