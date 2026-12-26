/** Text and encodings that src/ai_assistant/remote/webauthn.py checks byte for byte. */

export type Json = null | boolean | number | string | Json[] | { [name: string]: Json };
export type JsonObject = { [name: string]: Json };

export function encode(content: ArrayBuffer | Uint8Array): string {
  const bytes = content instanceof Uint8Array ? content : new Uint8Array(content);
  return btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
}

export function decode(value: string): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(atob(value.replaceAll('-', '+').replaceAll('_', '/')), (c) => c.charCodeAt(0));
}

/** JSON with sorted names and no spaces. Only ASCII names and whole numbers can be signed. */
export function canonical(value: Json): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value !== null && typeof value === 'object') {
    const names = Object.keys(value).sort();
    return `{${names.map((name) => `${JSON.stringify(name)}:${canonical(value[name])}`).join(',')}}`;
  }
  if (typeof value === 'number' && !Number.isSafeInteger(value)) throw new Error('This number cannot be signed.');
  return JSON.stringify(value);
}

export function signedText(
  origin: string, operation: string, params: JsonObject, body: JsonObject | null,
  binding: string, nonce: string, counter: number,
): Uint8Array<ArrayBuffer> {
  // The empty place is for an Idempotency-Key. No operation in this stage uses one.
  return new TextEncoder().encode(
    canonical(['studio-remote-v1', origin, operation, params, body, null, binding, nonce, counter]),
  ) as Uint8Array<ArrayBuffer>;
}
