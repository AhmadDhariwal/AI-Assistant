import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { CodingStore } from '../../../core/state/coding.store';
import { CodingTaskComponent } from './coding-task.component';

describe('CodingTaskComponent', () => {
  it('renders empty cleanly when no active coding task is selected', async () => {
    await TestBed.configureTestingModule({
      imports: [CodingTaskComponent],
      providers: [
        {
          provide: CodingStore,
          useValue: {
            activeTask: signal(null),
            selectedChange: signal(null),
            selectedChangePath: signal(null),
            submitting: signal(false),
            error: signal(null),
            selectChange: vi.fn(),
            approveAndRun: vi.fn(),
            rejectTask: vi.fn(),
            cancelTask: vi.fn(),
            applyPatch: vi.fn(),
            rejectPatch: vi.fn(),
            rollbackTask: vi.fn(),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(CodingTaskComponent);
    fixture.detectChanges();
    expect(fixture.componentInstance).toBeTruthy();
  });
});
