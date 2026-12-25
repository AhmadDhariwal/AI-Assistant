/**
 * Pure-TypeScript safe Markdown AST parser and strict URL validator.
 * Zero innerHTML, zero bypassSecurityTrustHtml, zero executable content.
 */

export type InlineNode =
  | { kind: 'text'; value: string }
  | { kind: 'code'; value: string }
  | { kind: 'bold'; value: string }
  | { kind: 'italic'; value: string }
  | { kind: 'link'; label: string; href: string }
  | { kind: 'citation'; id: string };

export type MarkdownBlock =
  | { kind: 'heading'; level: 1 | 2 | 3 | 4; inlines: InlineNode[] }
  | { kind: 'paragraph'; lines: InlineNode[][] }
  | { kind: 'code'; language: string; content: string }
  | { kind: 'list'; ordered: boolean; items: InlineNode[][] }
  | { kind: 'blockquote'; lines: InlineNode[][] };

/**
 * Only strictly parsed https: URLs without control characters are allowed as links.
 * Rejects javascript:, data:, vbscript:, file:, http:, and protocol-relative URLs.
 */
export function isSafeHttpsUrl(raw: string | null | undefined): raw is string {
  if (!raw || typeof raw !== 'string') return false;
  const trimmed = raw.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return false;
  if (!trimmed.toLowerCase().startsWith('https://')) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'https:' && parsed.hostname.length > 0;
  } catch {
    return false;
  }
}

export function parseInlineMarkdown(input: string): InlineNode[] {
  const src = String(input ?? '');
  const nodes: InlineNode[] = [];
  let plain = '';
  let i = 0;

  const flush = (): void => {
    if (plain) {
      nodes.push({ kind: 'text', value: plain });
      plain = '';
    }
  };

  while (i < src.length) {
    // Inline code `...`
    if (src[i] === '`') {
      const end = src.indexOf('`', i + 1);
      if (end > i + 1) {
        flush();
        nodes.push({ kind: 'code', value: src.slice(i + 1, end) });
        i = end + 1;
        continue;
      }
    }

    // Citation pill [src-1]
    if (src[i] === '[') {
      const citeMatch = /^\[(src-\d+[a-z0-9_-]*)\]/i.exec(src.slice(i));
      if (citeMatch) {
        flush();
        nodes.push({ kind: 'citation', id: citeMatch[1] });
        i += citeMatch[0].length;
        continue;
      }

      // Markdown link [label](url) — only https:// becomes clickable
      const linkMatch = /^\[([^\]\n]{1,160})\]\(([^)\s]{1,1024})\)/.exec(src.slice(i));
      if (linkMatch) {
        flush();
        const label = linkMatch[1];
        const candidateUrl = linkMatch[2];
        if (isSafeHttpsUrl(candidateUrl)) {
          nodes.push({ kind: 'link', label, href: candidateUrl.trim() });
        } else {
          nodes.push({ kind: 'text', value: `${label} (${candidateUrl})` });
        }
        i += linkMatch[0].length;
        continue;
      }
    }

    // Bold **...**
    if (src.startsWith('**', i)) {
      const end = src.indexOf('**', i + 2);
      if (end > i + 2) {
        flush();
        nodes.push({ kind: 'bold', value: src.slice(i + 2, end) });
        i = end + 2;
        continue;
      }
    }

    // Italic *...* (single asterisk not followed by space or another asterisk)
    if (src[i] === '*' && src[i + 1] !== '*' && src[i + 1] !== ' ' && i + 1 < src.length) {
      const end = src.indexOf('*', i + 1);
      if (end > i + 1 && src[end - 1] !== ' ') {
        flush();
        nodes.push({ kind: 'italic', value: src.slice(i + 1, end) });
        i = end + 1;
        continue;
      }
    }

    plain += src[i++];
  }

  flush();
  return nodes;
}

export function parseMarkdown(text: string): MarkdownBlock[] {
  const lines = String(text ?? '').replace(/\r\n/g, '\n').split('\n');
  const blocks: MarkdownBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmedStart = line.trimStart();

    // Fenced code block
    if (trimmedStart.startsWith('```')) {
      const lang = trimmedStart.slice(3).trim().replace(/[^A-Za-z0-9_+#.-]/g, '').slice(0, 24);
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trimStart().startsWith('```')) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      blocks.push({ kind: 'code', language: lang || 'text', content: codeLines.join('\n') });
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i++;
      continue;
    }

    // Heading #..####
    const headingMatch = /^(#{1,4})\s+(.*)$/.exec(trimmedStart);
    if (headingMatch) {
      blocks.push({
        kind: 'heading',
        level: headingMatch[1].length as 1 | 2 | 3 | 4,
        inlines: parseInlineMarkdown(headingMatch[2]),
      });
      i++;
      continue;
    }

    // Blockquote
    if (trimmedStart.startsWith('> ')) {
      const quoteLines: InlineNode[][] = [];
      while (i < lines.length && lines[i].trimStart().startsWith('> ')) {
        quoteLines.push(parseInlineMarkdown(lines[i].trimStart().slice(2)));
        i++;
      }
      blocks.push({ kind: 'blockquote', lines: quoteLines });
      continue;
    }

    // Unordered list
    if (/^\s*[-*]\s+/.test(line)) {
      const items: InlineNode[][] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(parseInlineMarkdown(lines[i].replace(/^\s*[-*]\s+/, '')));
        i++;
      }
      blocks.push({ kind: 'list', ordered: false, items });
      continue;
    }

    // Ordered list
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: InlineNode[][] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(parseInlineMarkdown(lines[i].replace(/^\s*\d+[.)]\s+/, '')));
        i++;
      }
      blocks.push({ kind: 'list', ordered: true, items });
      continue;
    }

    // Paragraph
    const paraLines: InlineNode[][] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trimStart().startsWith('```') &&
      !/^#{1,4}\s+/.test(lines[i].trimStart()) &&
      !lines[i].trimStart().startsWith('> ') &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i])
    ) {
      paraLines.push(parseInlineMarkdown(lines[i]));
      i++;
    }
    blocks.push({ kind: 'paragraph', lines: paraLines });
  }

  return blocks;
}
