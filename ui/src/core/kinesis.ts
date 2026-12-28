// The older Anycubic Cloud camera: Amazon Kinesis Video Streams over WebRTC, for printers without Agora. The printer is
// the MASTER of a signalling channel named after its `key`; this page joins as a VIEWER with the temporary AWS
// credentials of order 1001 (cloud_camera.py). Written from AWS's public signalling and SigV4 documentation; what the
// order's `token` block holds and the waits before an offer follow anycubic-cloud-client (MIT, (c) 2026 Nino Bondonno).
// The credentials stay in this page: never logged, never in an error.

export interface KvsTicket {
  kind: 'kvs'; region: string; channel: string; access_key: string; secret_key: string; session_token: string;
}
interface Hooks { track: (t: MediaStreamTrack) => void; failed: (why: 'join' | 'network' | 'timeout') => void }

const SERVICE = 'kinesisvideo';
const PUSH_WAIT_MS = 5000, ANSWER_MS = 5000, OFFERS = 3;
const utf8 = (s: string): Uint8Array<ArrayBuffer> => new TextEncoder().encode(s) as Uint8Array<ArrayBuffer>;
const hex = (b: ArrayBuffer): string => [...new Uint8Array(b)].map(x => x.toString(16).padStart(2, '0')).join('');
const sha256 = async (s: string): Promise<string> => hex(await crypto.subtle.digest('SHA-256', utf8(s)));
async function hmac(key: Uint8Array<ArrayBuffer> | ArrayBuffer, text: string): Promise<ArrayBuffer> {
  const k = await crypto.subtle.importKey('raw', key, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return crypto.subtle.sign('HMAC', k, utf8(text));
}
const enc = (s: string): string => encodeURIComponent(s).replace(/[!'()*]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
const query = (q: Record<string, string>): string => Object.keys(q).map(k => `${enc(k)}=${enc(q[k])}`).sort().join('&');

async function signature(t: KvsTicket, now: string, request: string): Promise<string> {
  const day = now.slice(0, 8);
  const text = `AWS4-HMAC-SHA256\n${now}\n${day}/${t.region}/${SERVICE}/aws4_request\n${await sha256(request)}`;
  let key: Uint8Array<ArrayBuffer> | ArrayBuffer = utf8('AWS4' + t.secret_key);
  for (const part of [day, t.region, SERVICE, 'aws4_request']) key = await hmac(key, part);
  return hex(await hmac(key, text));
}
const stamp = (d: Date): string => d.toISOString().replace(/[-:]|\.\d+/g, '');

/** Headers of a signed JSON POST (host is the browser's own, but signed). */
export async function signedHeaders(t: KvsTicket, url: string, body: string, at = new Date()): Promise<Record<string, string>> {
  const u = new URL(url), now = stamp(at);
  const signed: Record<string, string> = { 'content-type': 'application/json', host: u.host, 'x-amz-date': now, 'x-amz-security-token': t.session_token };
  const names = Object.keys(signed).join(';');
  const request = `POST\n${u.pathname}\n\n${Object.entries(signed).map(([k, v]) => `${k}:${v}\n`).join('')}\n${names}\n${await sha256(body)}`;
  const { host: _host, ...headers } = signed;
  return { ...headers, authorization: `AWS4-HMAC-SHA256 Credential=${t.access_key}/${now.slice(0, 8)}/${t.region}/${SERVICE}/aws4_request, SignedHeaders=${names}, Signature=${await signature(t, now, request)}` };
}

/** The signalling WebSocket's address: everything, the session token included, is signed in its query. */
export async function signedSocket(t: KvsTicket, endpoint: string, params: Record<string, string>, at = new Date()): Promise<string> {
  const u = new URL(endpoint), now = stamp(at);
  const q = query({ ...params, 'X-Amz-Algorithm': 'AWS4-HMAC-SHA256', 'X-Amz-Credential': `${t.access_key}/${now.slice(0, 8)}/${t.region}/${SERVICE}/aws4_request`,
    'X-Amz-Date': now, 'X-Amz-Expires': '299', 'X-Amz-SignedHeaders': 'host', 'X-Amz-Security-Token': t.session_token });
  const sig = await signature(t, now, `GET\n/\n${q}\nhost:${u.host}\n\nhost\n${await sha256('')}`);
  return `wss://${u.host}/?${q}&X-Amz-Signature=${sig}`;
}

async function post(t: KvsTicket, url: string, body: unknown): Promise<any> {
  const text = JSON.stringify(body);
  const answer = await fetch(url, { method: 'POST', body: text, headers: await signedHeaders(t, url, text), signal: AbortSignal.timeout(10000) });
  if (!answer.ok) throw new Error('kvs ' + answer.status);
  return answer.json();
}

const pack = (o: unknown): string => btoa(JSON.stringify(o));
const unpack = (s: unknown): any => { try { return JSON.parse(atob(String(s))); } catch { return null; } };

export class KvsViewer {
  private pc: RTCPeerConnection | null = null;
  private ws: WebSocket | null = null;
  private closed = false;
  private answered = false;
  private pushing!: () => void;
  private pushed = new Promise<void>(r => { this.pushing = r; });
  private waiting: RTCIceCandidateInit[] = [];   // the printer's candidates that came before its answer
  private t: KvsTicket;
  private hooks: Hooks;
  constructor(t: KvsTicket, hooks: Hooks) { this.t = t; this.hooks = hooks; }

  /** The printer says it streams (video/report pushStarted): no need to wait the rest of PUSH_WAIT_MS. */
  started(): void { this.pushing(); }

  async start(): Promise<void> {
    try { await this.open(); } catch { this.fail('join'); }
  }

  close(): void {
    this.closed = true;
    this.pushing();
    this.ws?.close();
    this.pc?.close();
    this.ws = this.pc = null;
  }

  private fail(why: 'join' | 'network' | 'timeout'): void {
    if (this.closed) return;
    this.close();
    this.hooks.failed(why);
  }

  private async open(): Promise<void> {
    const t = this.t, control = `https://kinesisvideo.${t.region}.amazonaws.com`;
    const arn = (await post(t, control + '/describeSignalingChannel', { ChannelName: t.channel })).ChannelInfo.ChannelARN as string;
    const list = (await post(t, control + '/getSignalingChannelEndpoint', {
      ChannelARN: arn, SingleMasterChannelEndpointConfiguration: { Protocols: ['WSS', 'HTTPS'], Role: 'VIEWER' },
    })).ResourceEndpointList as { Protocol: string; ResourceEndpoint: string }[];
    const at = (p: string): string => { const e = list.find(x => x.Protocol === p); if (!e) throw new Error('kvs endpoint'); return e.ResourceEndpoint; };
    const id = 'kc-' + hex(crypto.getRandomValues(new Uint8Array(8)).buffer);
    const iceServers: RTCIceServer[] = [{ urls: `stun:stun.kinesisvideo.${t.region}.amazonaws.com:443` }];
    try {   // relays, for a printer behind another router; on the same network the picture needs none
      const got = await post(t, at('HTTPS') + '/v1/get-ice-server-config', { ChannelARN: arn, ClientId: id });
      for (const s of got.IceServerList ?? []) iceServers.push({ urls: s.Uris, username: s.Username, credential: s.Password });
    } catch { /* direct connections only */ }
    const url = await signedSocket(t, at('WSS'), { 'X-Amz-ChannelARN': arn, 'X-Amz-ClientId': id });
    if (this.closed) return;

    const pc = this.pc = new RTCPeerConnection({ iceServers });
    pc.addTransceiver('video', { direction: 'recvonly' });
    pc.addTransceiver('audio', { direction: 'recvonly' });   // as AWS's own viewer offers; never played
    pc.ontrack = e => { if (e.track.kind === 'video' && !this.closed) this.hooks.track(e.track); };
    pc.onconnectionstatechange = () => { if (pc.connectionState === 'failed') this.fail('network'); };
    const ws = this.ws = new WebSocket(url);
    ws.onmessage = e => { void this.message(String(e.data)); };
    ws.onclose = () => { if (!this.answered) this.fail('join'); };   // once answered the picture no longer needs it
    await new Promise<void>((ok, no) => { ws.onopen = () => ok(); ws.onerror = () => no(new Error('kvs socket')); });
    const send = (action: string, body: unknown): void => { if (ws.readyState === 1) ws.send(JSON.stringify({ action, messagePayload: pack(body) })); };

    const early: RTCIceCandidate[] = [];   // ours, held until the offer has gone
    let offered = false;
    pc.onicecandidate = e => { if (e.candidate) { if (offered) send('ICE_CANDIDATE', e.candidate); else early.push(e.candidate); } };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const pause = (ms: number): Promise<void> => new Promise(r => { setTimeout(r, ms); });
    await Promise.race([this.pushed, pause(PUSH_WAIT_MS)]);
    for (let i = 0; i < OFFERS && !this.closed && !this.answered; i++) {
      send('SDP_OFFER', { type: 'offer', sdp: offer.sdp });
      offered = true;
      for (const c of early.splice(0)) send('ICE_CANDIDATE', c);
      for (let waited = 0; waited < ANSWER_MS && !this.answered && !this.closed; waited += 100) await pause(100);
    }
    if (!this.answered) this.fail('timeout');
  }

  private async message(text: string): Promise<void> {
    let m: any;
    try { m = JSON.parse(text); } catch { return; }   // empty keep-alives
    const pc = this.pc;
    if (!pc || !m) return;
    const body = unpack(m.messagePayload);
    try {
      if (m.messageType === 'SDP_ANSWER' && body?.sdp && !this.answered) {
        this.answered = true;   // a second offer may be answered twice
        await pc.setRemoteDescription({ type: 'answer', sdp: body.sdp });
        for (const c of this.waiting.splice(0)) await pc.addIceCandidate(c).catch(() => undefined);
      } else if (m.messageType === 'ICE_CANDIDATE' && body?.candidate) {
        if (pc.remoteDescription) await pc.addIceCandidate(body).catch(() => undefined); else this.waiting.push(body);
      } else if (m.messageType === 'STATUS_RESPONSE' && !this.answered) {
        const code = Number(m.statusResponse?.statusCode ?? m.statusCode ?? 200);
        if (code !== 200) this.fail('join');
      }
    } catch { this.fail('join'); }
  }
}
