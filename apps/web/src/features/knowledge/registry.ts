/**
 * Local registry of documents uploaded from this device.
 *
 * The backend exposes upload / get-by-id / search / delete but no list
 * endpoint yet, so the library view tracks uploads locally. When a
 * GET /documents list ships, this file is deleted and the page queries
 * the API directly.
 */
export interface RegistryEntry {
  id: string;
  filename: string;
  content_type: string;
  chunk_count: number;
  size?: number;
  uploaded_at: number;
}

const KEY = "nexus-documents";

function read(): RegistryEntry[] {
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as RegistryEntry[]) : [];
  } catch {
    return [];
  }
}

function write(entries: RegistryEntry[]) {
  try {
    localStorage.setItem(KEY, JSON.stringify(entries));
  } catch {
    /* storage unavailable */
  }
}

export const documentRegistry = {
  list(): RegistryEntry[] {
    return read().sort((a, b) => b.uploaded_at - a.uploaded_at);
  },
  add(entry: RegistryEntry) {
    write([entry, ...read().filter((e) => e.id !== entry.id)]);
  },
  remove(id: string) {
    write(read().filter((e) => e.id !== id));
  },
};
