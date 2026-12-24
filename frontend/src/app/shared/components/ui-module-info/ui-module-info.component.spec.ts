import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { UiModuleInfoComponent } from './ui-module-info.component';

describe('UiModuleInfoComponent', () => {
  it('toggles guidance bullets cleanly with aria-expanded', async () => {
    await TestBed.configureTestingModule({
      imports: [UiModuleInfoComponent],
    }).compileComponents();

    const fixture = TestBed.createComponent(UiModuleInfoComponent);
    fixture.componentRef.setInput('title', 'How consent works');
    fixture.componentRef.setInput('description', 'Short guidance summary');
    fixture.componentRef.setInput('bullets', ['Rule one', 'Rule two']);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    const btn = el.querySelector('button.ai-module-info__toggle') as HTMLButtonElement;
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(el.querySelector('.ai-module-info__list')).toBeNull();

    btn.click();
    fixture.detectChanges();
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(el.querySelectorAll('.ai-module-info__list li').length).toBe(2);

    btn.click();
    fixture.detectChanges();
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(el.querySelector('.ai-module-info__list')).toBeNull();
  });
});
