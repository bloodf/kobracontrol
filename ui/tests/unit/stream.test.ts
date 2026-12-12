import { test } from 'node:test';
import assert from 'node:assert/strict';
import { streamNeedsFfmpeg } from '../../src/core/stream.ts';

test('HTTP FLV plays in the page; MJPEG, HTTPS and RTSP need ffmpeg', () => {
  assert.equal(streamNeedsFfmpeg(''), false);
  assert.equal(streamNeedsFfmpeg('http://10.42.20.240:18088/flv'), false);
  assert.equal(streamNeedsFfmpeg('http://10.42.20.240:18088/live/token'), false);
  for (const url of [
    'http://10.42.20.240:8080/?action=stream',
    'https://camera-proxy.example/webcam/?action=stream',
    'http://127.0.0.1:1984/api/stream.mjpeg?src=cam',
    'http://cam/stream.mjpg',
    'rtsp://10.42.20.240/live',
    'http://[hidden]@10.42.20.240:1984/api/stream.flv',   // a login: the page's player sends none
  ]) assert.equal(streamNeedsFfmpeg(url), true, url);
});
