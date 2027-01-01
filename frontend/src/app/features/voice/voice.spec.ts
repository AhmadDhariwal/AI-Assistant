import { Type } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { DeviceProblemComponent } from './device-problem.component';
import { TranscriptPreviewComponent } from './transcript-preview.component';
import { VoiceControlsComponent } from './voice-controls.component';
import { VoiceStateComponent } from './voice-state.component';
import { DeviceProblem, VoiceState } from './voice.models';

const STATES: VoiceState[] = [
  'off', 'listening', 'hearing', 'recognising', 'confirming',
  'replying', 'speaking', 'interrupted', 'paused', 'failed',
];

function show<T>(component: Type<T>, inputs: Record<string, unknown>): ComponentFixture<T> {
  const fixture = TestBed.createComponent(component);
  set(fixture, inputs);
  return fixture;
}

function set<T>(fixture: ComponentFixture<T>, inputs: Record<string, unknown>): void {
  for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
  fixture.detectChanges();
}

function text<T>(fixture: ComponentFixture<T>): string {
  return (fixture.nativeElement as HTMLElement).textContent ?? '';
}

function button<T>(fixture: ComponentFixture<T>, action: string): HTMLButtonElement | null {
  return fixture.nativeElement.querySelector(`button[data-action="${action}"]`);
}

describe('VoiceStateComponent', () => {
  it('describes every state in different words', () => {
    const seen = new Set<string>();
    for (const state of STATES) {
      const fixture = show(VoiceStateComponent, { state, microphoneOpen: false });
      seen.add(fixture.nativeElement.querySelector('strong').textContent);
      expect(text(fixture)).toContain('Microphone off');
    }
    expect(seen.size).toBe(STATES.length);
  });

  it('shows the microphone as reported, also if that does not fit the state', () => {
    const fixture = show(VoiceStateComponent, { state: 'paused', microphoneOpen: true });
    expect(text(fixture)).toContain('Microphone on');
    expect(fixture.nativeElement.querySelector('[role="status"]')).not.toBeNull();
  });

  it('says so when nothing is recorded between two recordings', () => {
    const fixture = show(VoiceStateComponent, { state: 'listening', microphoneOpen: false });
    expect(text(fixture)).toContain('Not listening');
    set(fixture, { microphoneOpen: true });
    expect(text(fixture)).toContain('Microphone on');
    expect(text(fixture)).not.toContain('Not listening');
  });

  it('shows the time left outside the announced part', () => {
    const fixture = show(VoiceStateComponent, {
      state: 'listening', microphoneOpen: true, secondsLeft: 41.2, restNotSpoken: true,
    });
    expect(text(fixture)).toContain('42 s');
    expect(text(fixture)).toContain('only on the screen');
    const announced = fixture.nativeElement.querySelector('[role="status"]').textContent;
    expect(announced).not.toContain('42');
    set(fixture, { secondsLeft: 300 });
    expect(text(fixture)).toContain('5 min');
  });
});

describe('VoiceControlsComponent', () => {
  it('is unavailable by default and cannot start', () => {
    const fixture = show(VoiceControlsComponent, { state: 'off' });
    expect(button(fixture, 'start')?.disabled).toBe(true);
    expect(text(fixture)).toContain('unavailable');
  });

  it('always offers an enabled way out of every active state', () => {
    for (const state of STATES.filter((item) => item !== 'off')) {
      const fixture = show(VoiceControlsComponent, { state, available: false, startBlocked: true });
      expect(button(fixture, 'turn_off')?.disabled).toBe(false);
    }
  });

  it('blocks start and resume while Emergency Stop is active', () => {
    for (const [state, action] of [['off', 'start'], ['failed', 'start'], ['paused', 'resume']]) {
      const fixture = show(VoiceControlsComponent, { state, available: true, startBlocked: true });
      expect(button(fixture, action)?.disabled).toBe(true);
      set(fixture, { startBlocked: false });
      expect(button(fixture, action)?.disabled).toBe(false);
    }
  });

  it('offers interrupting only when it is allowed and emits each press once', () => {
    const fixture = show(VoiceControlsComponent, { state: 'speaking', available: true });
    expect(button(fixture, 'interrupt')).toBeNull();
    const act = vi.fn();
    fixture.componentInstance.act.subscribe(act);
    button(fixture, 'stop_speaking')?.click();
    set(fixture, { canInterrupt: true });
    button(fixture, 'interrupt')?.click();
    expect(act.mock.calls).toEqual([['stop_speaking'], ['interrupt']]);
  });
});

