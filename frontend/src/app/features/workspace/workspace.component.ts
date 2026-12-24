import {
  ChangeDetectionStrategy,
  Component,
  ViewEncapsulation,
  computed,
  inject,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ResearchStore } from '../../core/state/research.store';
import { SystemStore } from '../../core/state/system.store';
import { formatShortSha } from '../../core/utils/format.util';
import { UiBadgeComponent } from '../../shared/components/ui-badge/ui-badge.component';
import { UiEmptyStateComponent } from '../../shared/components/ui-empty-state/ui-empty-state.component';
import { UiIconComponent } from '../../shared/components/ui-icon/ui-icon.component';

@Component({
  selector: 'ai-workspace',
  standalone: true,
  imports: [
    FormsModule,
    RouterLink,
    UiBadgeComponent,
    UiEmptyStateComponent,
    UiIconComponent,
  ],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './workspace.component.html',
})
export class WorkspaceComponent {
  protected readonly research = inject(ResearchStore);
  protected readonly system = inject(SystemStore);

  protected readonly workspaceEvidence = computed(() => {
    const bundle = this.research.evidence();
    return bundle?.sourceKind === 'workspace' ? bundle : null;
  });

  protected setMaxResults(value: number): void {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) {
      this.research.setWorkspaceMaxResults(parsed);
    }
  }

  protected async submit(): Promise<void> {
    if (
      this.system.stopActive() ||
      this.research.runningWorkspace() ||
      !this.research.workspaceQuery().trim() ||
      !this.system.workspaceRetrievalEnabled()
    ) {
      return;
    }
    await this.research.runWorkspaceRetrieval();
  }

  protected shortSha(value: string | null | undefined): string {
    return formatShortSha(value, 12);
  }
}
