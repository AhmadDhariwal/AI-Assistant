/**
 * Reference-counted body scroll lock using a CSS class (zero inline style writes for strict CSP).
 * Stacked modals and drawers increment/decrement safely without prematurely unlocking scroll.
 */
let bodyScrollLockCount = 0;
const LOCK_CLASS = 'ai-scroll-locked';

export function lockBodyScroll(): void {
  if (typeof document === 'undefined' || !document.body) return;
  if (bodyScrollLockCount === 0) {
    document.body.classList.add(LOCK_CLASS);
  }
  bodyScrollLockCount += 1;
}

export function unlockBodyScroll(): void {
  if (typeof document === 'undefined' || !document.body || bodyScrollLockCount === 0) return;
  bodyScrollLockCount -= 1;
  if (bodyScrollLockCount === 0) {
    document.body.classList.remove(LOCK_CLASS);
  }
}

/** Test-only helper to reset the lock counter cleanly between unit tests. */
export function resetBodyScrollLock(): void {
  bodyScrollLockCount = 0;
  if (typeof document !== 'undefined' && document.body) {
    document.body.classList.remove(LOCK_CLASS);
  }
}
