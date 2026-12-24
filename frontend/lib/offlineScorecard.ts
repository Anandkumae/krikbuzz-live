import type { MatchSummary } from "./types";

export interface OfflineScorecardSnapshot {
  matchId: string;
  match: MatchSummary;
  lastSeq: number;
  savedAt: string;
}

const DB_NAME = "krikbuzz-offline";
const STORE_NAME = "scorecards";
const DB_VERSION = 1;

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof window === "undefined" || !("indexedDB" in window)) {
      reject(new Error("IndexedDB unavailable"));
      return;
    }
    const req = window.indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: "matchId" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error("IndexedDB open failed"));
  });
}

export async function saveOfflineScorecard(
  snapshot: OfflineScorecardSnapshot,
): Promise<void> {
  try {
    const db = await openDb();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readwrite");
      tx.objectStore(STORE_NAME).put(snapshot);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error ?? new Error("IndexedDB write failed"));
    });
    db.close();
  } catch {
    // Non-fatal: offline cache is a progressive enhancement
  }
}

export async function loadOfflineScorecard(
  matchId: string,
): Promise<OfflineScorecardSnapshot | null> {
  try {
    const db = await openDb();
    const result = await new Promise<OfflineScorecardSnapshot | null>(
      (resolve, reject) => {
        const tx = db.transaction(STORE_NAME, "readonly");
        const req = tx.objectStore(STORE_NAME).get(matchId);
        req.onsuccess = () =>
          resolve((req.result as OfflineScorecardSnapshot | undefined) ?? null);
        req.onerror = () =>
          reject(req.error ?? new Error("IndexedDB read failed"));
      },
    );
    db.close();
    return result;
  } catch {
    return null;
  }
}
