// Host transport: OrcaSlicer's window.orca (postMessage / onMessage / submit). Message contract (docs/architecture.md):
// {type:"cmd", id, cmd, args, gen} → {type:"reply", id, result|error}.
type Handler = (m: any) => void;
/** A Kobra X the plugin found on the network when there was more than one. */
export interface Candidate { ip: string; name: string; model: string; needs_allow?: boolean; different?: boolean }
interface Waiter { resolve: (v: any) => void; reject: (e: unknown) => void }

const listeners = new Set<Handler>();
const waiters = new Map<number, Waiter>();
let seq = 0;
let attached = false;

export class ReplyError extends Error {
  constructor(message: string, readonly noTarget = false, readonly noCertificate = false, readonly candidates: Candidate[] = [],
              readonly pending: string[] = [], readonly offline = false, readonly lastSeen = 0) { super(message); }
}

function host(): OrcaHostBridge {
  if (!window.orca) throw new Error('OrcaSlicer bridge missing');
  return window.orca;
}

export function attach(): void {
  if (attached) return;
  attached = true;
  host().onMessage(m => {
    if (!m || typeof m !== 'object') return;
    if (m.type === 'reply' && typeof m.id === 'number' && waiters.has(m.id)) {
      const w = waiters.get(m.id)!;
      waiters.delete(m.id);
      if ('error' in m) w.reject(new ReplyError(String(m.error), m.no_target === true, m.no_certificate === true, Array.isArray(m.candidates) ? m.candidates : [],
        Array.isArray(m.pending) ? m.pending.map(String) : [], m.offline === true, Number(m.last_seen) || 0));
      else w.resolve(m.result);
      return;
    }
    listeners.forEach(h => { try { h(m); } catch (e) { reportError(e); } });
  });
}

export function onMessage(h: Handler): () => void { listeners.add(h); return () => listeners.delete(h); }
export function post(message: Record<string, unknown>): void { host().postMessage(message); }

/** A message that the plugin answers with a reply carrying the same id. Never times out by itself. */
export function request(message: Record<string, unknown>): Promise<any> {
  const id = ++seq;
  return new Promise((resolve, reject) => { waiters.set(id, { resolve, reject }); post({ ...message, id }); });
}

export function command(cmd: string, args: Record<string, unknown> = {}, gen?: number): Promise<any> {
  return request({ type: 'cmd', cmd, args, gen });
}

export function submit(result: unknown): void { host().submit?.(result); }

let errorSink: (e: unknown) => void = () => {};
export function setErrorSink(fn: (e: unknown) => void): void { errorSink = fn; }
export function reportError(e: unknown): void { errorSink(e); }
