import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { UI_DIALOG_DATA, UiDialogRef } from '../../services/ui-dialog.service';
import { NewConversationDialogComponent } from './new-conversation-dialog.component';

describe('NewConversationDialogComponent', () => {
  it('renders the name input and closes with the trimmed title on submit', async () => {
    const close = vi.fn();
    await TestBed.configureTestingModule({
      imports: [NewConversationDialogComponent],
      providers: [
        { provide: UiDialogRef, useValue: { close } },
        {
          provide: UI_DIALOG_DATA,
          useValue: { heading: 'Rename Conversation', initialTitle: 'Draft', requireNonEmpty: true },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(NewConversationDialogComponent);
    fixture.detectChanges();
    await fixture.whenStable();

    const el = fixture.nativeElement as HTMLElement;
    const input = el.querySelector('#ai-new-chat-name') as HTMLInputElement;
    expect(input).not.toBeNull();

    input.value = '  Renamed chat  ';
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    const form = el.querySelector('form') as HTMLFormElement;
    form.dispatchEvent(new Event('submit'));
    fixture.detectChanges();

    expect(close).toHaveBeenCalledWith('Renamed chat');
  });
});
