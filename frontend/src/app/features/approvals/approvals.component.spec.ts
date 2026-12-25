import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { ApprovalsComponent } from './approvals.component';

describe('ApprovalsComponent', () => {
  it('renders page heading and loads approvals without network calls', async () => {
    const listApprovals = vi.fn().mockResolvedValue([]);
    await TestBed.configureTestingModule({
      imports: [ApprovalsComponent],
      providers: [
        provideRouter([]),
        {
          provide: ApiClientService,
          useValue: { listApprovals, request: vi.fn().mockResolvedValue([]) },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ApprovalsComponent);
    fixture.detectChanges();
    await fixture.whenStable();

    const el = fixture.nativeElement as HTMLElement;
    expect(listApprovals).toHaveBeenCalledTimes(1);
    expect(el.querySelector('.ai-page-head__title')).not.toBeNull();
    expect(el.querySelector('.ai-kpi-grid')).not.toBeNull();
  });
});
