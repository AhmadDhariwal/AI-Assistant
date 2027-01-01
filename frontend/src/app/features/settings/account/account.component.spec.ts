import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../../core/api/api-client.service';
import { AuthService } from '../../../core/auth/auth.service';
import { AccountComponent } from './account.component';

describe('AccountComponent', () => {
  it('renders the owner account card and refreshes sessions on click', async () => {
    const request = vi.fn().mockResolvedValue([]);
    await TestBed.configureTestingModule({
      imports: [AccountComponent],
      providers: [
        { provide: ApiClientService, useValue: { request } },
        { provide: AuthService, useValue: { clearSession: vi.fn() } },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(AccountComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-card')).not.toBeNull();
    await fixture.componentInstance.refresh();
    expect(request).toHaveBeenCalledWith('/api/v1/account/devices');
  });
});
