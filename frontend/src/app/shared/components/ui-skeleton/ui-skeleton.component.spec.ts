import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { UiSkeletonComponent } from './ui-skeleton.component';

describe('UiSkeletonComponent', () => {
  it('renders the requested number of skeleton rows with variant modifier', async () => {
    await TestBed.configureTestingModule({
      imports: [UiSkeletonComponent],
    }).compileComponents();

    const fixture = TestBed.createComponent(UiSkeletonComponent);
    fixture.componentRef.setInput('rows', 4);
    fixture.componentRef.setInput('variant', 'card');
    fixture.detectChanges();

    const items = fixture.nativeElement.querySelectorAll('.ai-skeleton.ai-skeleton--card');
    expect(items.length).toBe(4);
  });
});
