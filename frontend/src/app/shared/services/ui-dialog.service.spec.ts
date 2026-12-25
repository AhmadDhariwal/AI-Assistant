import { Component, inject } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { describe, expect, it } from 'vitest';
import { UI_DIALOG_DATA, UiDialogRef, UiDialogService } from './ui-dialog.service';

@Component({
  selector: 'ai-test-dialog',
  standalone: true,
  template: `
    <section class="ai-dialog" role="dialog" aria-modal="true">
      <p>{{ data.label }}</p>
      <button type="button" class="confirm-btn" (click)="dialogRef.close('ok')">Confirm</button>
    </section>
  `,
})
class TestDialogComponent {
  readonly dialogRef = inject<UiDialogRef<string>>(UiDialogRef);
  readonly data = inject<{ label: string }>(UI_DIALOG_DATA);
}

describe('UiDialogService', () => {
  it('opens without inline style attributes and returns close result', async () => {
    const service = TestBed.inject(UiDialogService);
    const ref = service.open<string, { label: string }>(TestDialogComponent, {
      data: { label: 'Hello CSP' },
    });
    const resultPromise = firstValueFrom(ref.closed);

    const backdrop = document.querySelector('.ai-modal-backdrop') as HTMLElement;
    const pane = document.querySelector('.ai-modal-pane') as HTMLElement;
    expect(backdrop).not.toBeNull();
    expect(pane).not.toBeNull();
    expect(backdrop.getAttribute('style')).toBeNull();
    expect(pane.getAttribute('style')).toBeNull();
    expect(pane.textContent).toContain('Hello CSP');

    (pane.querySelector('.confirm-btn') as HTMLButtonElement).click();
    expect(await resultPromise).toBe('ok');
    expect(document.querySelector('.ai-modal-backdrop')).toBeNull();
  });

  it('moves focus into the dialog, traps Tab, and restores focus to the opener on close', async () => {
    const opener = document.createElement('button');
    opener.id = 'dialog-opener';
    document.body.appendChild(opener);
    opener.focus();
    expect(document.activeElement).toBe(opener);

    const service = TestBed.inject(UiDialogService);
    const ref = service.open<string, { label: string }>(TestDialogComponent, {
      data: { label: 'Focus test' },
    });
    const resultPromise = firstValueFrom(ref.closed);
    await Promise.resolve();

    const pane = document.querySelector('.ai-modal-pane') as HTMLElement;
    const confirm = pane.querySelector('.confirm-btn') as HTMLButtonElement;
    expect(pane.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(confirm);

    // Only one focusable control: Tab and Shift+Tab must keep focus inside the dialog.
    const tab = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true });
    document.dispatchEvent(tab);
    expect(pane.contains(document.activeElement)).toBe(true);
    const shiftTab = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, cancelable: true });
    document.dispatchEvent(shiftTab);
    expect(pane.contains(document.activeElement)).toBe(true);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(await resultPromise).toBeUndefined();
    expect(document.activeElement).toBe(opener);
    opener.remove();
  });

  it('closes with undefined on Escape key', async () => {
    const service = TestBed.inject(UiDialogService);
    const ref = service.open<string, { label: string }>(TestDialogComponent, {
      data: { label: 'Escape test' },
    });
    const resultPromise = firstValueFrom(ref.closed);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(await resultPromise).toBeUndefined();
    expect(document.querySelector('.ai-modal-backdrop')).toBeNull();
  });

  it('closes with undefined on backdrop click', async () => {
    const service = TestBed.inject(UiDialogService);
    const ref = service.open<string, { label: string }>(TestDialogComponent, {
      data: { label: 'Backdrop test' },
    });
    const resultPromise = firstValueFrom(ref.closed);

    const backdrop = document.querySelector('.ai-modal-backdrop') as HTMLElement;
    backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(await resultPromise).toBeUndefined();
    expect(document.querySelector('.ai-modal-backdrop')).toBeNull();
  });
});
