import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { ToastStore } from '../../../core/state/toast.store';
import { UiToastContainerComponent } from './ui-toast-container.component';

describe('UiToastContainerComponent', () => {
  it('renders pushed toasts and dismisses them on click', async () => {
    await TestBed.configureTestingModule({
      imports: [UiToastContainerComponent],
    }).compileComponents();

    const toasts = TestBed.inject(ToastStore);
    const fixture = TestBed.createComponent(UiToastContainerComponent);
    toasts.push('Saved preferences', 'success', 0);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-toast')).not.toBeNull();
    expect(el.textContent).toContain('Saved preferences');

    const dismiss = el.querySelector('.ai-toast button') as HTMLButtonElement;
    dismiss.click();
    fixture.detectChanges();

    expect(el.querySelector('.ai-toast')).toBeNull();
  });
});
