import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { UiBudgetMeterComponent } from './ui-budget-meter.component';

describe('UiBudgetMeterComponent', () => {
  it('renders the budget bar, progress elements, and legend', async () => {
    await TestBed.configureTestingModule({
      imports: [UiBudgetMeterComponent],
    }).compileComponents();

    const fixture = TestBed.createComponent(UiBudgetMeterComponent);
    fixture.componentRef.setInput('label', 'Test Budget');
    fixture.componentRef.setInput('settledMicroUsd', 500_000);
    fixture.componentRef.setInput('heldMicroUsd', 100_000);
    fixture.componentRef.setInput('availableMicroUsd', 26_400_000);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-budget')).not.toBeNull();
    expect(el.querySelector('.ai-budget__bar')).not.toBeNull();
    expect(el.querySelector('.ai-budget__legend')).not.toBeNull();
    expect(el.textContent).toContain('Test Budget');
  });
});
