import { afterEach, describe, expect, it } from 'vitest';
import { lockBodyScroll, resetBodyScrollLock, unlockBodyScroll } from './body-scroll-lock';

describe('body-scroll-lock', () => {
  afterEach(() => {
    resetBodyScrollLock();
  });

  it('uses reference-counted CSS class toggling with zero inline style writes', () => {
    expect(document.body.classList.contains('ai-scroll-locked')).toBe(false);
    expect(document.body.getAttribute('style')).toBeNull();

    lockBodyScroll();
    expect(document.body.classList.contains('ai-scroll-locked')).toBe(true);
    expect(document.body.getAttribute('style')).toBeNull();

    lockBodyScroll();
    unlockBodyScroll();
    expect(document.body.classList.contains('ai-scroll-locked')).toBe(true);

    unlockBodyScroll();
    expect(document.body.classList.contains('ai-scroll-locked')).toBe(false);

    // Extra unlock is safely ignored
    unlockBodyScroll();
    expect(document.body.classList.contains('ai-scroll-locked')).toBe(false);
  });
});
