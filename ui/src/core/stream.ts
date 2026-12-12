// Which camera streams the page can play itself. connection.stream_needs_ffmpeg (Python) is the same rule:
// HTTP FLV plays here; RTSP, HTTPS, MJPEG (mjpg-streamer `action=stream`, a `.mjpeg` / `.mjpg` path) and a stream with a
// user name and password need ffmpeg.
// An empty URL does not: the plugin then says there is no stream, and ffmpeg is not required for that.

export function streamNeedsFfmpeg(url: string): boolean {
  const text = url.trim().toLowerCase();
  if (!text) return false;
  if (text.startsWith('rtsp://') || text.startsWith('https://') || text.includes('action=stream')) return true;
  if (/^[a-z][a-z0-9+.-]*:\/\/[^/?#]*@/.test(text)) return true;   // a user name and password: the page's player sends none
  const path = text.split(/[?#]/, 1)[0];
  return path.endsWith('.mjpeg') || path.endsWith('.mjpg');
}
