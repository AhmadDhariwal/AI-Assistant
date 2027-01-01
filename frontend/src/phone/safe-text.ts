/** Pure-TypeScript safe Markdown AST parser and display helpers for the phone page.
 * Zero innerHTML, zero bypassSecurityTrustHtml, zero Studio imports.
 */

export type InlineNode =
  | { kind: 'text'; value: string }
  | { kind: 'code'; value: string }
  | { kind: 'bold'; value: string }
  | { kind: 'italic'; value: string }
  | { kind: 'link'; label: string; href: string };

export type MarkdownBlock =
  | { kind: 'heading'; level: 1 | 2 | 3 | 4; inlines: InlineNode[] }
  | { kind: 'paragraph'; lines: InlineNode[][] }
  | { kind: 'code'; language: string; content: string }
  | { kind: 'list'; ordered: boolean; items: InlineNode[][] }
  | { kind: 'blockquote'; lines: InlineNode[][] };

/** Only strictly parsed https: URLs without control characters become clickable links. */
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
    if (src[i] === '`') {
      const end = src.indexOf('`', i + 1);
      if (end > i + 1) {
        flush();
        nodes.push({ kind: 'code', value: src.slice(i + 1, end) });
        i = end + 1;
        continue;
      }
    }
    if (src[i] === '[') {
      const match = /^\[([^\]\n]{1,160})\]\(([^)\s]{1,1024})\)/.exec(src.slice(i));
      if (match) {
        flush();
        if (isSafeHttpsUrl(match[2])) {
          nodes.push({ kind: 'link', label: match[1], href: match[2].trim() });
        } else {
          nodes.push({ kind: 'text', value: `${match[1]} (${match[2]})` });
        }
        i += match[0].length;
        continue;
      }
    }
    if (src.startsWith('**', i)) {
      const end = src.indexOf('**', i + 2);
      if (end > i + 2) {
        flush();
        nodes.push({ kind: 'bold', value: src.slice(i + 2, end) });
        i = end + 2;
        continue;
      }
    }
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
    const trimmed = line.trimStart();
    if (trimmed.startsWith('```')) {
      const lang = trimmed.slice(3).trim().replace(/[^A-Za-z0-9_+#.-]/g, '').slice(0, 24);
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trimStart().startsWith('```')) {
        codeLines.push(lines[i++]);
      }
      if (i < lines.length) i++;
      blocks.push({ kind: 'code', language: lang || 'text', content: codeLines.join('\n') });
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    const heading = /^(#{1,4})\s+(.*)$/.exec(trimmed);
    if (heading) {
      blocks.push({
        kind: 'heading',
        level: heading[1].length as 1 | 2 | 3 | 4,
        inlines: parseInlineMarkdown(heading[2]),
      });
      i++;
      continue;
    }
    if (trimmed.startsWith('> ')) {
      const quoteLines: InlineNode[][] = [];
      while (i < lines.length && lines[i].trimStart().startsWith('> ')) {
        quoteLines.push(parseInlineMarkdown(lines[i++].trimStart().slice(2)));
      }
      blocks.push({ kind: 'blockquote', lines: quoteLines });
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: InlineNode[][] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(parseInlineMarkdown(lines[i++].replace(/^\s*[-*]\s+/, '')));
      }
      blocks.push({ kind: 'list', ordered: false, items });
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: InlineNode[][] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(parseInlineMarkdown(lines[i++].replace(/^\s*\d+[.)]\s+/, '')));
      }
      blocks.push({ kind: 'list', ordered: true, items });
      continue;
    }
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
      paraLines.push(parseInlineMarkdown(lines[i++]));
    }
    blocks.push({ kind: 'paragraph', lines: paraLines });
  }
  return blocks;
}

export function formatMicroUsd(microUsd: number): string {
  const dollars = Math.max(0, microUsd) / 1_000_000;
  return `$${dollars.toFixed(dollars < 0.01 && dollars > 0 ? 4 : 2)}`;
}

export function formatDuration(seconds: number): string {
  const safe = Math.max(0, Math.round(seconds));
  const parts = [Math.floor(safe / 3600), Math.floor(safe / 60) % 60, safe % 60];
  return parts.map((part) => String(part).padStart(2, '0')).join(':');
}

export function formatClockTime(epochMs: number): string {
  const date = new Date(epochMs);
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
}
