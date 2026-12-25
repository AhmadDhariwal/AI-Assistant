import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { AuthService } from '../../core/auth/auth.service';
import { PairingGateComponent } from './pairing-gate.component';

describe('PairingGateComponent', () => {
  it('renders the sign-in form and mode controls', async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [PairingGateComponent],
      providers: [
        {
          provide: AuthService,
          useValue: {
            isAllowedOrigin: signal(true),
            isCanonicalOrigin: signal(true),
            lastMessage: signal(null),
            getCanonicalOrigin: () => 'http://127.0.0.1:8000',
            activate: vi.fn(),
          },
        },
        {
          provide: ApiClientService,
          useValue: { request: vi.fn().mockResolvedValue([]) },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(PairingGateComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-pair-card')).not.toBeNull();
    expect(el.querySelector('form')).not.toBeNull();
    expect(el.textContent).toContain('Sign in');
  });
});
