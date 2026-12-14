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
  readonly noTarget: boolean; readonly noCertificate: boolean; readonly candidates: Candidate[]; readonly pending: string[];
  readonly offline: boolean; readonly lastSeen: number;
  /** Settings the plugin refused (save_settings), by their plugin names: the page names and marks the fields. */
  readonly invalid: string[];
  constructor(message: string, noTarget = false, noCertificate = false, candidates: Candidate[] = [],
              pending: string[] = [], offline = false, lastSeen = 0, invalid: string[] = []) {
    super(message);
    this.noTarget = noTarget; this.noCertificate = noCertificate; this.candidates = candidates; this.pending = pending;
    this.offline = offline; this.lastSeen = lastSeen; this.invalid = invalid;
  }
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
        Array.isArray(m.pending) ? m.pending.map(String) : [], m.offline === true, Number(m.last_seen) || 0,
        Array.isArray(m.invalid) ? m.invalid.map(String) : []));
      else w.resolve(m.result);
      return;
    }
    listeners.forEach(h => { try { h(m); } catch (e) { reportError(e); } });
  });
}

export function onMessage(h: Handler): () => void { listeners.add(h); return () => listeners.delete(h); }
export function post(message: Record<string, unknown>): void { host().postMessage(message); }

/** How long a request waits for its reply by default: a reply lost on the way (a laptop that slept, a dropped poll
 *  over web access) must not leave the page waiting for ever. */
export const REQUEST_TIMEOUT_MS = 60_000;
let noReplyText = () => 'no answer';
/** The text of the ReplyError a request without a reply rejects with (the page's language). */
export function setNoReplyText(fn: () => string): void { noReplyText = fn; }

/** A message that the plugin answers with a reply carrying the same id. Rejects with a ReplyError after `timeoutMs`
 *  without one; 0 waits for ever (an OrcaSlicer dialog the user answers, or a caller with its own timeout: the Tracker). */
export function request(message: Record<string, unknown>, timeoutMs = REQUEST_TIMEOUT_MS): Promise<any> {
  const id = ++seq;
  return new Promise((resolve, reject) => {
    const timer = timeoutMs > 0 ? setTimeout(() => { if (waiters.delete(id)) reject(new ReplyError(noReplyText())); }, timeoutMs) : undefined;
    const done = <T>(fn: (v: T) => void) => (v: T) => { clearTimeout(timer); fn(v); };
    waiters.set(id, { resolve: done(resolve), reject: done(reject) });
    post({ ...message, id });
  });
}

export function command(cmd: string, args: Record<string, unknown> = {}, gen?: number, timeoutMs = REQUEST_TIMEOUT_MS): Promise<any> {
  return request({ type: 'cmd', cmd, args, gen }, timeoutMs);
}

export function submit(result: unknown): void { host().submit?.(result); }

let errorSink: (e: unknown) => void = () => {};
export function setErrorSink(fn: (e: unknown) => void): void { errorSink = fn; }
export function reportError(e: unknown): void { errorSink(e); }
