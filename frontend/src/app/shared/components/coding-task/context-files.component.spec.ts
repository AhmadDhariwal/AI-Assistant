import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { ContextFilesComponent } from './context-files.component';

describe('ContextFilesComponent', () => {
  it('shows every file, its size and role, and why a file is not sent', () => {
    const fixture = TestBed.createComponent(ContextFilesComponent);
    fixture.componentRef.setInput('tokens', 339);
    fixture.componentRef.setInput('files', [
      { path: 'a.py', role: 'editable', size_bytes: 396, sha256: 'x', included: true, reason: '' },
      { path: 'test_a.py', role: 'read_only', size_bytes: 90_000, sha256: 'y', included: false, reason: 'does not fit' },
    ]);
    fixture.detectChanges();
    const rows = [...fixture.nativeElement.querySelectorAll('li')].map((row: HTMLElement) =>
      row.textContent!.replace(/\s+/g, ' ').trim(),
    );
    expect(fixture.nativeElement.textContent).toContain('1 of 2');
    expect(rows[0]).toContain('a.py · may be changed · 396 B · sent in full');
    expect(rows[1]).toContain('test, read only');
    expect(rows[1]).toContain('not sent: does not fit');
  });
});
