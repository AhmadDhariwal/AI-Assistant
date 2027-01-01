import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { TasksComponent } from './tasks.component';

describe('TasksComponent', () => {
  it('renders tasks heading and loads tasks and approvals', async () => {
    const listTasks = vi.fn().mockResolvedValue([]);
    const listApprovals = vi.fn().mockResolvedValue([]);
    await TestBed.configureTestingModule({
      imports: [TasksComponent],
      providers: [
        provideRouter([]),
        {
          provide: ApiClientService,
          useValue: {
            listTasks,
            listApprovals,
            request: vi.fn().mockResolvedValue([]),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(TasksComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-page-head__title')).not.toBeNull();
    expect(listTasks).toHaveBeenCalledTimes(1);
    expect(listApprovals).toHaveBeenCalledTimes(1);
  });
});
