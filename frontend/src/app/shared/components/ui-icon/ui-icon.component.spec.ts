import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { UiIconComponent } from './ui-icon.component';

describe('UiIconComponent', () => {
  it('renders an inline SVG inside .ai-icon', async () => {
    await TestBed.configureTestingModule({
      imports: [UiIconComponent],
    }).compileComponents();

    const fixture = TestBed.createComponent(UiIconComponent);
    fixture.componentRef.setInput('name', 'shield');
    fixture.componentRef.setInput('ariaLabel', 'Shield');
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-icon svg')).not.toBeNull();
  });
});
