import { ChangeDetectionStrategy, Component, ViewEncapsulation, inject } from '@angular/core';
import { AuthService } from './core/auth/auth.service';
import { ConversationStore } from './core/state/conversation.store';
import { PreferencesStore } from './core/state/preferences.store';
import { SystemStore } from './core/state/system.store';
import { TasksStore } from './core/state/tasks.store';
import { AppShellComponent } from './layout/app-shell.component';
import { PairingGateComponent } from './layout/pairing-gate.component';

@Component({
  selector: 'ai-root',
  standalone: true,
  imports: [AppShellComponent, PairingGateComponent],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (auth.isPaired()) {
      <ai-app-shell />
    } @else {
      <ai-pairing-gate (paired)="bootstrapSession()" />
    }
  `,
})
export class AppComponent {
  protected readonly auth = inject(AuthService);
  private readonly system = inject(SystemStore);
  private readonly conversations = inject(ConversationStore);
  private readonly tasks = inject(TasksStore);
  // Instantiate preferences immediately so theme attribute applies on pairing screen too
  private readonly _prefs = inject(PreferencesStore);

  protected async bootstrapSession(): Promise<void> {
    this.system.setConnection('connecting');
    await this.system.refreshStatus();
    this.conversations.syncDefaultModel();
    await Promise.all([
      this.system.refreshVoice(),
      this.tasks.loadTasks(),
      this.tasks.loadApprovals(),
    ]);
    const list = await this.conversations.loadConversations();
    if (list.length > 0) {
      await this.conversations.selectConversation(list[0].id);
    } else {
      await this.conversations.createConversation('');
    }
  }
}
