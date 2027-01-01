import { Injectable } from '@angular/core';
import { decode, encode } from './signing';

/** What this browser keeps. The private key can sign but can never be read, not even by this page. */
export interface Device {
  key: CryptoKey;
  passkey: string;
  counter: number;
  /** The laptop has told this phone that Emergency Stop works from here (Stage 3). */
  stop?: boolean;
}

const NAME = 'studio-phone';
const STORE = 'device';

function done<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function store<T>(mode: IDBTransactionMode, work: (items: IDBObjectStore) => Promise<T>): Promise<T> {
  const opening = indexedDB.open(NAME, 1);
  opening.onupgradeneeded = () => opening.result.createObjectStore(STORE);
  const database = await done(opening);
  try {
    const transaction = database.transaction(STORE, mode, { durability: 'strict' });
    const finished = new Promise<void>((resolve, reject) => {
      transaction.oncomplete = () => resolve();
      transaction.onabort = () => reject(transaction.error);
    });
    const [result] = await Promise.all([work(transaction.objectStore(STORE)), finished]);
    return result;
  } finally {
    database.close();
  }
}

@Injectable({ providedIn: 'root' })
export class DeviceService {
  load(): Promise<Device | undefined> {
    return store('readonly', (items) => done<Device | undefined>(items.get(STORE)));
  }

  save(device: Device): Promise<unknown> {
    return store('readwrite', (items) => done(items.put(device, STORE)));
  }

  forget(): Promise<unknown> {
    return store('readwrite', (items) => done(items.clear()));
  }

  /** Kept with the key, so that it is there without a session and goes away with the phone. */
  rememberStop(ready: boolean): Promise<void> {
    return store('readwrite', async (items) => {
      const device = await done<Device | undefined>(items.get(STORE));
      if (device) await done(items.put({ ...device, stop: ready }, STORE));
    });
  }

  /** Raise the counter and save it before it is used, so that no value is ever used twice. */
  next(): Promise<{ key: CryptoKey; counter: number }> {
    return store('readwrite', async (items) => {
      const device = await done<Device | undefined>(items.get(STORE));
      if (!device) throw new Error('This phone is not paired.');
      const counter = device.counter + 1;
      await done(items.put({ ...device, counter }, STORE));
      return { key: device.key, counter };
    });
  }

  async newKey(): Promise<{ key: CryptoKey; point: string }> {
    const pair = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign', 'verify']);
    return { key: pair.privateKey, point: encode(await crypto.subtle.exportKey('raw', pair.publicKey)) };
  }

  async sign(key: CryptoKey, text: Uint8Array<ArrayBuffer>): Promise<string> {
    return encode(await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, key, text));
  }

  /** Fingerprint, face or screen lock is always required. */
  async createPasskey(challenge: string, user: string): Promise<{
    passkey: string; client_data: string; authenticator_data: string;
  }> {
    const made = (await navigator.credentials.create({
      publicKey: {
        rp: { id: location.hostname, name: 'Studio' },
        user: { id: decode(user), name: 'owner', displayName: 'Studio owner' },
        challenge: decode(challenge),
        pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
        authenticatorSelection: { authenticatorAttachment: 'platform', userVerification: 'required' },
        attestation: 'none',
        timeout: 60_000,
      },
    })) as PublicKeyCredential;
    const response = made.response as AuthenticatorAttestationResponse;
    return {
      passkey: encode(made.rawId),
      client_data: encode(response.clientDataJSON),
      authenticator_data: encode(response.getAuthenticatorData()),
    };
  }

  async usePasskey(challenge: string, passkey: string): Promise<{
    credential: string; client_data: string; authenticator_data: string; signature: string;
  }> {
    const used = (await navigator.credentials.get({
      publicKey: {
        rpId: location.hostname,
        challenge: decode(challenge),
        allowCredentials: [{ type: 'public-key', id: decode(passkey), transports: ['internal'] }],
        userVerification: 'required',
        timeout: 60_000,
      },
    })) as PublicKeyCredential;
    const response = used.response as AuthenticatorAssertionResponse;
    return {
      credential: encode(used.rawId),
      client_data: encode(response.clientDataJSON),
      authenticator_data: encode(response.authenticatorData),
      signature: encode(response.signature),
    };
  }
}
