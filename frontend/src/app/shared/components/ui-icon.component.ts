import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

export type IconName =
  | 'chat'
  | 'search'
  | 'tasks'
  | 'code'
  | 'shield'
  | 'folder'
  | 'settings'
  | 'plus'
  | 'menu'
  | 'sidebar'
  | 'panel-right'
  | 'stop'
  | 'reset'
  | 'send'
  | 'copy'
  | 'check'
  | 'x'
  | 'alert'
  | 'lock'
  | 'mic'
  | 'logout'
  | 'sun'
  | 'moon'
  | 'monitor'
  | 'refresh'
  | 'external'
  | 'chevron-down'
  | 'chevron-up'
  | 'chevron-right'
  | 'keyboard'
  | 'sparkles'
  | 'file'
  | 'eye'
  | 'eye-off'
  | 'info'
  | 'activity'
  | 'cpu'
  | 'bot';

@Component({
  selector: 'ai-icon',
  standalone: true,
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="ai-icon" [attr.aria-hidden]="ariaHidden()" [attr.aria-label]="ariaLabel() || null">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        @switch (name()) {
          @case ('chat') { <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /> }
          @case ('search') { <circle cx="11" cy="11" r="8" /><path d="m21 21-4.3-4.3" /> }
          @case ('tasks') { <rect x="3" y="4" width="18" height="16" rx="2" /><path d="m9 12 2 2 4-4" /> }
          @case ('code') { <polyline points="16 18 22 12 16 6" /><polyline points="8 6 2 12 8 18" /> }
          @case ('shield') { <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" /><path d="m9 12 2 2 4-4" /> }
          @case ('folder') { <path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" /> }
          @case ('settings') { <circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" /> }
          @case ('plus') { <path d="M12 5v14M5 12h14" /> }
          @case ('menu') { <path d="M4 6h16M4 12h16M4 18h16" /> }
          @case ('sidebar') { <rect x="3" y="3" width="18" height="18" rx="2" /><path d="M9 3v18" /> }
          @case ('panel-right') { <rect x="3" y="3" width="18" height="18" rx="2" /><path d="M15 3v18" /> }
          @case ('stop') { <polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2" /><rect x="9" y="9" width="6" height="6" fill="currentColor" /> }
          @case ('reset') { <path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5" /> }
          @case ('send') { <path d="m22 2-7 20-4-9-9-4Z" /><path d="M22 2 11 13" /> }
          @case ('copy') { <rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /> }
          @case ('check') { <polyline points="20 6 9 17 4 12" /> }
          @case ('x') { <path d="M18 6 6 18M6 6l12 12" /> }
          @case ('alert') { <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" /><path d="M12 9v4M12 17h.01" /> }
          @case ('lock') { <rect x="3" y="11" width="18" height="11" rx="2" /><path d="M7 11V7a5 5 0 0 1 10 0v4" /> }
          @case ('mic') { <rect x="9" y="2" width="6" height="11" rx="3" /><path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3" /> }
          @case ('logout') { <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" /><polyline points="16 17 21 12 16 7" /><path d="M21 12H9" /> }
          @case ('sun') { <circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" /> }
          @case ('moon') { <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" /> }
          @case ('monitor') { <rect x="2" y="3" width="20" height="14" rx="2" /><path d="M8 21h8M12 17v4" /> }
          @case ('refresh') { <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8" /><path d="M21 3v5h-5" /> }
          @case ('external') { <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" /><polyline points="15 3 21 3 21 9" /><path d="M10 14 21 3" /> }
          @case ('chevron-down') { <polyline points="6 9 12 15 18 9" /> }
          @case ('chevron-up') { <polyline points="18 15 12 9 6 15" /> }
          @case ('chevron-right') { <polyline points="9 18 15 12 9 6" /> }
          @case ('keyboard') { <rect x="2" y="4" width="20" height="16" rx="2" /><path d="M6 8h.01M10 8h.01M14 8h.01M18 8h.01M6 12h.01M10 12h.01M14 12h.01M18 12h.01M7 16h10" /> }
          @case ('sparkles') { <path d="m12 3 1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2z" /> }
          @case ('file') { <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /> }
          @case ('eye') { <path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z" /><circle cx="12" cy="12" r="3" /> }
          @case ('eye-off') { <path d="M9.88 9.88a3 3 0 1 0 4.24 4.24" /><path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c7 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68" /><path d="M6.61 6.61A13.526 13.526 0 0 0 2 12s3 7 10 7a9.74 9.74 0 0 0 5.39-1.61" /><line x1="2" x2="22" y1="2" y2="22" /> }
          @case ('info') { <circle cx="12" cy="12" r="10" /><path d="M12 16v-4" /><path d="M12 8h.01" /> }
          @case ('activity') { <path d="M22 12h-4l-3 9L9 3l-3 9H2" /> }
          @case ('cpu') { <rect x="4" y="4" width="16" height="16" rx="2" /><rect x="9" y="9" width="6" height="6" /><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2" /> }
          @case ('bot') { <rect x="3" y="11" width="18" height="10" rx="2" /><circle cx="12" cy="5" r="2" /><path d="M12 7v4M8 16h.01M16 16h.01" /> }
        }
      </svg>
    </span>
  `,
})
export class UiIconComponent {
  readonly name = input.required<IconName>();
  readonly ariaLabel = input<string>('');
  protected ariaHidden(): string | null {
    return this.ariaLabel() ? null : 'true';
  }
}
