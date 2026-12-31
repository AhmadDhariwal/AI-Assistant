import { ApiError } from './api.models';
import { generateIdempotencyKey } from '../utils/format.util';

/**
 * Gives one user action its own key. Only a lost reply is sent again, once, with the same key,
 * so the laptop returns the first result. An answer from the laptop is never retried here.
 */
export async function withActionKey<T>(send: (key: string) => Promise<T>): Promise<T> {
  const key = generateIdempotencyKey();
  try {
    return await send(key);
  } catch (err) {
    const cancelled = (err as { name?: string } | null)?.name === 'AbortError';
    if (err instanceof ApiError || cancelled) throw err;
    return send(key);
  }
}
