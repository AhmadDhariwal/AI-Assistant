import { describe, expect, it } from 'vitest';
import { isSafeHttpsUrl, parseMarkdown } from './markdown.util';

describe('markdown.util security & parsing', () => {
  it('allows valid https URLs and rejects unsafe schemes', () => {
    expect(isSafeHttpsUrl('https://docs.python.org/3/')).toBe(true);
    expect(isSafeHttpsUrl('https://peps.python.org/pep-0695/')).toBe(true);

    expect(isSafeHttpsUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeHttpsUrl('data:text/html,<script>alert(1)</script>')).toBe(false);
    expect(isSafeHttpsUrl('vbscript:msgbox(1)')).toBe(false);
    expect(isSafeHttpsUrl('http://insecure.example.com')).toBe(false);
    expect(isSafeHttpsUrl('file:///etc/passwd')).toBe(false);
    expect(isSafeHttpsUrl('//evil.example.com')).toBe(false);
    expect(isSafeHttpsUrl('https://ok.example/\njavascript:alert(1)')).toBe(false);
    expect(isSafeHttpsUrl('')).toBe(false);
    expect(isSafeHttpsUrl(null)).toBe(false);
  });

  it('neutralizes malicious HTML and unsafe markdown links into plain text nodes', () => {
    const xss = '<script>alert(1)</script> <img src=x onerror=alert(1)> [click](javascript:alert(1)) [safe](https://docs.python.org)';
    const blocks = parseMarkdown(xss);
    expect(blocks.length).toBe(1);
    expect(blocks[0].kind).toBe('paragraph');
    if (blocks[0].kind === 'paragraph') {
      const links = blocks[0].lines[0].filter((n) => n.kind === 'link');
      expect(links).toEqual([{ kind: 'link', label: 'safe', href: 'https://docs.python.org' }]);
      const textValues = blocks[0].lines[0]
        .filter((n) => n.kind === 'text')
        .map((n) => n.value)
        .join('');
      expect(textValues).toContain('<script>alert(1)</script>');
      expect(textValues).toContain('javascript:alert(1)');
    }
  });

  it('parses fenced code blocks, headings, lists, blockquotes, and citations', () => {
    const md = [
      '## Summary',
      'PEP 695 simplifies `TypeVar` [src-1].',
      '- **Scoped** parameters',
      '- *Lazy* bounds',
      '> Quoted note',
      '```python',
      'type Vec[T] = list[T]',
      '```',
    ].join('\n');

    const blocks = parseMarkdown(md);
    expect(blocks.map((b) => b.kind)).toEqual(['heading', 'paragraph', 'list', 'blockquote', 'code']);
    const code = blocks[4];
    expect(code.kind === 'code' && code.language).toBe('python');
    expect(code.kind === 'code' && code.content).toBe('type Vec[T] = list[T]');
  });
});
