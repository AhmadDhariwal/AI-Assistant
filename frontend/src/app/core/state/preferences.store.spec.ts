import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it } from 'vitest';
import { PreferencesStore } from './preferences.store';

const STORAGE_KEY = 'ai_assistant_ui_prefs_v1';

describe('PreferencesStore theme defaults & persistence', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
    TestBed.resetTestingModule();
  });

  it('defaults to light theme on fresh installations with empty localStorage', () => {
    TestBed.configureTestingModule({});
    const prefs = TestBed.inject(PreferencesStore);
    TestBed.flushEffects();

    expect(prefs.prefs().theme).toBe('light');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(localStorage.getItem(STORAGE_KEY)).toContain('"theme":"light"');
  });

  it('preserves an existing saved dark theme preference', () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ theme: 'dark' }));
    TestBed.configureTestingModule({});
    const prefs = TestBed.inject(PreferencesStore);
    TestBed.flushEffects();

    expect(prefs.prefs().theme).toBe('dark');
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
  });

  it('preserves an existing saved system theme preference', () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ theme: 'system' }));
    TestBed.configureTestingModule({});
    const prefs = TestBed.inject(PreferencesStore);
    TestBed.flushEffects();

    expect(prefs.prefs().theme).toBe('system');
    expect(document.documentElement.getAttribute('data-theme')).toBe('system');
  });
});
