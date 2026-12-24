import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { UiDialogRef } from '../../services/ui-dialog.service';
import { ShortcutsDialogComponent } from './shortcuts-dialog.component';

describe('ShortcutsDialogComponent', () => {
  it('renders the shortcuts dialog table and closes on Done', async () => {
    const close = vi.fn();
    await TestBed.configureTestingModule({
      imports: [ShortcutsDialogComponent],
      providers: [{ provide: UiDialogRef, useValue: { close } }],
    }).compileComponents();

    const fixture = TestBed.createComponent(ShortcutsDialogComponent);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[role="dialog"]')).not.toBeNull();
    expect(el.querySelectorAll('.ai-table tbody tr').length).toBeGreaterThanOrEqual(5);

    const doneBtn = el.querySelector('footer .ai-btn--primary') as HTMLButtonElement;
    doneBtn.click();
    expect(close).toHaveBeenCalledTimes(1);
  });
});
