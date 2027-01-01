<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiCamera, OuiEmpty, OuiIcon, OuiPanel, OuiWidgetMaximize } from '@orca-plugins/ui-foundation/src/components';
import { camera, cameraOff, settings } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { s, openSettings, controlsOff, link, printerName, noFfmpeg, requirement } from '../app/store';
import { t } from '../core/i18n';
import { remote, remoteOff } from '../core/host';
import type { MessageKey } from '../core/messages';
import { Player } from '../core/player';
import { CloudCamera, type CloudCamError, type CloudCamState } from '../core/cloudCamera';

// The picture's shape (the widget's setting): the card hugs that box at any widget width, the picture is shown whole in it.
const props = withDefaults(defineProps<{ config?: { aspect?: string } }>(), { config: () => ({}) });
const shape = computed(() => { const [w, h] = (props.config.aspect ?? '16/9').split('/'); return { '--oui-camera-w': w, '--oui-camera-h': h }; });
// The stream from the plugin's Relay, played here; ffmpeg's JPEG frames (the fallback) still come as `frame`.
const vid = ref<HTMLVideoElement | null>(null);
let player: Player | null = null;
// s.video only once frames play; a failure hands the stream to the plugin's ffmpeg fallback.
const events = {
  playing: () => { if (s.camOn) { s.video = true; s.camError = ''; s.camReason = ''; } },
  failed: (stuck: boolean) => { s.video = false; bridge.post({ type: 'video_error', stuck }); },
  reset: () => bridge.post({ type: 'video_reset' }),
};
watch(vid, el => {
  player?.close();
  player = el ? new Player(el, events) : null;
  if (player) bridge.post({ type: 'video_reset' });   // a (re)attached player needs the current stream's init
});
let unlisten = () => {};
onMounted(() => { unlisten = bridge.onMessage(m => {
  if (m?.type !== 'video') return;
  if (typeof m.data === 'string') bridge.post({ type: 'video_ack' });   // Relay's backpressure: taken, played or not
  if (!player) return;
  if (typeof m.init === 'string') player.init(String(m.codec), m.init);
  else if (typeof m.data === 'string') player.append(m.data, m.key === true);
}); });
onBeforeUnmount(() => { unlisten(); player?.close(); player = null; });