describe('TranscriptPreviewComponent', () => {
  function type(fixture: ComponentFixture<TranscriptPreviewComponent>, value: string): void {
    const field = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
    field.value = value;
    field.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  it('sends the corrected text only after a press', () => {
    const fixture = show(TranscriptPreviewComponent, { transcript: 'helo', paid: false });
    const confirm = vi.fn();
    fixture.componentInstance.confirm.subscribe(confirm);
    type(fixture, ' hello ');
    expect(confirm).not.toHaveBeenCalled();
    button(fixture, 'confirm')?.click();
    expect(confirm.mock.calls).toEqual([['hello']]);
  });

  it('counts an unknown price as paid', () => {
    const fixture = show(TranscriptPreviewComponent, { transcript: 'hello' });
    expect(button(fixture, 'confirm')?.textContent).toContain('Review the price');
  });

  it('tells the owner that the recording was cut', () => {
    const fixture = show(TranscriptPreviewComponent, { transcript: 'hello' });
    expect(text(fixture)).not.toContain('was cut');
    set(fixture, { cut: true });
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain('was cut');
  });

  it('shows markup and commands as plain text', () => {
    const fixture = show(TranscriptPreviewComponent, {
      transcript: '/task <img src=x onerror=alert(1)>',
    });
    expect(fixture.nativeElement.querySelector('img')).toBeNull();
    expect(text(fixture)).toContain('Spoken commands are not carried out');
  });

  it('cannot send empty text or while busy, and shows a new transcript', () => {
    const fixture = show(TranscriptPreviewComponent, { transcript: 'one' });
    const discard = vi.fn();
    fixture.componentInstance.discard.subscribe(discard);
    type(fixture, '   ');
    expect(button(fixture, 'confirm')?.disabled).toBe(true);
    button(fixture, 'discard')?.click();
    expect(discard).toHaveBeenCalledOnce();
    set(fixture, { transcript: 'two', busy: true });
    expect(fixture.nativeElement.querySelector('textarea').value).toBe('two');
    expect(button(fixture, 'confirm')?.disabled).toBe(true);
  });
});

describe('DeviceProblemComponent', () => {
  it('shows nothing without a problem', () => {
    expect(text(show(DeviceProblemComponent, { problem: null })).trim()).toBe('');
  });

  it('never offers another microphone and retries only by a press', () => {
    const cases: [DeviceProblem, 'none' | 'disabled' | 'enabled'][] = [
      ['removed', 'disabled'], ['changed', 'none'], ['busy', 'enabled'],
      ['stalled', 'enabled'], ['muted', 'enabled'], ['unavailable', 'enabled'],
    ];
    for (const [problem, expected] of cases) {
      const fixture = show(DeviceProblemComponent, { problem });
      const retry = vi.fn();
      fixture.componentInstance.retry.subscribe(retry);
      const press = fixture.nativeElement.querySelector('button') as HTMLButtonElement | null;
      expect(press ? (press.disabled ? 'disabled' : 'enabled') : 'none').toBe(expected);
      expect(retry).not.toHaveBeenCalled();
      press?.click();
      expect(retry).toHaveBeenCalledTimes(expected === 'enabled' ? 1 : 0);
      expect(text(fixture)).toContain('No other microphone is used');
    }
  });
});
