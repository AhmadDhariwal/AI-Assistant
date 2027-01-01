import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { ResearchComponent } from './research.component';

describe('ResearchComponent', () => {
  it('renders research heading and Tavily verification button', async () => {
    await TestBed.configureTestingModule({
      imports: [ResearchComponent],
      providers: [
        provideRouter([]),
        {
          provide: ApiClientService,
          useValue: { request: vi.fn().mockResolvedValue({}) },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(ResearchComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-page-head__title')).not.toBeNull();
    expect(el.querySelector('#ai-verify-tavily-btn')).not.toBeNull();
  });
});
