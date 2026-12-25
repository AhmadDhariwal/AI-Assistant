import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { UiEmptyStateComponent } from './ui-empty-state.component';

describe('UiEmptyStateComponent', () => {
  it('renders the empty state title and description', async () => {
    await TestBed.configureTestingModule({
      imports: [UiEmptyStateComponent],
    }).compileComponents();

    const fixture = TestBed.createComponent(UiEmptyStateComponent);
    fixture.componentRef.setInput('icon', 'folder');
    fixture.componentRef.setInput('title', 'No items yet');
    fixture.componentRef.setInput('description', 'Create your first item to get started.');
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-empty')).not.toBeNull();
    expect(el.textContent).toContain('No items yet');
    expect(el.textContent).toContain('Create your first item to get started.');
  });
});
