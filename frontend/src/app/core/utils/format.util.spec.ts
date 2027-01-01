import { describe, expect, it } from 'vitest';
import { formatBytes, formatMicroUsd, parseUnifiedDiff } from './format.util';

describe('format.util', () => {
  it('formats micro-USD accurately with fixed decimals', () => {
    expect(formatMicroUsd(27_000_000, 2)).toBe('$27.00');
    expect(formatMicroUsd(3_000_000, 2)).toBe('$3.00');
    expect(formatMicroUsd(1_570, 6)).toBe('$0.001570');
    expect(formatMicroUsd(0, 6)).toBe('$0.000000');
  });

  it('formats byte sizes cleanly', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(25_438)).toBe('24.8 KB');
    expect(formatBytes(2 * 1024 * 1024)).toBe('2.00 MB');
  });

  it('parses unified diffs safely into typed lines', () => {
    const diff = [
      '@@ -10,2 +10,3 @@',
      ' def f(x):',
      '-    return x',
      '+    if x < 0: return 0',
      '+    return x',
    ].join('\n');
    const lines = parseUnifiedDiff(diff);
    expect(lines.map((l) => l.kind)).toEqual(['hunk', 'context', 'del', 'add', 'add']);
    expect(lines[2].oldNum).toBe('11');
    expect(lines[3].newNum).toBe('11');
    expect(lines[4].newNum).toBe('12');
  });
});
