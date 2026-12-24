import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { UiLoadingStateComponent } from './ui-loading-state.component';

describe('UiLoadingStateComponent', () => {
  it('renders the spinner and label', async () => {
    await TestBed.configureTestingModule({
      imports: [UiLoadingStateComponent],
    }).compileComponents();

    const fixture = TestBed.createComponent(UiLoadingStateComponent);
    fixture.componentRef.setInput('label', 'Fetching items…');
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-loading-state')).not.toBeNull();
    expect(el.querySelector('.ai-spinner')).not.toBeNull();
    expect(el.textContent).toContain('Fetching items…');
  });
});
