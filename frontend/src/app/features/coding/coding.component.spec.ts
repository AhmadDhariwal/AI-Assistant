import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it } from 'vitest';
import { CodingComponent } from './coding.component';

describe('CodingComponent ADR-0013 gating', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [CodingComponent],
    }).compileComponents();
  });

  it('shows all real agents BLOCKED by default and hides fixture workbench until opted in', () => {
    const fixture = TestBed.createComponent(CodingComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;

    expect(el.textContent).toContain('OpenAI Codex CLI');
    expect(el.textContent).toContain('BLOCKED');
    expect(el.textContent).toContain('Real coding-agent execution is disabled.');
    expect(el.querySelector('.ai-coding-workbench')).toBeNull();

    const toggle = el.querySelector('#ai-coding-fixture-toggle') as HTMLInputElement;
    toggle.click();
    fixture.detectChanges();

    expect(el.textContent).toContain('SIMULATED');
    expect(el.querySelector('.ai-coding-workbench')).not.toBeNull();
  });
});
