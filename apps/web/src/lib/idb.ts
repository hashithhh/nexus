/**
 * Minimal IndexedDB helper — a single object store used by the session
 * repository. No external dependency; safe no-ops during SSR.
 */
const DB_NAME = "nexus";
const DB_VERSION = 1;
export const SESSIONS_STORE = "sessions";

let dbPromise: Promise<IDBDatabase> | null = null;

function openDb(): Promise<IDBDatabase> {
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      if (!req.result.objectStoreNames.contains(SESSIONS_STORE)) {
        req.result.createObjectStore(SESSIONS_STORE, { keyPath: "id" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error("IndexedDB open failed"));
  });
  return dbPromise;
}

function available(): boolean {
  return typeof indexedDB !== "undefined";
}

function tx<T>(
  mode: IDBTransactionMode,
  run: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  return openDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const transaction = db.transaction(SESSIONS_STORE, mode);
        const request = run(transaction.objectStore(SESSIONS_STORE));
        request.onsuccess = () => resolve(request.result);
        request.onerror = () =>
          reject(request.error ?? new Error("IndexedDB request failed"));
      }),
  );
}

export async function idbGetAll<T>(): Promise<T[]> {
  if (!available()) return [];
  return tx<T[]>("readonly", (store) => store.getAll() as IDBRequest<T[]>);
}

export async function idbGet<T>(id: string): Promise<T | undefined> {
  if (!available()) return undefined;
  return tx<T | undefined>(
    "readonly",
    (store) => store.get(id) as IDBRequest<T | undefined>,
  );
}

export async function idbPut<T>(value: T): Promise<void> {
  if (!available()) return;
  await tx("readwrite", (store) => store.put(value));
}

export async function idbDelete(id: string): Promise<void> {
  if (!available()) return;
  await tx("readwrite", (store) => store.delete(id));
}

export async function idbClear(): Promise<void> {
  if (!available()) return;
  await tx("readwrite", (store) => store.clear());
}
