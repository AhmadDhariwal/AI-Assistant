import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it } from 'vitest';
import { UiMarkdownComponent } from './ui-markdown.component';

describe('UiMarkdownComponent XSS defense', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [UiMarkdownComponent],
    }).compileComponents();
  });

  it('never injects executable tags or unsafe href attributes', () => {
    const fixture = TestBed.createComponent(UiMarkdownComponent);
    fixture.componentRef.setInput(
      'content',
      '<script>window.__xss=1</script> <img src=x onerror="window.__xss=2"> [bad](javascript:alert(1)) [ok](https://peps.python.org/pep-0695/)',
    );
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('script')).toBeNull();
    expect(el.querySelector('img')).toBeNull();
    const anchors = Array.from(el.querySelectorAll('a'));
    expect(anchors.length).toBe(1);
    expect(anchors[0].getAttribute('href')).toBe('https://peps.python.org/pep-0695/');
    expect(anchors[0].getAttribute('rel')).toBe('noopener noreferrer');
  });
});
