/**
 * One fixed kind of QR code: version 5, error level M, byte mode, mask 0. It holds up to 84 bytes,
 * enough for the pairing address, so no further package is needed.
 */
export const QR_SIZE = 37;
const DATA_BYTES = 86;
const BLOCKS = 2;
const CHECK_BYTES = 24;
const FORMAT = 0x5412; // Level M, mask 0, with its check bits.

const EXP: number[] = [];
const LOG: number[] = [];
for (let power = 0, value = 1; power < 255; power++) {
  EXP[power] = value;
  LOG[value] = power;
  value = value & 0x80 ? (value << 1) ^ 0x11d : value << 1;
}
const times = (a: number, b: number): number => (a && b ? EXP[(LOG[a] + LOG[b]) % 255] : 0);

/** Reed-Solomon check bytes. */
function check(data: number[]): number[] {
  let generator = [1];
  for (let power = 0; power < CHECK_BYTES; power++) {
    generator = [...generator, 0].map((value, i) => value ^ (i ? times(generator[i - 1], EXP[power]) : 0));
  }
  const rest = [...data, ...Array<number>(CHECK_BYTES).fill(0)];
  for (let i = 0; i < data.length; i++) {
    const factor = rest[i];
    generator.forEach((value, j) => (rest[i + j] ^= times(value, factor)));
  }
  return rest.slice(data.length);
}

function codewords(text: string): number[] {
  const content = [...new TextEncoder().encode(text)];
  if (content.length > DATA_BYTES - 2) throw new Error('Too long for this QR code.');
  // Mode 4 (bytes) and the length, moved by half a byte, then the fixed filling.
  const half = [4, content.length >> 4, content.length & 15, ...content.flatMap((byte) => [byte >> 4, byte & 15]), 0];
  const data: number[] = [];
  for (let i = 0; i < half.length; i += 2) data.push((half[i] << 4) | half[i + 1]);
  for (let filler = 0xec; data.length < DATA_BYTES; filler ^= 0xec ^ 0x11) data.push(filler);
  const size = DATA_BYTES / BLOCKS;
  const blocks = Array.from({ length: BLOCKS }, (_, i) => data.slice(i * size, (i + 1) * size));
  const mix = (parts: number[][]) => parts[0].flatMap((_, i) => parts.map((part) => part[i]));
  return [...mix(blocks), ...mix(blocks.map(check))];
}

/** Rows of dark (true) and light modules, without the quiet zone. */
export function qrModules(text: string): boolean[][] {
  const grid = Array.from({ length: QR_SIZE }, () => Array<boolean | null>(QR_SIZE).fill(null));
  const square = (row: number, column: number, reach: number, dark: (ring: number) => boolean) => {
    for (let r = -reach; r <= reach; r++) {
      for (let c = -reach; c <= reach; c++) {
        if (grid[row + r]?.[column + c] !== undefined) {
          grid[row + r][column + c] = dark(Math.max(Math.abs(r), Math.abs(c)));
        }
      }
    }
  };
  const last = QR_SIZE - 1;
  for (const [row, column] of [[3, 3], [3, last - 3], [last - 3, 3]]) square(row, column, 4, (ring) => ring !== 2 && ring !== 4);
  square(last - 6, last - 6, 2, (ring) => ring !== 1);
  for (let i = 8; i < QR_SIZE - 8; i++) grid[6][i] = grid[i][6] = i % 2 === 0;
  for (let bit = 0; bit < 15; bit++) {
    const dark = ((FORMAT >> bit) & 1) === 1;
    const near = bit < 6 ? bit : bit < 8 ? bit + 1 : -1;
    if (near >= 0) grid[near][8] = dark;
    else grid[8][bit === 8 ? 7 : 14 - bit] = dark;
    if (bit < 8) grid[8][last - bit] = dark;
    else grid[last - 14 + bit][8] = dark;
  }
  grid[last - 7][8] = true;

  const bits = codewords(text).flatMap((byte) => [7, 6, 5, 4, 3, 2, 1, 0].map((shift) => (byte >> shift) & 1));
  let next = 0;
  let up = true;
  for (let right = last; right > 0; right -= 2, up = !up) {
    if (right === 6) right = 5; // The timing column is skipped.
    for (let step = 0; step < QR_SIZE; step++) {
      const row = up ? last - step : step;
      for (const column of [right, right - 1]) {
        if (grid[row][column] === null) grid[row][column] = (bits[next++] ?? 0) === 1 !== ((row + column) % 2 === 0);
      }
    }
  }
  return grid as boolean[][];
}

/** One SVG path, so that no inline style is needed. */
export function qrPath(text: string): string {
  return qrModules(text)
    .flatMap((row, y) => row.map((dark, x) => (dark ? `M${x} ${y}h1v1h-1z` : '')))
    .join('');
}
