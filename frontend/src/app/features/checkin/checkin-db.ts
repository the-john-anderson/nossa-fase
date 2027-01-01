import { InjectionToken } from '@angular/core';

import {
  type CheckinEvent,
  type CheckinSnapshot,
  type SyncCheckinEventInput,
} from '../../core/api/models';

export const CHECKIN_DB_NAME = 'nossafase.checkin';
const DB_VERSION = 1;
const META_STORE = 'meta';
const PENDING_STORE = 'pending_events';

export interface CheckinCacheState {
  readonly deviceId: string;
  readonly snapshot: CheckinSnapshot | null;
  readonly deltaEvents: readonly CheckinEvent[];
  readonly pendingEvents: readonly SyncCheckinEventInput[];
  readonly lastSyncAt: string | null;
}

export interface CheckinStorage {
  load(): Promise<CheckinCacheState>;
  saveSnapshot(snapshot: CheckinSnapshot, lastSyncAt: string): Promise<void>;
  saveDeltaEvents(deltaEvents: readonly CheckinEvent[], lastSyncAt: string): Promise<void>;
  enqueueEvent(event: SyncCheckinEventInput): Promise<void>;
  removePendingEvents(eventIds: readonly string[]): Promise<void>;
  clearAll(): Promise<void>;
}

interface MetaEntry {
  readonly key: string;
  readonly value: unknown;
}

function requestAsPromise<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    request.onsuccess = () => {
      resolve(request.result);
    };
    request.onerror = () => {
      reject(request.error ?? new Error('Falha ao acessar o banco local IndexedDB.'));
    };
  });
}

function transactionDone(tx: IDBTransaction): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => {
      resolve();
    };
    tx.onerror = () => {
      reject(tx.error ?? new Error('Falha na transação do IndexedDB.'));
    };
    tx.onabort = () => {
      reject(tx.error ?? new Error('Transação do IndexedDB interrompida.'));
    };
  });
}

function openCheckinDb(): Promise<IDBDatabase> {
  return new Promise<IDBDatabase>((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('IndexedDB indisponível neste ambiente.'));
      return;
    }
    const request = indexedDB.open(CHECKIN_DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(META_STORE)) {
        db.createObjectStore(META_STORE, { keyPath: 'key' });
      }
      if (!db.objectStoreNames.contains(PENDING_STORE)) {
        db.createObjectStore(PENDING_STORE, { keyPath: 'event_id' });
      }
    };
    request.onsuccess = () => {
      resolve(request.result);
    };
    request.onerror = () => {
      reject(request.error ?? new Error('Não foi possível abrir o banco offline de check-in.'));
    };
  });
}

function newDeviceId(): string {
  return `checkin-${globalThis.crypto.randomUUID()}`;
}

export class IndexedDbCheckinStorage implements CheckinStorage {
  private dbPromise: Promise<IDBDatabase> | null = null;

  private db(): Promise<IDBDatabase> {
    this.dbPromise ??= openCheckinDb();
    return this.dbPromise;
  }

  async load(): Promise<CheckinCacheState> {
    const db = await this.db();
    const tx = db.transaction([META_STORE, PENDING_STORE], 'readwrite');
    const meta = tx.objectStore(META_STORE);
    const pendingStore = tx.objectStore(PENDING_STORE);

    const [deviceEntry, snapshotEntry, deltaEntry, lastSyncEntry, pendingRows] = await Promise.all([
      requestAsPromise(meta.get('device_id')) as Promise<MetaEntry | undefined>,
      requestAsPromise(meta.get('snapshot')) as Promise<MetaEntry | undefined>,
      requestAsPromise(meta.get('delta_events')) as Promise<MetaEntry | undefined>,
      requestAsPromise(meta.get('last_sync_at')) as Promise<MetaEntry | undefined>,
      requestAsPromise(pendingStore.getAll()) as Promise<SyncCheckinEventInput[]>,
    ]);

    let deviceId =
      typeof deviceEntry?.value === 'string' && deviceEntry.value.length > 0
        ? deviceEntry.value
        : '';
    if (!deviceId) {
      deviceId = newDeviceId();
      meta.put({ key: 'device_id', value: deviceId });
    }
    await transactionDone(tx);

    const pendingEvents = [...pendingRows].sort((a, b) =>
      a.occurred_at.localeCompare(b.occurred_at),
    );
    return {
      deviceId,
      snapshot: (snapshotEntry?.value as CheckinSnapshot | undefined) ?? null,
      deltaEvents: (deltaEntry?.value as CheckinEvent[] | undefined) ?? [],
      pendingEvents,
      lastSyncAt: typeof lastSyncEntry?.value === 'string' ? lastSyncEntry.value : null,
    };
  }

