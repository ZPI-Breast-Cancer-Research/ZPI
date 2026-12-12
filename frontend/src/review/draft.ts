import { toIsoDate } from "../format";
import type { MaskPatch } from "../viewer/maskTools";
import type { Extraction } from "./extraction";
import type { Answers } from "./rows";

// work on a case that is not approved yet, kept so leaving and coming back loses nothing
export interface Draft {
  // local date and time, YYYY-MM-DDTHH:MM
  savedAt: string;
  // older drafts kept the form in another shape and are not read back
  answers?: Partial<Answers>;
  mask: MaskPatch | null;
  // the form the answers belong to, when the radiologist fills it in without a report
  manual?: Extraction;
}

// TODO: in this browser only until the backend keeps drafts; then the same calls go to the API
const DB = "maria";
const STORE = "drafts";

// A draft belongs to the person who wrote it (key "login/studyId"): someone else signing in on
// the same computer never sees it, and signing out removes it (clearDrafts).
const key = (owner: string, studyId: string) => `${owner}/${studyId}`;

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function run<T>(mode: IDBTransactionMode, action: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open();
  return new Promise((resolve, reject) => {
    const request = action(db.transaction(STORE, mode).objectStore(STORE));
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  }).finally(() => db.close()) as Promise<T>;
}

export async function loadDraft(owner: string, studyId: string): Promise<Draft | null> {
  try {
    return (await run<Draft | undefined>("readonly", (store) => store.get(key(owner, studyId)))) ?? null;
  } catch {
    return null;
  }
}

export async function saveDraft(owner: string, studyId: string, draft: Omit<Draft, "savedAt">): Promise<string | null> {
  const now = new Date();
  const savedAt = `${toIsoDate(now)}T${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
  try {
    await run("readwrite", (store) => store.put({ ...draft, savedAt }, key(owner, studyId)));
    return savedAt;
  } catch {
    // private windows can refuse storage; the review still works, just without a draft
    return null;
  }
}

export async function deleteDraft(owner: string, studyId: string): Promise<void> {
  try {
    await run("readwrite", (store) => store.delete(key(owner, studyId)));
  } catch {
    // nothing to clean up
  }
}

// What sign-out removes: the person's drafts, and drafts from before they had an owner (no "/").
export function keysToClear(keys: IDBValidKey[], owner: string): string[] {
  return keys.filter((k): k is string => typeof k === "string" && (k.startsWith(`${owner}/`) || !k.includes("/")));
}

export async function clearDrafts(owner: string): Promise<void> {
  try {
    const keys = await run<IDBValidKey[]>("readonly", (store) => store.getAllKeys());
    await Promise.all(keysToClear(keys, owner).map((k) => run("readwrite", (store) => store.delete(k))));
  } catch {
    // no storage (private window): nothing was kept
  }
}
