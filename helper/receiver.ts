// The page the camera helper's hidden browser opens: plays the cloud camera as the plugin's own page does and hands the
// pictures to the helper as JPEG. "#test" draws a moving picture instead and says what this browser can play.
import { CloudCamera } from '../ui/src/core/cloudCamera.ts';

const base = location.pathname.replace(/\/$/, '');
const post = (path: string, body: BodyInit): Promise<Response> => fetch(`${base}/${path}`, { method: 'POST', body });
const FRAME_MS = 100, WIDTH = 1280;
const video = document.querySelector('video')!;
const canvas = document.createElement('canvas');
const g = canvas.getContext('2d', { alpha: false })!;
let sending = false;

async function send(): Promise<void> {
  if (sending) return;   // a slow helper gets fewer pictures, never a queue
  sending = true;
  try {
    const blob = await new Promise<Blob | null>(r => canvas.toBlob(r, 'image/jpeg', 0.8));
    if (blob && (await post('frame', blob)).status === 410) { await cam?.stop(); window.close(); }
  } catch { /* the helper went away: it ends this browser as well */ } finally { sending = false; }
}

let cam: CloudCamera | null = null;
if (location.hash === '#test') {
  canvas.width = 320; canvas.height = 180;
  const h264 = !!RTCRtpReceiver.getCapabilities('video')?.codecs.some(c => c.mimeType.toLowerCase() === 'video/h264');
  if (!h264) void post('error', 'this browser cannot play H.264 video calls');
  else setInterval(() => { g.fillStyle = `hsl(${performance.now() / 10 % 360} 80% 50%)`; g.fillRect(0, 0, 320, 180); void send(); }, FRAME_MS);
} else {
  cam = new CloudCamera(() => video, {
    sdk: async () => ({ text: await (await fetch(`${base}/agora.js`)).text(), parts: 1 }),
    ticket: async () => (await post('ticket', '')).json(),
  }, (state, error, detail) => { if (state === 'error') void post('error', [error, detail].filter(Boolean).join(': ')); });
  let shown = -1;
  setInterval(() => {
    if (!video.videoWidth || video.currentTime === shown) return;   // frozen: nothing sent, the helper notices
    shown = video.currentTime;
    const scale = Math.min(1, WIDTH / video.videoWidth);
    const w = Math.round(video.videoWidth * scale), h = Math.round(video.videoHeight * scale);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    g.drawImage(video, 0, 0, w, h);
    void send();
  }, FRAME_MS);
  void cam.start();
}