  async saveSnapshot(snapshot: CheckinSnapshot, lastSyncAt: string): Promise<void> {
    const db = await this.db();
    const tx = db.transaction(META_STORE, 'readwrite');
    const meta = tx.objectStore(META_STORE);
    meta.put({ key: 'snapshot', value: snapshot });
    meta.put({ key: 'delta_events', value: [] });
    meta.put({ key: 'last_sync_at', value: lastSyncAt });
    await transactionDone(tx);
  }

  async saveDeltaEvents(deltaEvents: readonly CheckinEvent[], lastSyncAt: string): Promise<void> {
    const db = await this.db();
    const tx = db.transaction(META_STORE, 'readwrite');
    const meta = tx.objectStore(META_STORE);
    meta.put({ key: 'delta_events', value: [...deltaEvents] });
    meta.put({ key: 'last_sync_at', value: lastSyncAt });
    await transactionDone(tx);
  }

  async enqueueEvent(event: SyncCheckinEventInput): Promise<void> {
    const db = await this.db();
    const tx = db.transaction(PENDING_STORE, 'readwrite');
    tx.objectStore(PENDING_STORE).put(event);
    await transactionDone(tx);
  }

  async removePendingEvents(eventIds: readonly string[]): Promise<void> {
    if (eventIds.length === 0) {
      return;
    }
    const db = await this.db();
    const tx = db.transaction(PENDING_STORE, 'readwrite');
    const store = tx.objectStore(PENDING_STORE);
    for (const id of eventIds) {
      store.delete(id);
    }
    await transactionDone(tx);
  }

  async clearAll(): Promise<void> {
    const db = await this.db();
    const tx = db.transaction([META_STORE, PENDING_STORE], 'readwrite');
    tx.objectStore(META_STORE).clear();
    tx.objectStore(PENDING_STORE).clear();
    await transactionDone(tx);
  }
}

export class MemoryCheckinStorage implements CheckinStorage {
  private deviceId = 'checkin-test-device';
  private snapshot: CheckinSnapshot | null = null;
  private deltaEvents: CheckinEvent[] = [];
  private pending = new Map<string, SyncCheckinEventInput>();
  private lastSyncAt: string | null = null;

  load(): Promise<CheckinCacheState> {
    return Promise.resolve({
      deviceId: this.deviceId,
      snapshot: this.snapshot,
      deltaEvents: [...this.deltaEvents],
      pendingEvents: [...this.pending.values()].sort((a, b) =>
        a.occurred_at.localeCompare(b.occurred_at),
      ),
      lastSyncAt: this.lastSyncAt,
    });
  }

  saveSnapshot(snapshot: CheckinSnapshot, lastSyncAt: string): Promise<void> {
    this.snapshot = snapshot;
    this.deltaEvents = [];
    this.lastSyncAt = lastSyncAt;
    return Promise.resolve();
  }

  saveDeltaEvents(deltaEvents: readonly CheckinEvent[], lastSyncAt: string): Promise<void> {
    this.deltaEvents = [...deltaEvents];
    this.lastSyncAt = lastSyncAt;
    return Promise.resolve();
  }

  enqueueEvent(event: SyncCheckinEventInput): Promise<void> {
    this.pending.set(event.event_id, event);
    return Promise.resolve();
  }

  removePendingEvents(eventIds: readonly string[]): Promise<void> {
    for (const id of eventIds) {
      this.pending.delete(id);
    }
    return Promise.resolve();
  }

  clearAll(): Promise<void> {
    this.snapshot = null;
    this.deltaEvents = [];
    this.pending.clear();
    this.lastSyncAt = null;
    return Promise.resolve();
  }
}

export const CHECKIN_STORAGE = new InjectionToken<CheckinStorage>('CHECKIN_STORAGE', {
  providedIn: 'root',
  factory: () =>
    typeof indexedDB !== 'undefined' ? new IndexedDbCheckinStorage() : new MemoryCheckinStorage(),
});
