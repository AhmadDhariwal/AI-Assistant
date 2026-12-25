import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { UiBadgeComponent } from './ui-badge.component';

describe('UiBadgeComponent', () => {
  it('applies the matching variant modifier class', async () => {
    await TestBed.configureTestingModule({
      imports: [UiBadgeComponent],
    }).compileComponents();

    const fixture = TestBed.createComponent(UiBadgeComponent);
    fixture.componentRef.setInput('variant', 'success');
    fixture.detectChanges();

    const badge = fixture.nativeElement.querySelector('.ai-badge') as HTMLElement | null;
    expect(badge).not.toBeNull();
    expect(badge?.classList.contains('ai-badge--success')).toBe(true);
  });
});
