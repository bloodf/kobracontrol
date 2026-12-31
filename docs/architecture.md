# Architecture

kobracontrol ships as a pure-Python wheel, `kobracontrol_any.whl`, which OrcaSlicer loads as a
plugin. The sources live in `src/kobracontrol/`, and `scripts/build.py` packs them: one module per source file,
`_assets.py` with the PNG tab icon, and the compiled page as a plain file, `kobracontrol/app.html`, which
`plugin._asset` reads with `pkgutil.get_data` (from an unpacked folder or a zip alike).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/diagrams/how-it-works-dark.png">
  <img src="../assets/diagrams/how-it-works-light.png" alt="OrcaSlicer sends to kobracontrol, which talks to the Kobra X, Spoolman and Spooler">
</picture>

kobracontrol connects to the printer over HTTP on port 18910 and MQTT over mutual TLS on port 9883.
The printer must have LAN mode enabled. The printer only accepts the TLS client certificate that
Anycubic Slicer Next carries. This is a shared client identity, the same in every copy of Anycubic
Slicer Next, not a per-user secret; kobracontrol bundles it so the plugin connects out of the box.
If a future firmware stops accepting the bundled copy, **Find certificate** (Settings, under the
certificate's advanced option) replaces it with the one from your own Anycubic Slicer Next install.

The tab finds the printer by itself: the address in Settings if you set one, else the address it found
before for the selected printer preset, else the preset's own address if a Kobra X answers there, else
a search of the local network (SSDP, the way Anycubic Slicer Next finds printers). The protocol is
described in [protocol.md](protocol.md).

### Works with Spooler

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/diagrams/kobracontrol-works-with-spooler-dark.png">
  <img src="../assets/diagrams/kobracontrol-works-with-spooler-light.png" alt="kobracontrol works with Spooler, and on its own" width="800">
</picture>

[Spooler](https://github.com/bloodf/spooler) turns your Spoolman filaments into OrcaSlicer filament
profiles. With Spooler installed, kobracontrol shows Spooler's stock in its Stock tab, and the Device
tab reports, for an ACE slot linked to a Spoolman spool, the `filament_id` of that spool's Spooler
preset (from Spooler's `profiles.json` `"ids"`) as the tray's `tray_info_idx`, which OrcaSlicer's "sync
from AMS" matches presets on. Spooler's presets are standalone copies of their parent with ids of their
own, so the sync loads them. The links are read from Spoolman when the printer connects, without the
tab. A spool (else its filament) whose Spoolman extra field `orca_filament_preset` names a compatible user
preset that inherits nothing reports that preset's own `filament_id` instead, read from its JSON file
(`Preset.file`; presets are listed on the UI thread only). Each plugin works on its own.

With a Spooler or user preset id, OrcaSlicer takes the tray's type from `tray_type`
(`DeviceManager::setting_id_to_type`) and greys the tray out in its Send dialog unless that type equals the
slice's `filament_type` exactly (`AmsMapingPopup::is_match_material`). So `tray_type` is one of OrcaSlicer's own
types (`MaterialType.cpp`) spelled as OrcaSlicer spells it (`PET`, `PC-ABS`, `PA6-CF` and `PLA-AERO` stay
themselves), a variant that the system presets type as its base goes out as that base (`PLA Matte`, `Matte PLA`,
`PLA High Speed`, `PLA Silk`, `PLA+` -> `PLA`; `TPU 95A` -> `TPU`; `PETG-CF Matte` -> `PETG-CF`), and any other name
goes out unchanged (`bambu.slicer_type`). `tray_info_idx` keeps the exact preset id. A preset whose own
`filament_type` names the variant (Goofoo `PLA Silk`, `PETG HF`) makes the slice say that type, so with its id the tray
goes out with that type when `slicer_type` reads it as the slot's (`bambu.tray_type`). The type is read with the id: a
Spooler preset's from OrcaSlicer's preset list, a standalone user preset's from its file (`spooler_bridge.match_context`
"types"); a preset of another type (`PLA-CF` on a `PLA` slot) never replaces the slot's.

The slot's material is the linked spool's (`printsetup.spool_type`). When Spoolman stores the spool as plain `PLA`,
the spool's name or preset can give the variant (`Matte PLA Tan` -> `PLA Matte`). A word that is also a colour name
(`Metal Grey`, `Galaxy Black`) counts only next to `PLA`. An RFID tag of the same family always wins over the spool,
and a slot type more specific than the spool's plain one is kept. Kobra print setup matches each project filament by
the variant its preset names (`filament_ids` and `filament_settings_id` in the project or G-code settings), so a
Generic PLA Matte filament takes an RFID `PLA Matte` slot without a warning. An untagged slot of a bare type (`PLA`:
the ACE says that for any spool it has no tag for) names no variant, so a filament is matched there as the type
OrcaSlicer sent (`printsetup._matched`; the page's `checkChoice` the same, from the slot's `loose` and the filament's
`sent_material`). The print job still carries the type OrcaSlicer sent.

A slot's link is the spool's Spoolman location `"<printer name> S<n>"`, where n is the 1-based global
slot index (`spoolman.location_for`, read back by `bindings_from_locations`). The name must match
exactly, ignoring case and extra spaces. Spooler (newer than 0.29.1) reads the same location for the
ACE slots on its Printer tab, ahead of its colour match. It writes the location in one case only:
when you press **Assign spool**, **Change spool** or **Unassign** on an ACE slot. Assign writes
`"<printer model> S<n>"`, with n = box × 4 + slot + 1, for example `Anycubic Kobra X S2`. It clears
that location from any other spool, as `cmd_bind` does. Spooler uses the printer model as the name,
which is Kobra Control's default printer name. A printer renamed in Kobra Control's Settings still
links both ways: Kobra Control's presence names the printer it shows (`"printer": {"host", "name"}`),
and Spooler then writes and reads `"<that name> S<n>"`; Kobra Control also reads `"<printer model> S<n>"`
(a Spooler that didn't know the new name), its own name winning over the model name on the same slot.
With saved printers (Settings > Printers), the model-name rule never applies when the model name is exactly another
saved printer's name, and a location named after another saved printer never binds here, is never cleared by a
link made here and is never picked by the automatic follower. Names of saved printers are unique (ignoring case:
a later "Shop" is stored as "Shop 2") and an address or cloud printer id is saved once. While active, Kobra
Control's presence also carries `"locations": [{"host", "name"}]`: every saved LAN printer's address, as typed,
with the name its links use; with no saved printers, the one printer in use when it has an address. Spooler links a
slot of the printer at that address with that name and treats the other listed names as other printers'.
Address matching (Spooler contract, spooler #215): peers compare a printer address by host and port when both
sides give a port, otherwise by host only; a plugin that lists several printers on one host must publish each
`locations`/`printers` host with its port. Kobra Control publishes bare hosts (one Kobra per address), which keeps
matching.
Linking clears the slot's location from every other spool, in either form. Spooler sends nothing to
the printer.

Kobra Control shares up to 200 completed prints with Spooler in `kobracontrol/prints.json`.
A version 1 record with `confirmed_slots: true` grows as Spoolman confirms each linked slot.
A retry adds a slot only after a successful booking or a verified earlier booking. Checking off an
unresolved entry does not count as confirmation. Slots with no spool are informational. The original
finish time and printer model stay with the job across restarts. An older pending job with no time
uses the time of its next booking attempt.

If a file lock or write temporarily fails, Kobra Control holds up to 200 confirmed receipts in memory.
The tracker retries only the local history write, without sending another request to Spoolman. Closing
OrcaSlicer before the next successful write can leave that receipt out of Statistics.

Both plugins need this update to show late confirmations in Statistics. An older Spooler may retain
only the first slots it read for the print. History sharing never requests an extra inventory update.

Each held LAN printer reserves its connection while connecting, waiting for slot reports and online.
Both the plugin mesh and the presence file publish `boxes_reported` with `boxes`. An empty list is
inconclusive until three empty reports arrive in succession. After that, an optional `holder` carries
the material and colour the user saved locally for an external spool. A reported head stays in
`boxes` with ID −1. Only slot indices, materials, colours, status and remaining percentages are shared.
Disconnecting clears these readings while the reservation remains.

**One rule for both sides:** the spool's Spoolman location is the only record of which spool is on a
slot. Neither plugin keeps links of its own, so a slot linked from both sides holds whichever location
was written last, and both tabs show that after their next read. The tab re-reads spools and links
every 30 s while it is visible (Settings > Spoolman > **Refresh Spoolman every**: 10 to 300 s, or off;
`spoolman_refresh_s`), pauses while hidden and reads at once when shown again, one read at a time,
waiting 30, 60, 120 s and so on up to 5 minutes after failed reads ("Spoolman unreachable, retrying" in
the Stock tab's header), and never while a dialog or picker is open or a form field has focus. Each presence
file carries `"links"`, the time (unix ms) that plugin last linked or unlinked a spool: Kobra Control
moves its own on every link and unlink and reads Spooler's with the stock list, re-reading Spoolman at
once when it moved; Spooler does the same with Kobra Control's.

## Modules

| Module | Job | Uses `orca`? |
|---|---|---|
| `aes.py` | AES-128-CBC, for the printer's credential answer | no |
| `mqtt.py` | Minimal MQTT 3.1.1 client over TLS | no |
| `certs.py` | Finds, saves and loads the Anycubic Slicer client certificate; builds the TLS context | no |
| `kobra.py` | Credential recovery, printer commands, upload, print start, `State` (reports folded into one view) | no |
| `ace.py` | ACE and print-head slot model, slot mapping for a print, drying | no |
| `bambu.py` | Translates the view to the Device tab's status JSON and Device tab commands to printer commands | no |
| `fmp4.py` | The printer's HTTP-FLV (H.264) as fragmented MP4 for the page's player; splits the fragmented MP4 ffmpeg writes; joins fragments into about 15 messages a second | no |
| `camera.py` | For the tab, one reader at a time (`Service._camera_tick` picks it): `MjpegRelay` (plain HTTP MJPEG, no ffmpeg), `Relay` (HTTP-FLV through `fmp4.py` to the page's player, no ffmpeg), `FfmpegRelay` (RTSP, HTTPS or a login: ffmpeg copies the H.264 to the same player) and `Camera` (the fallback: ffmpeg to JPEG). Pictures are capped at 30 a second | no |
| `cloud_camera.py` | Anycubic Cloud camera: per-printer features (the printers list's `features`, else `/v5/printer/home` `data.printer.features`), order 1001 for an Agora ticket, the bundled Agora Web SDK (`agora-rtc.min.js`) in parts; the page plays it (`ui/src/core/cloudCamera.ts`). Never a `stopCapture` | no |
| `files.py` | Printer file list, details, delete, print; time-lapse video list and delete | no |
| `spoolman.py`, `peers.py`, `spooler_bridge.py`, `stockview.py`, `usage.py` | Spoolman, Spooler presence and stock, filament use | no |
| `settings.py` | Settings store | no |
| `carryover.py` | A new storage folder takes the newest earlier Kobra Control folder's files, once, never replacing one (file installs: `plugin_data/<wheel stem>`; Orca Cloud: `_subscribed/<Orca account>/<listing>`, which reads only that account's folders). A file install also takes an Orca Cloud folder's `settings.json`, `addresses.json` and `wizard.json`, never `cloud.json` or `bridge_key.txt`, and only when one Orca account has Kobra Control there | no |
| `connection.py` | One connection and one state per printer address, with the reconnect loop; certificate search | no |
| `locate.py` | Where the printer is: Settings address, remembered printer, preset address, SSDP search; the address book (`addresses.json`) | no |
| `locating.py` | The service side: locate threads, printer switch on a new address, identity and certificate checks, relocation limits | no |
| `gcode_check.py` | Read-only checks of the plate G-code (settings block, PNG preview) and of the printer preset | no |
| `jobs.py` | Print and Send: plate G-code streamed from the sliced `.3mf` to the printer, then print start | no |
| `printsetup.py` | The print dialog after OrcaSlicer's Print: slot matching, warnings, options, checking the answer. With saved printers the page carries `printer.choices` and `printer.id`; a pick posts `{printer: id}`, the plugin makes it the printer in use and posts `{page}` (that printer's slots and options), and the job goes there (`plugin.ask_print`) | no |
| `bridge.py` | Upload bridge (opt-in): OctoPrint-compatible `GET /api/version` and `POST /api/files/local` on 127.0.0.1, API key in `bridge_key.txt` (0600); each saved printer's own key is derived from it (`printer_key`, HMAC-SHA256 of the printer id) and routes to that printer | no |
| `webaccess.py` | Web access (opt-in): the page for any browser, on 127.0.0.1 by default or an address chosen in Settings; access token (digest in `web_access.json`), session cookie, Host/Origin checks, and the remote role (`allowed()`, `outbound()`) | no |
| `pagehost.py` | From ui-foundation (copied by `ui/scripts/emit.mjs`): the bridge's `GET /` page and `/orca/message`, `/orca/poll` channel for OrcaSlicer's Device tab; same-origin and loopback only, API key from OrcaSlicer's fetch wrapper; replies routed per page | no |
| `service.py` | The connections, shared by the printer agent and the tab; command worker; monitor | no |
| `plugin.py` | OrcaSlicer glue: printer agent, tab, scripts | yes |
| `ui/app.html` | The Kobra Control tab: one compiled Vue 3 + Tailwind CSS 4 + Reka UI page, built from `ui/` | - |

Only `plugin.py` imports `orca`, so everything else is tested without OrcaSlicer.

Filament use (`usage.py`) is booked by Kobra Control in its Spoolman, which is Spooler's when none is set
here. Spooler 0.26 never books a Kobra X print: its Kobra link reads only slots (`kx_report` gives no print
state, so `usage_track` never runs for it). A Spooler that does must list `"anycubic"` in its presence
`provides.books`. Kobra Control then skips booking in that Spoolman (`Target.spoolman_report_usage`).

The ledger retains a use until it is resolved. The `usage` response shows up to 20 unresolved entries
and reports their full count in `unconfirmed_total`. Resolving an entry brings the next one into view.
The separate history of acknowledged entries retains 50 records.

## Capabilities

| Name | OrcaSlicer type | Where it shows |
|---|---|---|
| Anycubic Kobra X (kobracontrol) | Printer agent, id `kobracontrol` (optional) | Printer preset > Printer Agent, with OrcaSlicer's printer agents on; then its Print dialog and the Device tab |
| Kobra Control | Pages | a tab next to Prepare / Preview / Device |
| Kobra print setup | Slicing pipeline, `psGCodePostProcess` | Process > Others > Slicing Pipeline Plugin (Automagic adds it). Print and Send to the upload bridge only: opens the print setup window, writes `; kobracontrol_setup = {"id": ...}` at the end of the G-code; the bridge prints with that choice. Export is untouched. |
| Check Kobra X connection | Script | Plugins > Run |
| Sync Kobra slots to project filaments | Script | Plugins > Run; the tab's Sync to project (`sync_project` message) does the same |
| Find Anycubic certificate | Script | Plugins > Run |

## Connection

`service.py` owns the connections (`connection.py`). For a printer address it loads the saved certificate, recovers the
MQTT credentials from the printer (`kobra.fetch_credentials`; kept in memory only, never written to
disk), connects, subscribes and feeds every report into one `kobra.State`. The printer agent and the
tab are two consumers of that one connection and one state. The scripts use it too: the plugin
never opens a second MQTT session to a printer. This is the plugin's own choice; on firmware 2.0.2.8
the printer accepted a second client (Kobralink) at the same time. When the connection drops the service reconnects
with a growing delay (2 s doubling to 60 s, reset only after a session has lasted 30 s), recovering
the credentials again each time. Only the user's Try now, Find certificate and a print job cut that delay short; the
page's statuses and hellos never do. After OrcaSlicer refuses the printer's address the connection stops retrying on
its timer and waits for one of those (see OrcaSlicer permissions below). The certificate comes from the plugin's data folder or the copy bundled with it;
Anycubic Slicer Next's folders are read only when the user runs Find certificate.

On connect the plugin sends three status queries and nothing else. After that it polls status. The
one thing it sends without a user command is the "feed finished" acknowledgement the printer waits
for after a filament load or unload, as both upstream bridges do.

No printer traffic runs on OrcaSlicer's threads: the UI thread, the slicing thread and the agent's
callbacks only queue work and return.

## Page protocol

The page and the plugin exchange JSON through `orca.postMessage` and `post_message`.

Page to plugin:

| type | fields | effect |
|---|---|---|
| `hello` | `id`, `retry` | resolve the printer, connect, send `config`; a connection that already failed answers its last error at once and keeps its retry delay, unless `retry` is `true` (the page's Try now button), which first asks OrcaSlicer again about an address refused this session (on the UI thread), then tries again now and answers at that attempt's result; the result carries `source` (`override`, `remembered`, `preset`, `discovered`) and `note` (one line when the preset's address was not the printer); when no Kobra X is found the error reply has `no_target: true` and `candidates` (`[{ip, name, model}]`, when several answered: the page offers them and sends `cmd choose_printer {host}`) and `pending` (addresses found that OrcaSlicer does not let the plugin reach yet: the page sends `allow_hosts {id, hosts}` once, which the plugin handles on the UI thread so OrcaSlicer's dialog shows at once and a Yes is saved, then says hello again); `cmd search_printer` searches again; with no certificate it has `no_certificate: true`. The `offline` message carries `retry_at` (unix s of the next automatic attempt, 0 when none is planned) |
| `lease` | `camera`, `stock`, `mse`, `hidden` | keep status updates coming (sent when one of these changes and renewed every 10 s while the page shows, lapses after 25 s; `hidden`: the page is hidden, the lease ends at once); camera on or off; `stock`: the Stock tab or the Dashboard is on screen (the slot cards and the printer picture show the linked spools); `mse`: the page plays H.264 itself (Media Source Extensions), so the camera uses `Relay` or `FfmpegRelay`, else pictures |
| `cmd` | `id`, `cmd`, `args`, `gen` | run `Service.cmd_<cmd>(**args)` for printer generation `gen` |
| `frame_ack` | | the page has shown the last camera frame, or already shows that same picture (ffmpeg repeats a slow camera's frames, a still scene repeats them all) |
| `video_ack` | | the page took one `video` message of the built-in player's stream (the reader drops to the next keyframe while 45 are unacknowledged) |
| `video_reset` | | the page's player (re)attached or got a fragment without an init segment: the reader sends the current init again |
| `video_error` | `stuck` | the page's player can't play this stream (it refused it, or its picture stayed still for 10 s while the stream kept coming; moving only within the half second it was sent back to on falling behind counts as still): the plugin sends it as pictures (`ffmpeg`) for 60 s, then 5 min, 25 min and at most 1 h each time it is refused again, or until the camera is turned off. `stuck: true` (the picture stayed still): from ffmpeg's first picture of that stream, neither the built-in player nor ffmpeg's H.264 copy (the same player) gets it again for the camera session, so no retry blanks a working picture: until no page shows the camera (Turn off, the page hidden or on another tab, or each watching page's `hello`, as a printer switch brings: it turns that page's camera lease off until its next `lease`), the stream URL changes (the printer rotates it on reboot; a reconnection can bring a new one too) or the plugin stops. `set_target` keeps the refusals: a switch that leaves another page watching, then back to the same URL, keeps ffmpeg. Until that picture (ffmpeg missing, not checked yet, or failing on the stream) the usual retries; an ffmpeg that stops working later in the session leaves the built-in player off until the camera is turned off. A Camera stream URL stays so for the session |
| `save_settings` | `id`, `settings`, `printer_guard` for printer edits | validate and store settings; `printers` (`[{id, name, host, cloud, camera_url?}]`, names made unique, a repeated address or cloud id dropped, a blank `camera_url` omitted) and `active_printer` are Settings > Printers: the printer in use stands for `host`, `printer_name`, `cloud_printer` and `camera_url` (`settings.Store.effective`, and an edit of those goes to it), the tab switches to it (`set_target`: new generation, old connection released once no print sent there is still tracked, camera stopped) and the printer agents re-attach (`plugin.follow_selection`); Print and Send go to it (`plugin.selected_host`). An empty list is one printer, as before. `camera_url` (`""` or an http, https or rtsp URL) replaces the stream the printer announces; a new host is asked for on the UI thread |
| `ui_language` | `value` | store the page's language choice |
| `bridge_new_key` | `id` | replace the upload bridge's API key; answers `{renewed}` and a new `config` |
| `check_requirements` | | look for ffmpeg and Anycubic Slicer Next again (Settings > Requirements > Check again); answered with `requirements` |
| `allow_now` | `id`, `what` (`printer`, `spoolman`) | Requirements' **Allow**, on the UI thread: raises the audited event without network I/O so OrcaSlicer's permission dialog shows at once and a Yes is saved (`getaddrinfo` of the printer's numeric LAN address, then a retry of its connection; `urllib.Request` for Spoolman's bare `scheme://host`, which is saved host-wide and remembered for the load-time request). Answers `{allowed}` |

Plugin to page:

| type | fields |
|---|---|
| `reply` | `id`, `result` or `error` |
| `status` | `data` (below), `gen` |
| `video` | `codec` and `init` (base64 init segment: a new stream, the player starts over), else `data` (base64, one to four fragments of one frame each) and `key` (it starts with a keyframe; a keyframe is never inside another message) |
| `frame` | `image` (JPEG data URL: an MJPEG stream, or the `ffmpeg` fallback) |
| `camera_error` | `error`, `reason` (`no_ffmpeg`, `no_stream`, `no_flv`, `bad_input`, `failed`) |
| `config` | `settings`, `certificate` (`{found, source}`), `spooler`, `version`, `limits` (`{nozzle_max, bed_max}`), `bridge` (`{enabled, running, port, host, key, error, printer_keys: [{id, name, key}]}`). The Device tab's copy has an empty `key`, no `printer_keys` and camera URLs without a user name or password (`[hidden]@`); a save from it keeps the stored camera URLs |
| `requirements` | `checking`, `items` (`[{id, state, details}]`: `id` `ffmpeg`, `anycubic_slicer`, `printer_agents`, `spoolman`, `certificate`, `spooler` (the last two as the config just read them); `state` `ok`, `missing`, `unknown` = not checked yet; for `printer_agents` `missing` means not detected), `copies` (`[{path, version}]`: other installed Kobra Control copies, copies.py, looked for with the file checks). Sent after `hello`, `save_settings` and `check_requirements` (each also sends `config` first), and when a check finishes. The file checks run once on their own thread (requirements.py) and are cached until Check again or a Settings save; without ffmpeg the monitor never starts the camera |
| `notice` | `text` |
| `offline` | `error` |
| `selection_changed` | |

### `status.data`

Every key of `kobra.State.view()` (see the docstring of `kobra.py`) except `file_details`; `upload_url`
is always empty, because it carries the upload token. `camera_url` is the stream that will open: a
user-set Camera stream URL when one is set, otherwise the printer's own URL. Plus:

| key | value |
|---|---|
| `mode` | `toolhead`, `ace_direct` or `ace_hub` (`ace.detect_filament_mode`) |
| `slots` | `ace.aggregate_slots` slots (including `percent`, `weight`, `brand` and `material_name`), each with `activity` filled, plus `tray` (`ace.tray_id`), `usable` (`ace.slot_usable_for_print`) and `spool_id` (bound Spoolman spool or `null`) |
| `loaded_slot` | `global_index` of the loaded slot, or -1 |
| `ace_units` | `ace.aggregate_ace_units` units: `{id, auto_feed, humidity, temp, status, model_id, drying}`; `drying.remain_time` is in minutes |
| `mac`, `stats`, `assist` | from `kobra.State.view()`: the network address (`""` until reported), the counters the printer reported (`print_minutes`, `print_count`, `filament_g`; absent when not reported) and the Print Assist switches by option number (`null` until the printer answered). Not yet seen from a Kobra X |
| `features`, `aux_fan_pct`, `phase_unit`, `phase_channel` | from `kobra.State.view()`: the `*_support` flags, the auxiliary fan percentage, and the ACE unit and slot (1-based) of the current slot check during a job, or `null` |
| `can` | `{pause, resume, stop, move, heat, feed, print, console}` booleans: what the printer state allows now (`console`: idle and reached through Rinkhals) |
| `tls` | `{fingerprint, changed_from}`: SHA-256 (hex) of the certificate the printer presented on this session, and the one remembered from before when it differs (else `""`); `null` without TLS. See SECURITY.md |
| `bridge_pending` | `{id, name, at}`: an Upload and Print from the upload bridge waiting for Start in the tab, else `null` |

### Commands

A simple printer switch sends `fleet` with `use` and the saved printer ID. An edit sends the
`printer_guard` returned in `config` for the active record or `printers_guard` for a list edit.
The store compares the ID and revision inside the write lock. Each printer keeps a separate draft.
The revision hides the original values, including camera credentials.

The page sends the original generation with each file and spool write. Run-specific controls also carry
`job_id`, which changes even if firmware reuses the filename and task ID after a stop. Fleet controls include
the displayed host. A change of run expires pending object lists and confirmations. The Files tab tracks
`job_place` if the printer reports its file type. Without that signal it protects a matching active filename.
Cloud printer and USB deletion orders additionally require an idle printer.

Cloud storage reads pages of 100 raw entries until a short page, including an empty last page.
The listing stays on the original sign-in through token renewal. Overlapping page IDs, an unreadable
page, a page past the 2,000-entry limit or an exhausted request budget invalidate the listing.
The tab keeps the newest G-code row per name and carries an opaque `cloud_ref` for that exact file.
A refreshed listing must match the confirmed references for the whole selection. Cloud storage
deletion and native name-only print requests require unambiguous names. A pending upload uses
its own file reference and cannot be replaced by a stored file with the same name.

| `cmd` | `args` | Asks first in the UI |
|---|---|---|
| `connect` | | |
| `pause`, `resume` | `job_id` | cloud |
| `stop` | `job_id` | yes |
| `set_temp` | `nozzle`, `bed` (either may be absent; 0 turns off) | yes when heating |
| `set_fan` | `pct` 0-100 (`fan/setSpeed`; while printing also `print/update`) | |
| `set_light` | `on` | |
| `set_speed` | `mode`: 1 quiet, 2 standard, 3 sport; only while printing | |
| `move` | `axis` (`x`, `y`, `z`), `distance` (mm, signed, at most 50) | |
| `home` | `axes` (`xy`, `z` or `xyz`) | yes |
| `motors_off` | | yes |
| `console` | `script`: G-code lines (`gconsole.check`: only while Settings `console_enabled` is on, through Rinkhals, idle; moves, the fan, motors off and status commands only, never heating or a macro). Answers `{lines, error}`: Klipper's response lines after the send and Moonraker's error | |
| `objects` | `job_id` | |
| `skip_objects` | `job_id`, `names` (each must be an object of the running file) | yes |
| `slot_set` | `slot` (global index), `type`, `colour` (`#RRGGBB`) | |
| `slot_feed`, `slot_retract` | `slot` | yes |
| `auto_feed` | `ace` (unit id), `on` | |
| `dry_start` | `aces`, `temp`, `minutes` | yes |
| `dry_stop` | `aces` | |
| `device` | (read only) asks for the network address, counters and Print Assist; idle printer only; the answers come in the status | |
| `assist` | `option` (`breakAlert`, `jamAlert`, `remain`, `belt`, `lostStep`, `autoFeed`), `on`; idle printer only | yes |
| `rename` | `name` (1-32 UTF-8 bytes, no quotes, backslashes or angle brackets); idle printer only | yes |
| `files` | | |
| `file_details` | `name` | |
| `file_print` | `name`, `revision` (listed size and timestamp, plus `cloud_ref` for cloud storage), `auto_leveling`, `vibration_compensation`, `flow_calibration`, `timelapse`; `trays` and `filaments` (indexed by project filament, `-1` unused, `{colour, type}`) once a slot is picked in the Files tab, checked like the print setup (`printsetup.chosen_mapping`: another material family is refused) | yes |
| `file_delete` | `names`, optional `place`. Cloud storage also requires `cloud_refs` keyed by each exact selected name. The whole batch is refused if it includes the active or paused file. | yes |
| `bridge_start`, `bridge_cancel` | `id` (of `status.data.bridge_pending`); Start runs `file_print` with the Print defaults, idle printer only | the banner's Start is the confirmation |
| `videos` | (the time-lapse videos; also while printing) | |
| `video_delete` | `name` (one video's file name: a plain name ending `.mp4`, at most 255 characters); also while printing | yes |
| `find_certificate` | `path` (optional file or folder) | |
| `printers_found` | Settings > Printers' quick adds, read-only: `[{host, name, cloud}]` from the address in use, the address book, an SSDP search and (signed in) the cloud's printer list; nothing is probed | |
| `checkup` | Settings > Requirements > Check again, read-only (checkup.py): one login attempt and the read-only status queries, Spoolman's `/health`, Anycubic Cloud's printer list | |
| `spools` | | |
| `bind`, `unbind` | `slot`, `spool_id` for bind, `link_token` for Undo | |
| `remember_tag` | `slot`, `spool_id`, `tag`, `link_token` | yes |
| `stock` | `refresh` (optional) | |
| `stock_assign` | `slot`, `spool_id`, `key` (the row's key from the `stock` reply) | yes |
| `usage`, `usage_ack`, `usage_retry` | the ledger of filament use still to be booked in Spoolman (`usage`), marking an unconfirmed use as checked by hand (`usage_ack`, `id`), and Try again on a failed booking (`usage_retry`, `id`: reads the spool's used weight first and sends nothing when the earlier call landed) | |

Replies:

| `cmd` | `result` |
|---|---|
| `files` | `{files: [{name, size, timestamp, thumbnail, cloud_ref?}]}`; storage is in `status.data.storage` |
| `file_details` | `{name, thumbnail, info, materials}`: thumbnail is a PNG data URL or `null`; `info` is `{estimated_s, layers, filament_g, layer_height, nozzle_temp, bed_temp, nozzle, printer_model, model_ok}` (numbers `null` when the file does not say); `materials` is one `{paint_index, material, colour, grams, slot, slot_type, slot_colour, check}` per filament, where `slot` is the `global_index` a print from the Files page would use (the same auto mapping as `file_print`, `null` when none) and `check` is `ok`, `differs` or `missing` (`files.plan`); `pick` is the slot picker's rows (`files.slot_choice`): `{filaments, slots, trays, colour_far}` in the print setup's shapes, `trays` starting on the slots the automatic mapping uses, one filament per loaded tool over Anycubic Cloud (no file details there), and `null` through Rinkhals (its print start takes only the file) |
| `file_delete` | A fresh `files` list, or `{unverified: true, acknowledged: names}` after a successful delete whose verification failed. Only the list can be retried automatically. |
| `file_print` | `{started: name}`; uses the slots picked (`trays`), else the automatic slot mapping from the loaded slots |
| `videos` | `{videos: [{filename, name, created, duration, size, empty}]}`, newest first: `name` is the print, `created` unix seconds, `duration` seconds, `size` bytes, `empty` true when nothing was recorded (duration 0). No cover picture and no download: the printer has no known LAN route for either |
| `video_delete` | `{deleted: name}`; the page then asks for `videos` again |
| `objects` | `{filename, objects: [name], skipped: [name], shapes: {name: {center: [x, y] or null, polygon: [[x, y], ...]}}, bed: [[x, y], ...]}` for the running print; an error when none runs. `shapes` and `bed` (mm, printer coordinates) come from the G-code this plugin sent in this session (`gcode_check.objects`, kept in memory per printer and file name, the last 50); `{}` and `[]` otherwise. `status.data.can.skip` is false for unsupported models, over Anycubic Cloud and through Rinkhals |
| `find_certificate` | `{found, source}` |
| `checkup` | `[{id, state, reason, detail, action}]`: `id` `printer`, `login`, `certificate`, `printer_agents`, `spoolman`, `cloud`; `state` `pass`, `fail`, `off` (not configured); `reason` picks the page's fix text; `action` `allow_printer` / `allow_spoolman` when OrcaSlicer's permission is missing |
| `spools` | `{spools, bindings}` |
| `bind`, `unbind`, `stock_assign` | `bindings` and an opaque `link_token` when the user can undo the change. The service checks the original printer, server, slot and current Spoolman locations before Undo or Remember. |
| `stock` | the stock list plus `available` and `reason` (`null`, `absent`, `stale`, `waiting`, `unsupported`); rows carry `bound_slot` |

A command ends in one of three ways, from the printer's reply (`Service._answer`): confirmed
(`{confirmed: true}`, the printer reported success); a printer-reported failure or no answer at all
(an error carrying the printer's code and message, or `no_answer`); received but no result in time
(`no_result` error, or `{confirmed: false}` for `pause`, `stop` and `home`, where the next status
shows what happened). Homing waits for the printer's answer, which comes when it has finished, up to
90 s.

`stop` and `pause` run on their own short-lived thread so they never wait behind another command.
A command the printer state does not allow is refused by the service with a plain error, whatever
the page shows.

To add a command, write `cmd_<name>` in `service.py`, call it from the page with
`run({cmd: "<name>", ...})` (`ui/src/app/store.ts`), run `npm run build` in `ui/`, and add a test
that drives it against `tests/fake_kobra.py`.

## Device tab page

With printer agents off, OrcaSlicer's Device tab loads the printer preset's host URL (the bridge) and wraps the page's
`fetch()` so it sends the preset's API key (a saved printer's own key is exchanged for the bridge's before pagehost checks
it). The bridge serves `app.html` at `GET /` (a fresh script nonce and a strict
CSP per response). In the page, `installBrowserHost()` (ui-foundation, `ui/src/core/host.ts`) stands in for
`window.orca`: each message is a `POST /orca/message`, and the plugin's messages come back through a long
`POST /orca/poll`. `device_message()` hands every message to `KobraControlPage.handle(data, browser=True)` on the
bridge's thread. That path never calls the host: presets, permissions and OrcaSlicer's language come from the last
UI-thread read, or go through `queue_on_main` (`ui_call`) when OrcaSlicer gave one. Otherwise the reply says the
action works in the Kobra Control tab (`TabOnly`): Sync to project, Allow, the bridge's own settings, New key and the
ffmpeg path. `to_pages()` routes replies: a reply to the page in the Device tab goes only there (pagehost rewrites
its ids); everything else goes to both pages.

## Web access

`webaccess.WebAccess` is a second server, started by `plugin.sync_web()` from the tab's load, hello and Save
(Settings `web_enabled`, `web_bind`, `web_port`, `web_hosts`). It binds on that (UI) thread, so OrcaSlicer's audit
of `socket.bind` (PluginAuditManager.cpp: Socket category, target `(host, port)`) prompts there; while it is on,
`http://<web_bind>` is in the load-time `request_permissions`. It serves the same `app.html` with `"remote": true`
in the boot data (`page_html(..., remote=True)`): the page hides Settings and the printer switch and shows Sign out.
The page's transport is the Device tab's (`installBrowserHost`, `/orca/message`, `/orca/poll`); it carries the
session cookie instead of an API key.

- `GET /` without a session is a sign-in page without scripts; `POST /login` (form, `token`) sets the cookie
  (`HttpOnly; SameSite=Strict`) and answers 303 to `/`; `POST /logout` ends the session (204).
- The access token is made by the tab's `web_new_token` message (TabOnly elsewhere), answered once as
  `{token}`; only its SHA-256 is stored. The config carries `web: {enabled, running, bind, port, error, has_token}`.
- A remote message passes `webaccess.allowed()` (a list of message kinds and `cmd`s) and is handled as
  `KobraControlPage.handle(data, browser="web")`, the Device tab's path with its own service lease (`page="web"`);
  anything else is answered `NOT_REMOTE` and never run. Its ids get `webaccess.REPLY_PREFIX`, so `to_pages()` routes
  a reply to the page that asked; other plugin messages reach it through `webaccess.outbound()` (status-like types,
  and `remote_config()`: the settings the page shows, saved printers by name, no addresses, URLs, ports, paths or
  keys).
- Not yet (roadmap, GitHub #206): a standalone runner while OrcaSlicer is closed. The page handler, target resolution and preset hints live
  in `plugin.py` (which imports `orca`), and a second process would hold a second MQTT session next to OrcaSlicer's.

## OrcaSlicer permissions

OrcaSlicer audits what plugin code does. Off the main thread it denies file reads that were not
granted and every temp-file creation, and it matches a `urllib` request by its full URL. The plugin
is written around that:

- It asks at load for: threads; read access to OrcaSlicer's own temp tree, where the sliced `.3mf`
  lives (`plugin.slicer_temp_root()`); network access to the printer addresses its own files name (the
  Settings address and the addresses found before, `addresses.json`) and to the SSDP multicast group
  `239.255.255.250` for the network search (a canonical `http://host` grant also covers raw sockets,
  docs/HLSD/plugin-permissions.md). It never reads the printer preset at load: OrcaSlicer loads plugins on a
  thread of its own while its UI thread is still loading the presets (GUI_App.cpp), so that read races it.
  The preset's address and the Device tab's printer are asked about later on the UI thread (the tab's hello,
  Save, `connect_printer`), the same way as `allow_hosts` below; a Yes saved earlier passes silently. An
  address refused there is asked about again only on a user action (Save, `connect_printer`, the Check
  script), never on the tab's own hello. The Check Kobra X connection script runs on a worker thread, so it
  has the UI thread read the preset through `queue_on_main` (waiting at most 5 s); without it, it uses what
  the tab last read. Nothing for Anycubic Slicer Next: the bundled
  certificate is read from the plugin's own package (inside `data_dir()`, no grant needed). Find
  certificate reads Anycubic Slicer Next only when the user asks; OrcaSlicer then asks about that one file.
- No `chmod` and no `open()` of a file descriptor: OrcaSlicer's audit sees no path in those events and
  asks for an event grant (`os.chmod`, `open`). Private files are created 0600 by path and renamed into
  place (`certs._write_private`).
- It creates files only inside its storage folder. The certificate copy is in `<storage>/tls`
  (OrcaSlicer refuses folders named `cert`, `certs`, `config` or `secret`).
- Print and Send stream the plate G-code out of the `.3mf` straight to the printer; no temp file.
- All printer HTTP goes through `http.client`, so one grant of the printer's address covers the
  credential calls, the upload and MQTT.
- MQTT connects by host name (`mqtt._dial`): OrcaSlicer judges `socket.connect` by the address given to it, and
  `socket.create_connection` resolves the name first, so the grant of `https://mqtt-universe.anycubic.com` never
  covered the connection and each IPv4 and IPv6 address was asked about again (#231).
- A printer address entered after load is not granted yet: OrcaSlicer shows its dialog on the first
  attempt, and the connection error says to allow it and retry.
- After a refusal nothing asks again on its own. OrcaSlicer keeps no No, and off its UI thread every refused
  attempt queues another dialog, so the connection (`connection.Connection`) stops retrying on its timer once
  OrcaSlicer refused it (`held`, no countdown on the page), and does not try at all an address refused in a dialog
  this session (`plugin._refused`, handed to each new connection as `Connection.refused`), also when the printer agent
  detaches and attaches again. OrcaSlicer's printer pool calls `connect_printer` on a worker thread on its own; there
  a refused address is not asked about again. A user action asks again on the UI thread, where the dialog shows
  inline: Try now (the tab's hello with `retry`; the Device tab page's through `queue_on_main`), Allow, Save,
  connecting from the UI thread, a printer picked, and Check. Try now also asks about the printer found or remembered
  for the preset when that address was refused. After a Yes the waiting connection tries once: Try now, Allow and
  Save through their own retry, also Save onto another printer whose connection waits (`Service.set_target`), and
  connecting from the UI thread (`KobraAgent.attach`) only when its Yes took the address out of the refused ones.
  A Yes given meanwhile in a dialog OrcaSlicer queued takes effect at the next Try now, which then asks without a
  dialog and connects. A printer that is only offline, with no refusal, keeps retrying on the timer. The refusal
  text names Try now, which the tab and the Device tab page show beside it; where no such button is (the first-run
  offer of another printer, a Printers tab card) it is one line without that instruction (`connection.shown_error`).
- A printer address found by the search is not probed from the search thread until granted: off the UI
  thread every refused attempt would queue one more OrcaSlicer dialog (`request_permission`,
  PluginAuditManager.cpp, posts a prompt per denied event with no de-duplication). The page asks the
  plugin (`allow_hosts`) to raise the audited event on the UI thread instead (`socket.getaddrinfo` of the
  numeric address, no network I/O): the dialog shows at once, a Yes is saved, and the tab connects. Checked
  against OrcaSlicer 2.5.0: page messages arrive on the UI thread (PluginHostUi.cpp, the WebKit backends
  deliver script messages from the native callback; PluginPages.cpp:148 calls `on_message`), inside an audit
  scope (PagesPluginCapabilityTrampoline.hpp, `ORCA_PY_AUDIT_SCOPE`); CPython raises `socket.getaddrinfo`
  before any lookup; PluginAuditManager.cpp maps it to the Socket category with the host as target (lines
  110, 1181), prompts inline on the UI thread and saves the Yes (1764-1765, 1842) to `network_socket`, which
  `has_network_permission` (1450) and `network_permission_matches` (313, bare host and address tuple, 356)
  also apply to the later `http.client.connect` and `socket.connect` to that host. Not yet seen in a real
  OrcaSlicer; if no Yes comes back, the page says to allow the address and press Search again. Without a
  click the page raises that dialog at most once per session, and only for a single new printer with none
  remembered for the preset.
- OrcaSlicer's network grants are exact hosts: `network_permission_matches` (PluginAuditManager.cpp:313)
  compares one host per entry, and the Plugins dialog refuses wildcards (docs/HLSD/plugin-permissions.md,
  "Persistence and editing"). There is no CIDR or "local network" grant, so the found printer's address
  cannot be declared at load before it is known.
- RTSP, HTTPS and whatever the built-in readers can't play start `ffmpeg`, which OrcaSlicer matches by its full command
  line: copying a stream and turning it into pictures are two commands, so a fallback between them can ask twice.

`tests/audit_guard.py` models these checks so the tests run Print, Send, Find certificate and
connect under them. It is a model: only a real OrcaSlicer shows the real behaviour.
