export function formatMicroUsd(microUsd: number, decimals = 6): string {
  const safe = Number.isFinite(microUsd) ? microUsd : 0;
  return '$' + (safe / 1_000_000).toFixed(decimals);
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function formatShortSha(digest: string | null | undefined, length = 12): string {
  if (!digest) return '—';
  return digest.slice(0, length);
}

export function parseCsv(value: string): string[] {
  return String(value ?? '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}

export interface DiffLine {
  kind: 'context' | 'add' | 'del' | 'hunk' | 'meta';
  oldNum: string;
  newNum: string;
  sign: string;
  text: string;
}

/**
 * Pure line-by-line unified diff parser for untrusted diff strings.
 * Renders safely via Angular template interpolation (zero innerHTML).
 */
export function parseUnifiedDiff(raw: string): DiffLine[] {
  const lines = String(raw ?? '').replace(/\r\n/g, '\n').split('\n');
  const out: DiffLine[] = [];
  let oldLine = 0;
  let newLine = 0;

  for (const line of lines) {
    if (line.startsWith('@@')) {
      const m = /^@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@/.exec(line);
      if (m) {
        oldLine = Number(m[1]);
        newLine = Number(m[2]);
      }
      out.push({ kind: 'hunk', oldNum: '', newNum: '', sign: '', text: line });
    } else if (line.startsWith('+++') || line.startsWith('---') || line.startsWith('diff ')) {
      out.push({ kind: 'meta', oldNum: '', newNum: '', sign: '', text: line });
    } else if (line.startsWith('+')) {
      out.push({ kind: 'add', oldNum: '', newNum: String(newLine++), sign: '+', text: line.slice(1) });
    } else if (line.startsWith('-')) {
      out.push({ kind: 'del', oldNum: String(oldLine++), newNum: '', sign: '-', text: line.slice(1) });
    } else {
      const text = line.startsWith(' ') ? line.slice(1) : line;
      out.push({
        kind: 'context',
        oldNum: oldLine > 0 ? String(oldLine++) : '',
        newNum: newLine > 0 ? String(newLine++) : '',
        sign: ' ',
        text,
      });
    }
  }
  return out;
}

export function generateIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}
