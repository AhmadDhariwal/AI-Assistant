import {
  ApplicationRef,
  EnvironmentInjector,
  Injectable,
  InjectionToken,
  Injector,
  Type,
  createComponent,
  inject,
} from '@angular/core';
import { Observable, Subject } from 'rxjs';
import { lockBodyScroll, unlockBodyScroll } from '../../core/utils/body-scroll-lock';

export const UI_DIALOG_DATA = new InjectionToken<unknown>('UI_DIALOG_DATA');

export interface UiDialogConfig<D = unknown> {
  data?: D;
}

export class UiDialogRef<R = unknown> {
  private readonly closedSubject = new Subject<R | undefined>();
  private closedFlag = false;

  readonly closed: Observable<R | undefined> = this.closedSubject.asObservable();

  constructor(private readonly teardown: () => void) {}

  close(result?: R): void {
    if (this.closedFlag) return;
    this.closedFlag = true;
    this.teardown();
    this.closedSubject.next(result);
    this.closedSubject.complete();
  }
}

/**
 * Lightweight, accessible modal dialog service using strictly external CSS classes.
 * Avoids runtime inline-style writes so strict `style-src 'self'` CSP reports 0 violations.
 */
@Injectable({ providedIn: 'root' })
export class UiDialogService {
  private readonly appRef = inject(ApplicationRef);
  private readonly environmentInjector = inject(EnvironmentInjector);
  private readonly parentInjector = inject(Injector);

  open<R = unknown, D = unknown>(
    component: Type<unknown>,
    config?: UiDialogConfig<D>,
  ): UiDialogRef<R> {
    const previousFocus =
      typeof document !== 'undefined' && document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;

    const backdrop = document.createElement('div');
    backdrop.className = 'ai-modal-backdrop';

    const pane = document.createElement('div');
    pane.className = 'ai-modal-pane';
    backdrop.appendChild(pane);

    let onKeydown: ((event: KeyboardEvent) => void) | null = null;
    let onBackdropClick: ((event: MouseEvent) => void) | null = null;

    let compRef: ReturnType<typeof createComponent> | null = null;
    const dialogRef = new UiDialogRef<R>(() => {
      if (onKeydown) {
        document.removeEventListener('keydown', onKeydown, true);
        onKeydown = null;
      }
      if (onBackdropClick) {
        backdrop.removeEventListener('click', onBackdropClick);
        onBackdropClick = null;
      }
      if (compRef) {
        this.appRef.detachView(compRef.hostView);
        compRef.destroy();
        compRef = null;
      }
      backdrop.remove();
      unlockBodyScroll();
      if (previousFocus && previousFocus.isConnected) {
        previousFocus.focus();
      }
    });

    const elementInjector = Injector.create({
      parent: this.parentInjector,
      providers: [
        { provide: UiDialogRef, useValue: dialogRef },
        { provide: UI_DIALOG_DATA, useValue: config?.data ?? null },
      ],
    });

    compRef = createComponent(component, {
      environmentInjector: this.environmentInjector,
      elementInjector,
      hostElement: pane,
    });
    this.appRef.attachView(compRef.hostView);
    compRef.changeDetectorRef.detectChanges();

    onBackdropClick = (event: MouseEvent) => {
      if (event.target === backdrop) {
        dialogRef.close(undefined);
      }
    };
    backdrop.addEventListener('click', onBackdropClick);

    onKeydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        dialogRef.close(undefined);
        return;
      }
      if (event.key === 'Tab') {
        const focusables = Array.from(
          pane.querySelectorAll<HTMLElement>(
            'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((el) => el.offsetParent !== null);
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener('keydown', onKeydown, true);

    lockBodyScroll();
    document.body.appendChild(backdrop);

    queueMicrotask(() => {
      const target = pane.querySelector<HTMLElement>('[data-autofocus]') ?? pane.querySelector<HTMLElement>(
        'input:not([disabled]), textarea:not([disabled]), select:not([disabled]), button:not([disabled])',
      );
      target?.focus();
    });

    return dialogRef;
  }
}
