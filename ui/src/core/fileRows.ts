import type { FileEntry } from '../app/types';

export type FileRow = FileEntry & { id: string; ambiguous?: boolean };
export const fileRevision = (f: FileEntry) => f.cloud_ref === undefined ? [f.size, f.timestamp] : [f.size, f.timestamp, f.cloud_ref];
const identity = (f: FileEntry) => JSON.stringify([f.name, fileRevision(f)]);

/** The browser needs one id per row, even when a cloud name cannot address a single file.
 * Keep keyboard focus on the same revision across reloads. Never put a cloud reference in the DOM. */
export function cloudRows(entries: FileEntry[], previous: FileRow[], sequence: number): FileRow[] {
  const counts = new Map<string, number>();
  for (const { name } of entries) counts.set(name, (counts.get(name) ?? 0) + 1);
  const prior = new Map<string, string[]>();
  for (const f of previous) {
    if ((counts.get(f.name) ?? 0) < 2) continue;
    const key = identity(f);
    if (!prior.has(key)) prior.set(key, []);
    prior.get(key)!.push(f.id);
  }
  let serial = 0;
  return entries.map(f => {
    if (counts.get(f.name) === 1) return { ...f, id: f.name };
    // Consume a previous id only once. Reserve every real name, even one resembling a generated id.
    let id = prior.get(identity(f))?.shift();
    if (id !== f.name) {
      while (!id || counts.has(id)) id = `/${sequence}/${serial++}`;
    }
    return { ...f, id, ambiguous: true };
  });
}
