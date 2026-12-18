// Which camera streams need ffmpeg, and which are MJPEG. connection.stream_needs_ffmpeg and is_mjpeg_url (Python) are
// the same rules, checked against ui/tests/unit/stream-cases.json by both test suites:
// HTTP FLV plays in the page and plain HTTP MJPEG (mjpg-streamer `action=stream`, a `.mjpeg` / `.mjpg` path) comes from
// the plugin as pictures; RTSP, HTTPS and a stream with a user name and password need ffmpeg.
// An empty URL does not: the plugin then says there is no stream, and ffmpeg is not required for that.

const LOGIN = /^[a-z][a-z0-9+.-]*:\/\/[^/?#]*@/;   // a user name and password: the plugin's own readers send none

export function streamNeedsFfmpeg(url: string): boolean {
  const text = url.trim().toLowerCase();
  return text.startsWith('rtsp://') || text.startsWith('https://') || LOGIN.test(text);
}

/** An MJPEG stream the plugin reads itself, without ffmpeg and whether or not this page plays H.264. */
export function isMjpegUrl(url: string): boolean {
  const text = url.trim().toLowerCase();
  if (!text.startsWith('http://') || LOGIN.test(text)) return false;
  return text.includes('action=stream') || /^http:\/\/[^/?#]*\/[^?#]*\.mjpe?g(?:[?#]|$)/.test(text);
}