async function toggle() {
  s.camOn = !s.camOn;
  if (!s.camOn) { s.frame = ''; s.video = false; s.camError = ''; s.camReason = ''; }
  await nextTick();   // Turn on and Turn off are different buttons: keep the keyboard on the one that replaced the other
  if (document.activeElement === document.body) document.querySelector<HTMLElement>('[data-focus-key="camera"]')?.focus();
}
// A plain explanation per reason: what happened and what to do about it.
const msg = computed(() => {
  if (!s.camError) return t('cam.starting');
  if (s.camReason === 'no_ffmpeg') return t('cam.reason.no_ffmpeg');
  if (s.camReason === 'no_flv') return t('cam.reason.no_flv');
  if (s.camReason === 'bad_input') return t('cam.reason.bad_input');
  if (s.camReason === 'no_stream') return t('cam.reason.no_stream');
  return t('cam.reason.failed', { error: s.camError });
});
// Over Anycubic Cloud the page plays the camera itself (core/cloudCamera.ts): the plugin only hands over a ticket and
// the player, so no lease, no ffmpeg and no stream from the plugin. With Rinkhals at the printer's LAN address, its MJPEG
// stream comes from the plugin as on the LAN instead.
// A camera stream URL from Settings is a camera of its own: it plays from the plugin over the cloud as well (KBR-014).
const custom = computed(() => s.status?.camera_custom === true);
const onCloud = computed(() => s.status?.transport === 'cloud' && !s.status?.rinkhals_host && !custom.value);
const cvid = ref<HTMLVideoElement | null>(null);
const cloudState = ref<CloudCamState>('off');
const cloudError = ref<CloudCamError | ''>('');
const cloudDetail = ref('');
const cloudCam = new CloudCamera(() => cvid.value, {
  sdk: part => bridge.command('cloud_camera_sdk', { part }),
  ticket: () => bridge.command('cloud_camera'),
}, (state, error, detail) => { cloudState.value = state; cloudError.value = error ?? ''; cloudDetail.value = detail ?? ''; });
const CLOUD_WHY: Record<CloudCamError, MessageKey> = {
  unsupported: 'cam.cloud.unsupported', linux: 'cam.cloud.linux', insecure: 'cam.cloud.insecure', none: 'cam.cloud.none', kvs: 'cam.cloud.kvs', sdk: 'cam.cloud.sdk',
  ticket: 'cam.cloud.ticket', join: 'cam.cloud.join', nokey: 'cam.cloud.nokey', timeout: 'cam.cloud.timeout', left: 'cam.cloud.left', network: 'cam.cloud.network',
  expired: 'cam.cloud.expired',
};
// Over web access the cloud camera stays in OrcaSlicer (its ticket is the Anycubic account's): said, never tried.
const cloudOff = remoteOff('cmd', 'cloud_camera') || remoteOff('cmd', 'cloud_camera_sdk');
const cloudMsg = computed(() => (cloudError.value ? t(CLOUD_WHY[cloudError.value], { error: cloudDetail.value }) : t('cam.cloud.connecting')));
const cloudStart = () => { void cloudCam.start(); };
let resume = false;   // left because the page was hidden: joined again when it shows
const cloudStop = () => { resume = false; void cloudCam.stop(); };
// Another printer (also one of the same name), or this one off the cloud: whatever played is left, and nothing is
// joined again when the Dashboard shows next.
// The address keys the printer (two cloud printers may share a name); a reconnect of the same one (hello) is not a switch.
let camFor = '';
const switched = (a: string | undefined): boolean => { if (!a || a === camFor) return false; const was = camFor; camFor = a; return !!was; };
watch([onCloud, printerName, () => s.info?.address], ([, , a], [wasOn]) => {
  if (!switched(a) && onCloud.value === wasOn) return;
  resume = false; if (cloudState.value !== 'off') void cloudCam.stop();
});
watch(() => s.status?.cloud_video?.n, n => { const r = s.status?.cloud_video; if (n && r) cloudCam.report(r); });
onBeforeUnmount(() => { if (cloudState.value !== 'off') cloudStop(); });
// Like the LAN camera's lease: a hidden page or another tab leaves the channel, and coming back joins it again.
const seen = computed(() => !s.hidden && s.tab === 'dash');
watch(seen, now => {
  // only a camera that played (or was starting) comes back; one that failed waits for Turn on
  if (!now && cloudState.value !== 'off') { resume = cloudState.value === 'live' || cloudState.value === 'loading'; void cloudCam.stop(); }
  else if (now && resume && onCloud.value) { resume = false; cloudStart(); }
});
// No ffmpeg: the camera can't run at all, so it shows as off with that one reason (the plugin does not start it).
const off = computed(() => noFfmpeg.value || (link.value !== 'connected' && !s.camOn && !custom.value));
// While a re-check runs the last answer stands; say it is being looked at again rather than only "missing".
const why = computed(() => (noFfmpeg.value ? t(s.checking ? 'cam.checkingFfmpeg' : 'cam.noFfmpeg') : controlsOff.value || t('reason.waiting')));
const shown = computed(() => s.camOn && !noFfmpeg.value);
// Being looked for: said, but the camera can still be turned on (it then looks for ffmpeg itself).
const ffmpegPending = computed(() => s.checking && requirement('ffmpeg')?.state !== 'ok');
const alt = computed(() => t('cam.alt', { printer: printerName.value }));
</script>

