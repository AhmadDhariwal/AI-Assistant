import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { UI_DIALOG_DATA, UiDialogRef } from '../../services/ui-dialog.service';
import { UiConfirmDialogComponent } from './ui-confirm-dialog.component';

describe('UiConfirmDialogComponent', () => {
  it('disables confirm until a reason is entered when requireReason is true', async () => {
    const close = vi.fn();
    await TestBed.configureTestingModule({
      imports: [UiConfirmDialogComponent],
      providers: [
        { provide: UiDialogRef, useValue: { close } },
        {
          provide: UI_DIALOG_DATA,
          useValue: {
            title: 'Confirm action',
            message: 'Are you sure?',
            requireReason: true,
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(UiConfirmDialogComponent);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[role="alertdialog"]')).not.toBeNull();

    const confirmBtn = el.querySelector('footer .ai-btn--primary') as HTMLButtonElement;
    expect(confirmBtn.disabled).toBe(true);

    const reasonInput = el.querySelector('#ai-confirm-reason') as HTMLInputElement;
    reasonInput.value = 'Owner verified';
    reasonInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    expect(confirmBtn.disabled).toBe(false);
    confirmBtn.click();
    expect(close).toHaveBeenCalledWith(true);
  });
});
