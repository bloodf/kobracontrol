import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { isMjpegUrl, streamNeedsFfmpeg } from '../../src/core/stream.ts';

// tests/test_camera_url.py checks connection.py against the same cases: the page and the plugin never disagree.
const CASES: { url: string; ffmpeg: boolean; mjpeg: boolean }[] =
  JSON.parse(readFileSync(new URL('./stream-cases.json', import.meta.url), 'utf8'));

test('RTSP, HTTPS and a login need ffmpeg; HTTP FLV and plain HTTP MJPEG do not', () => {
  assert.ok(CASES.length > 10);
  for (const { url, ffmpeg, mjpeg } of CASES) {
    assert.equal(streamNeedsFfmpeg(url), ffmpeg, `ffmpeg: ${url}`);
    assert.equal(isMjpegUrl(url), mjpeg, `mjpeg: ${url}`);
  }
});