<template>
  <!-- OuiCamera's 16:9 box keeps its size whether the camera is off, starting, failed or live, so turning it on does not
       move the page. A camera that cannot run at all (no printer, no ffmpeg) is one row with the reason. -->
  <OuiPanel class="cam-card" :icon="camera" tone="sky" flush aria-labelledby="cam-h">
    <template #title><span id="cam-h">{{ t('cam.title') }}</span></template>
    <template #actions>
      <Button v-if="onCloud && cloudState !== 'off'" severity="secondary" size="small" :label="t('cam.stop')" data-focus-key="camera" data-test="camera" @click="cloudStop"><template #icon><OuiIcon :icon="cameraOff" :size="14" /></template></Button>
      <Button v-if="shown && !onCloud" severity="secondary" size="small" :label="t('cam.stop')" data-focus-key="camera" data-test="camera" @click="toggle"><template #icon><OuiIcon :icon="cameraOff" :size="14" /></template></Button>
      <OuiWidgetMaximize />
    </template>
    <!-- The same reason as every other control: the page shows one connection state. -->
    <template v-if="onCloud">
      <OuiEmpty v-if="cloudOff" compact state="empty" :icon="cameraOff" :title="t('cam.unavailable')" data-test="cam-remote">
        <span data-test="cam-why">{{ cloudOff }}</span>
      </OuiEmpty>
      <OuiEmpty v-else-if="cloudState === 'off' && link !== 'connected'" compact state="offline" :icon="cameraOff" :title="t('cam.unavailable')">
        <span data-test="cam-why">{{ controlsOff || t('reason.waiting') }}</span>
      </OuiEmpty>
      <OuiCamera v-else-if="cloudState === 'off'" fit="contain" state="off" :style="shape" :alt="alt" :title="t('cam.offTitle')" :text="t('cam.cloud.offHint')">
        <template #actions><Button severity="secondary" size="small" :label="t('cam.start')" data-focus-key="camera" data-test="camera" @click="cloudStart"><template #icon><OuiIcon :icon="camera" :size="14" /></template></Button></template>
      </OuiCamera>
      <OuiCamera v-else class="cam-view" fit="contain" state="live" :style="shape" :alt="alt" data-cloud-cam>
        <template #picture>
          <video ref="cvid" class="oui-camera-picture" :class="{ 'cam-hidden': cloudState !== 'live' }" muted autoplay playsinline disablepictureinpicture data-test="cam-video" :aria-label="alt"></video>
          <OuiEmpty v-if="cloudState !== 'live'" class="cam-empty" :state="cloudState === 'error' ? 'error' : 'loading'" :icon="cameraOff" :title="cloudMsg" role="status" :data-reason="cloudError">
            <template v-if="cloudState === 'error' && !['unsupported', 'linux', 'insecure', 'none', 'kvs'].includes(cloudError)" #actions>
              <Button size="small" severity="secondary" :label="t('cam.start')" data-test="cam-retry" @click="cloudStart"><template #icon><OuiIcon :icon="camera" :size="14" /></template></Button>
            </template>
          </OuiEmpty>
        </template>
        <template v-if="cloudState === 'live'" #overlay><span class="oui-chip">{{ t('cam.live') }}</span></template>
      </OuiCamera>
    </template>
    <OuiEmpty v-else-if="off" compact :state="noFfmpeg ? 'empty' : 'offline'" :icon="cameraOff" :title="t('cam.unavailable')">
      <span data-test="cam-why">{{ why }}</span>
      <template v-if="noFfmpeg && !remote" #actions><Button size="small" severity="secondary" text :label="t('cam.ffmpegSettings')" data-test="cam-req" @click="openSettings('needs-h')" /></template>
    </OuiEmpty>
    <OuiCamera v-else-if="!shown" fit="contain" state="off" :style="shape" :alt="alt" :title="t('cam.offTitle')" :text="ffmpegPending ? t('cam.checkingFfmpeg') : t('cam.offHint')">
      <template #actions><Button severity="secondary" size="small" :label="t('cam.start')" data-focus-key="camera" data-test="camera" @click="toggle"><template #icon><OuiIcon :icon="camera" :size="14" /></template></Button></template>
    </OuiCamera>
    <!-- On: the page's own picture. The <video> is there from the start (it must be, to play at all) and shows once frames
         play; until then ffmpeg's JPEG frames, or what the camera is doing (starting, failed and why). -->
    <OuiCamera v-else class="cam-view" fit="contain" state="live" :style="shape" :alt="alt">
      <template #picture>
        <video ref="vid" class="oui-camera-picture" :class="{ 'cam-hidden': !s.video }" muted autoplay playsinline disablepictureinpicture data-test="cam-video" :aria-label="alt"></video>
        <img v-if="!s.video && s.frame" class="oui-camera-picture" :src="s.frame" :alt="alt" draggable="false" @load="bridge.post({ type: 'frame_ack' })">
        <OuiEmpty v-else-if="!s.video" class="cam-empty" :state="s.camError ? 'error' : 'loading'" :icon="cameraOff" :title="msg" role="status" :data-reason="s.camReason">
          <template v-if="['no_ffmpeg', 'no_flv', 'bad_input'].includes(s.camReason) && !remote" #actions>
            <Button size="small" severity="secondary" :label="t('cam.ffmpegSettings')" data-test="cam-settings" @click="openSettings('cam-s-h')"><template #icon><OuiIcon :icon="settings" :size="14" /></template></Button>
          </template>
        </OuiEmpty>
      </template>
      <template v-if="s.video || s.frame" #overlay><span class="oui-chip">{{ t('cam.live') }}</span></template>
    </OuiCamera>
  </OuiPanel>
</template>

<style>
/* One column (a narrow window): the picture is not as wide as the page, or the card alone would fill the window. */
.oui-dash-grid[data-narrow] .cam-card .oui-camera { max-width: 640px; margin-inline: auto; }
/* The player waits behind what is shown until its frames play. Not display:none: WebKit may not decode a hidden video,
   and it must play to say it plays. */
.cam-view > video.cam-hidden { position: absolute; inset: 0; opacity: 0; pointer-events: none; }
</style>
