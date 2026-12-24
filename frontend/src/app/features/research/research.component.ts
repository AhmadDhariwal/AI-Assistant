import { ChangeDetectionStrategy, Component, OnInit, ViewEncapsulation, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ResearchStore } from '../../core/state/research.store';
import { SystemStore } from '../../core/state/system.store';
import { formatBytes, formatMicroUsd, formatShortSha } from '../../core/utils/format.util';
import { isSafeHttpsUrl } from '../../core/utils/markdown.util';
import { UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiEmptyStateComponent } from '../../shared/components/ui-empty-state/ui-empty-state.component';
import { UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';
import { UiMarkdownComponent } from '../../shared/components/ui-markdown/ui-markdown.component';
import { UiModuleInfoComponent } from '../../shared/components/ui-module-info/ui-module-info.component';

import { ActivatedRoute } from '@angular/router';
import { ApiClientService } from '../../core/api/api-client.service';
import { Workflow, WorkflowHandoff, workflowPath } from '../../core/api/workflows';
import { ConversationStore } from '../../core/state/conversation.store';

@Component({
  selector: 'ai-research',
  standalone: true,
  imports: [
    FormsModule,
    UiBadgeComponent,
    UiEmptyStateComponent,
    UiIconComponent,
    UiMarkdownComponent,
    UiModuleInfoComponent,
  ],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './research.component.html',
})
export class ResearchComponent implements OnInit {
  protected readonly workflow = inject(ActivatedRoute, {optional: true})?.snapshot.queryParamMap.get('workflow') ?? undefined;

  protected readonly handoff = signal('Loading the reviewed workflow step…');
  private readonly api = inject(ApiClientService);
  private readonly conversations = inject(ConversationStore);

  async ngOnInit(): Promise<void> {
    if (!this.workflow) return;
    this.research.setQuery('');
    this.research.setSynthesisQuestion('');
    try {
      const plan = await this.api.request<Workflow>(workflowPath(this.workflow));
      const view = await this.api.request<WorkflowHandoff>(workflowPath(this.workflow, 'handoff'));
      if (this.conversations.activeId() !== plan.conversation_id) {
        await this.conversations.selectConversation(plan.conversation_id);
      }
      this.research.useHandoff(view, plan.conversation_id);
      this.handoff.set(view.reason || (view.action === 'research'
        ? 'Linked workflow · Remove private project details from the public query, then approve the search.'
        : 'Linked workflow · Verified evidence loaded. Review the sources and destination before sending.'));
    } catch {
      this.handoff.set('Workflow step unavailable. Return to Chat or Tasks to check its current state.');
    }
  }
  protected readonly research = inject(ResearchStore);
  protected readonly system = inject(SystemStore);

  protected setPages(val: number): void {
    const allowed: 0 | 1 | 2 = val === 0 ? 0 : val === 2 ? 2 : 1;
    this.research.setMaxPages(allowed);
  }

  protected isSelected(id: string): boolean {
    return this.research.selectedCitationIds().includes(id);
  }

  protected selectedIdsLabel(): string {
    return this.research
      .selectedCitations()
      .map((c) => `[${c.citation_id}]`)
      .join(', ');
  }

  protected isSafeUrl(url: string | null | undefined): boolean {
    return isSafeHttpsUrl(url);
  }

  protected shortSha(val: string | null | undefined): string {
    return formatShortSha(val, 12);
  }

  protected formatSize(bytes: number): string {
    return formatBytes(bytes);
  }

  protected formatCost(microUsd: number): string {
    return formatMicroUsd(microUsd, 6);
  }
}
