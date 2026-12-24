# Kobra X LAN protocol

What kobracontrol uses to talk to an Anycubic Kobra X on the local network. The knowledge comes from
[Kobralink](https://github.com/NatHacks/Kobralink) and
[KX-Bridge](https://gitea.it-drui.de/viewit/KX-Bridge-Release) (both GPL-3.0), which kobracontrol
credits. This page
lists facts only. Statements marked as observed were checked on a real printer running firmware
2.0.2.8; they are not claims about other firmware. The last section lists what is verified and what
is not.

The printer must have LAN mode enabled. There is no cloud path: Anycubic Cloud and access from outside
the LAN are not supported.

## Transports

| Port | Protocol | Use |
|---|---|---|
| 1900 (UDP multicast 239.255.255.250) | SSDP | Finding the printer on the network |
| 18910 | HTTP | Token, credential recovery, G-code upload |
| 9883 | MQTT 3.1.1 over mutual TLS | Status reports and commands |

## Finding the printer (SSDP)

Kobralink and KX-Bridge take the printer's IP from the user and have no discovery.

**Observed** on a Kobra X, firmware 2.0.2.8, 2026-11-15, with `scripts/discover.py` and hand-made searches
from a Mac on the same flat network:

- The printer answers every `M-SEARCH` with exactly **one empty UDP datagram** (0 bytes) sent from its own
  address: for `ST: ac:3dprinter:`, `ac:3dprinter:20030`, `ssdp:all` and `upnp:rootdevice`, sent to the
  multicast group or unicast to its port 1900, with `MX: 1` or `MX: 2`.
- It sent no `NOTIFY` during 40 s of listening on the group.
- Its `GET /info` answers with `cn`, `ctrlInfoUrl` (`http://<its own ip>:18910/ctrl`), `ctrlType` (`lan`),
  `deviceName` (`Anycubic Kobra X`), `deviceType` (`fdm`), `env`, `ip`, `modelId` (`20030`), `modelName`,
  `token` (32 characters), `usn` and `zone`.
- Other devices on the same network answer `ssdp:all` with ordinary `HTTP/1.1 200 OK` text replies.

From two other sources (not observed):

- Anycubic Slicer Next 1.x, `libssdplib.dylib` (strings in the binary, macOS): the search it sends is
  `M-SEARCH * HTTP/1.1`, `Host: 239.255.255.250:1900`, `ST: ac:3dprinter:{}`, `Man: "ssdp:discover"`,
  `MX: 5`, where `{}` is filled by the caller with a value not visible in the binary. Reading a reply,
  it looks for `ac:3dprinter:` and the fields `USN`, `modelId`, `ctrlType` (value `lan`) and `cn`; the
  slicer logs `cn={}, model={}, url={}`.
- [ianloic/anycubic-orca-plugin](https://github.com/ianloic/anycubic-orca-plugin) (AGPL-3.0, facts only,
  `anycubic_lan.py`), tested by its author on a Kobra S1 and a Kobra 3: it sends one `M-SEARCH` with
  `ST: ssdp:all` and `MX: 2`, listens 2.5 s and keeps replies containing `18910/info` or `ac:3dprinter`.

The reply came from the printer's port 1900. kobracontrol sends `ST: ac:3dprinter:` twice, 0.3 s apart, from the local address the system routes the
multicast group through, and listens 2.5 s; only when that finds nothing does it do the same with
`ssdp:all`. A sender is a candidate when it answers with an empty datagram (the Kobra X above) or with a
text reply containing `ac:3dprinter` or `:18910/`, from port 1900; any other text reply (a TV, a router)
is ignored and never probed. At most 4 senders are kept per search. It uses only the address the reply came from (never an address or URL inside it), only
when it is a private, link-local or loopback IPv4 address, reads at most 64 replies of at most 2048
bytes, and counts the sender as a printer only when its own `GET /info` answers with a LAN token.
`/ctrl` is always asked of that same address; a `ctrlInfoUrl` in `/info` is never followed.

## Credential recovery

1. `GET http://<ip>:18910/info` returns a token.
2. `POST /ctrl?ts&nonce&sign&did` returns an AES-128-CBC encrypted blob.
3. The decrypted blob holds the MQTT username, password, `deviceId` and `modeId`.

The Python standard library has no AES, so the plugin carries a small decrypt-only AES-128-CBC
(`aes.py`).

## TLS

- The MQTT broker requires a client certificate. The printer accepts only the certificate (subject
  `CN=AnycubicSlicer`) that Anycubic Slicer Next carries. It is a shared client identity, the same in
  every Anycubic Slicer Next install, so kobracontrol bundles it (`certs.bundled()`) in the package
  and the wheel. A copy found in the user's own install (Find certificate) overrides the bundled one.
- The printer's server certificate is self-signed and is not verified (see [SECURITY.md](../SECURITY.md)).
- OrcaSlicer's Python is 3.12 with OpenSSL 1.1.1w. The connection uses the cipher string
  `DEFAULT:@SECLEVEL=0`.

## MQTT topics

Publish to:

```text
anycubic/anycubicCloud/v1/{slicer|web}/printer/<modeId>/<deviceId>/<type>
```

Subscribe to:

```text
anycubic/anycubicCloud/v1/{slicer|web}/printer/public/<modeId>/<deviceId>/#
```

Over Anycubic Cloud the subscription is `anycubic/anycubicCloud/v1/+/public/<modeId>/<deviceId>/#`: Anycubic Slicer
Next's Workbench leaves the sender before `public` open (`printer`, `web`, `slicer`).

Message types: `info`, `status`, `print`, `tempature` (spelled this way by the printer),
`multiColorBox`, `light`, `fan`, `file`, `axis`, `skip`, `video`.

The printer has no G-code console channel. KX-Bridge and Kobralink, which offer Moonraker's
`printer.gcode.script`, map a few scripts (pause, resume, cancel, M104/M140) to the commands above and drop the rest.
The Dashboard's Activity widget is the page's own log: what the user asked for, what it answered and the printer's
state changes. Only a printer reached through Rinkhals' Moonraker takes typed G-code there (Settings > General >
G-code console, off by default; `gconsole.py`).

Observed on firmware 2.0.2.8: two MQTT sessions coexist. Another client (Kobralink) stayed
connected the whole time, and each client sees the reports the other one causes. kobracontrol still
keeps one connection per printer.

## Requests and replies

Observed on firmware 2.0.2.8:

- Every request is acknowledged at once on `<deviceId>/response` with empty `type` and `action`,
  code 0 and the request's `msgid`. The ack only means "received".
- The answer arrives later on `<type>/report`, with a `msgid` the printer made, code 200, state
  `done` or `success`, and the request's action. `info/query` is answered with action `report`.
- The report topic is shared with other clients. kobracontrol settles a request on the first report
  of that type and action that arrives after it published, whoever caused it. A report that carries
  the request's own `msgid` always settles it.
- A request can end in one of three ways: confirmed (a successful report), refused (a report with
  state `failed` or a code other than 0 or 200), or received without a result (only the ack came;
  for example `print/query` on an idle printer).

## Printing

1. Upload the file: multipart `POST /gcode_upload?s=<token>`. The printer answers
   `{"code":200,"data":{"gcode":"<name>"},"message":"success"}`.
2. Start it: MQTT `print/start` with `filepath`, `ams_settings.ams_box_mapping` and `task_settings`.

`ams_box_mapping` carries the filament-to-slot mapping chosen in OrcaSlicer's print dialog.
`taskid` is `"-1"` for LAN jobs.

### Filament sources: the spool holder and the ACE

`multiColorBox/report` lists one box per feeder. Box ids 0 to 3 are ACE units. Box id -1 is the print
head's own feeder: the spools on the printer's spool holder. With an ACE connected the head's fourth inlet
carries the ACE, so the holder has 3 positions: 3 + 4 = 7 sources with one ACE (KX-Bridge
`bridge_ams.py` `_aggregate_slots`, "ace_hub"; Kobralink `apps/api/src/bridge/ams.ts` `aggregateSlots`).
Holder positions carry the same slot fields as ACE slots (`status`, `type`, `color`), set on the printer or
with `multiColorBox/setInfo` on box -1. Neither reference reads RFID for them.

`ams_index` in `ams_box_mapping`, both references (`_slot_to_print_ams_index`, `slotToPrintAmsIndex`):

| Topology | Holder position n (0-2) | ACE unit u, slot s |
|---|---|---|
| holder and ACE (box -1 and 0..3) | n | 4 + u * 4 + s |
| ACE only (no box -1) | none | u * 4 + s |
| holder only (no ACE) | n (0-3) | none |

kobracontrol gives OrcaSlicer the ACE units first, each as the unit of its id, and the holder as the unit
after the last ACE, every unit with 4 trays (the Device tab draws no other size). A slot's number is its
tray: ACE 1 is 1-4, the holder 5-7.

OrcaSlicer refuses TPU in any AMS slot, whatever the printer (`resources/printers/filaments_blacklist.json`:
`{"type": "TPU", "action": "prohibition", "slot": "ams"}`); only its external spool, `vt_tray` (ams id 255), is exempt.
So the first loaded holder position holding TPU goes out as `vt_tray` instead of a tray of the holder unit (whose tray is
then empty), and a print mapped to it (`ams_mapping` -1, `ams_mapping2` `{"ams_id": 255}`) prints from that holder
position. TPU in an ACE stays an AMS tray, and OrcaSlicer's rule stands there.

Not seen on the printer this was written against (firmware 2.0.2.8): its `multiColorBox/getInfo` listed
only its ACE (box 0, `head_tools_model` 0). KX-Bridge's tests carry a Kobra X report with box -1 next to
box 0 (`head_tools_model` 1). The same printer's `getSliceParam` for a print started from ACE slot 1 read
back `ams_index` 4 and listed 8 filaments, which fits a numbering where 0-3 are the head's inlets and 4-7
the ACE's.

Over Anycubic Cloud the same boxes come from two places. Source: Anycubic Slicer Next's Workbench (macOS,
`Contents/Frameworks/libWorkbench.dylib`). **Not yet verified live** on a Kobra X with an ACE Pro over Anycubic Cloud.

- `GET /v5/printer/home?printer_id=<id>`: `data.printer.material_shelves` holds `multi_color_box` and
  `head_tools_model`, and `data.printer.has_multi_color_box` says whether there is a box. This is the cloud's own copy
  and can be old. kobracontrol reads it first and falls back to `GET /v2/printer/info?id=<id>`.
- `POST /work/operation/sendOrder` with `order_id` 1206 and `data` null (`http_getInfoMultiColorBox`) asks the printer,
  which answers with `multiColorBox/report` over MQTT. It is read only. kobracontrol sends it when it connects, after
  each command, and once a minute, and only to a Kobra X or a printer the cloud lists a
  box for. After the first report that carries slots, the REST copy is no longer applied until the next connection.

`filepath` must be the folder, `"/"`, with `filename` given separately. With `"/<name>"` the printer
ends the task with code 10111 ("abnormal end of task") about one second after the start. A start
report alone is therefore no proof that the print runs: kobracontrol watches `print/report` for a
few seconds after it.

### RFID tags and Spoolman (issue #155, experimental)

What a slot report carries about a tag, and nothing more (no tag UID, no raw tag pages, no NDEF payload):

- `sku` (string): the SKU written on the tag (Kobralink `docs/protocol.md` "ACE slot and feed values" and
  `packages/kobra-protocol/src/types.ts`; hass-anycubic_cloud `AnycubicSpoolInfo`; Anycubic Slicer Next's device page
  reads `slot.sku` and comments it as "sku has a value: RFID").
- `edit_status`: 0 recognised by RFID, 1 set by hand, 2 unknown (Kobralink, same section; Anycubic Slicer Next's device
  page documents the same three values and makes a slot with 0 read-only, "materials identified via RFID cannot be
  edited").
- `rfid` (number): Kobralink and the ACE's own serial protocol carry it as a read state, not an id
  (printers-for-people/ACEResearch `PROTOCOL.md`, `get_filament_info`: 0 not found, 1 failed, 2 identified,
  3 identifying). Slot `status` 8 is "reading RFID" (Kobralink).

The ACE only accepts NTAG tags in Anycubic's own page layout (page 4 starts `7B 00 65 00`; Simon-CR/ace2-pro-firmware-research
`docs/03-rfid-and-tags.md`, layout from DnG-Crafts/ACE-RFID), and the firmware reads the UID only to select the tag. So a
tag written for Spoolman in another format (a URL, OpenSpool JSON, a bare UID) is not reported at all; a tag written in
Anycubic's layout (ACE RFID apps) is reported with the SKU it carries. The printer never reports the UID.

Kobra Control therefore matches on the SKU: a slot's `tag` is its `sku` when `edit_status` is 0 (or not reported), and
with a Spoolman spool extra field set in Settings (`spoolman_tag_field`, off by default) the auto-link picks the one
unarchived, not empty spool whose field holds that SKU, before the colour match, and only when the slot's tag itself
changed: a spool linked by hand while the same tag stays in the slot keeps its link. A spool taken from another slot
says where it came from. A SKU two spools share names no spool (a factory
tag's SKU is the product's, the same on every spool of it), so it falls back to the colour match. Give each self-written
tag its own SKU to tell spools apart. "Remember" writes the slot's SKU into the linked spool's field: Spoolman refuses an
extra field that is not registered, so a missing one is registered first (`POST /api/v1/field/spool/<key>`, type text);
extra values are JSON-encoded strings and the spool's other extras are sent back unchanged. A field already registered with
another type is refused with its own message, and the tag field can never be `orca_filament_preset` (Remember would
overwrite the preset's name). `edit_status` 0 is also accepted as `"0"` or `0.0`, never as `false`.

Kobra X head hub slots (`box_id` -1, model_id 40002) report `edit_status` 1 (loaded) or 2 (unloaded) even for a
tapped tag, and keep `sku` after the slot is unloaded (`status` 4); seen on a Kobra X with self-written NTAG215 tags
(@Trentan, PR #188). So a hub slot's `tag` is its `sku` for `edit_status` 0, 1 or 2. Because the sku stays, an
untagged spool loaded without a tap still reports the earlier spool's sku (#198). A hub slot's tag is therefore new
only when it differs from the tag the slot had when last seen loaded (or when first seen in this OrcaSlicer session),
whatever it was in between: unload, tap another tag, load links; unload, load without a tap does not. Tapping the
same tag again can't be told from no tap, so it does not link either (link by hand). ACE Pro slots keep the rules
above. Once per printer per OrcaSlicer session, on the first box report after connecting (OrcaSlicer opened after a
spool was loaded, #189), a loaded ACE Pro slot whose tag names one spool is linked to it, with no colour fallback;
hub slots are left out (their sku may be cached), a tag two loaded slots read is skipped, and a link to an untagged
spool that still matches the slot's colour is kept as made by hand. When Spoolman does not answer, that sync is
tried again a minute later, without a notice. Samples taken before the first box report are not kept (the slots
then are a placeholder).

Not checked on a printer: whether a self-written tag's SKU reaches an ACE Pro's `sku` as written, and how long it stays
there after the spool is pulled.

### Print options (`task_settings`)

| Option | Field | Source | On the printer |
|---|---|---|---|
| Auto-leveling | `auto_leveling` 0/1 | Kobralink, KX-Bridge | verified |
| Vibration (resonance) compensation | `vibration_compensation` 0/1 | Kobralink, KX-Bridge | sent, effect not checked |
| Flow calibration | `flow_calibration` 0/1 | Anycubic Slicer Next 2.0.0.3 (`libmach_mqtt` PrintStart) | **not yet tried** |
| Time-lapse | `timelapse` `{status: 0/1, count: 0, type: 64}` | the field: Anycubic Slicer Next; `type` 64: Kobralink and KX-Bridge | **not yet tried** |

The printer echoes `bed_leveling`, `flow_calibration` and `time_lapse` in `buried/report` action
`PrintStart`; that is how a test print can confirm them. `info/report` `features` says which options
the printer has (`flow_calibration_support`, `camera_timelapse_support`, ...); the plugin drops an
option the printer marks unsupported.

OrcaSlicer's Print dialog: Flow Dynamics Calibration shows when bit 16 of the status push's `home_flag`
is set (`DeviceManager.cpp` `parse_home_flag`, which overwrites `support_flow_calibration`).
Timelapse always shows but is greyed out and off unless the push says `support_timelapse: true`
(`is_support_timelapse` defaults to false); the plugin sends it from `features.camera_timelapse_support`.
Both start ticked for a printer the dialog has no saved choice for, so the plugin sends flow calibration
and time-lapse only when the dialog's choice and its own Print defaults setting (off by default) are both
on. Auto-leveling follows the same rule with its setting (on by default), since Bed Leveling also starts
ticked. Vibration compensation is never offered (`SelectMachine.cpp` passes false), so the plugin's own
setting is used for OrcaSlicer prints.

Over Anycubic Cloud the options depend on the printer's model. Source: Anycubic Slicer Next 2.0.0.7 (macOS,
`libcloud_sdk_cpp.dylib` and the slicer binary). **Not yet verified live** on a Kobra S1 or any other printer.

- `GET /v2/device/getPrintOption` (`CloudClient::PrintOptions`) on the workbench API host, signed as every call, with an
  empty body. `data` is a list of `{machine_type, name, option: [{function_name, function_des, name}, ...]}`, one entry
  per model. `RemotePrintingDialog::SetFunctionObj` shows a switch for each `option[].name` among `auto_leveling`,
  `vibration_compensation`, `camera_timelapse` and `flow_calibration` (also `ai_detect` and `dry_mode`, which
  kobracontrol leaves off).
- `RemoteManger::SendRemotePrint` then sends the print as order 1 (`POST /work/operation/sendOrder`, `project_id` 0)
  with `data.task_settings` holding `ai_detect`, `camera_timelapse`, `auto_leveling`, `vibration_compensation` and
  `flow_calibration` as `0`/`1` (no `dry_mode` or `drying_settings`).

kobracontrol reads the list once per connection (the account keeps it for an hour, asked again after a failure
five minutes later) and matches the printer's model code against `machine_type`. Only the listed options show in
the Files tab and the print setup window, and only they go in the order, as `0`/`1`. Before the list is read, when it
can't be read, or for a model it leaves out, no option is offered and the order is the verified
`{"ai_detect": 0, "camera_timelapse": 0}`. If Anycubic refuses an order with the extra options, it goes once more with
only `ai_detect` and `camera_timelapse`. Save diagnostics includes what the list gave for the printer
(`printOptions/cloud`).

### What the printer reads from the G-code

Observed on firmware 2.0.2.8: `file/fileDetails` for a file on the printer gives the picture as a PNG
(`thumbnail`, `png_image`, base64), `printer_model`, `paint_infos` (each filament's `material_type`,
`paint_color` and `filament_used`), `layer_count`, `estimated_time_s` and `print_parameters` (layer height,
infill, walls, speeds, temperatures). OrcaSlicer writes the picture in the thumbnail block after the header
and the settings in the config block at the end. A file without either has not been tried, so what the
screen shows then is not known; the plugin warns before sending such a file (`gcode_check.py`,
[setup.md](setup.md) section 7) and sends it unchanged.

## Skipping objects

| Message | Data | State |
|---|---|---|
| `skip/start` | `{objects_skip_parts: [name, ...]}` | from Anycubic Slicer Next; not tried on a printer by this plugin |
| `skip/query_obj` | none | answered with `{objects_skip_parts: []}` in tests/kobra_print_capture.json |
| `skip/report` | `objects_skip_parts` (or `skipped`, `skipped_parts`): the objects skipped so far | read from the printer |

The printer names a file's objects in `file/fileDetails` (`objects_skip_parts`, for example
`obj_1_Object_1.stl_id_0_copy_0` on firmware 2.0.2.8) and skips them by those names. It gives no outline for them:
`fileDetails` also carries `svg_image`, whose content is not known (anycubic_ha_local could not display it either), so
it is not used. The Dashboard's plate picture (GitHub #205) draws the outlines from the G-code itself instead: with
OrcaSlicer's Process > Others > **Exclude objects** on, the sliced file has one Klipper-style line per object right
after `; EXECUTABLE_BLOCK_START`:

```text
EXCLUDE_OBJECT_DEFINE NAME=Cube.stl_id_0_copy_0 CENTER=100,110 POLYGON=[[90,100],[110,100],[110,120],[90,120]]
```

`gcode_check.objects` reads those lines (the first run of them, at most 16 MiB in, 256 objects of at most 256 points)
and the bed from the config block's `printable_area`, as Print or Send upload the file. A printer name is matched to
the same `NAME`, or to the one `NAME` it ends in after `_` (the `obj_1_` prefix). Only files sent from this
OrcaSlicer session have outlines; any other file's objects are listed by name only.

`skip/*` is Anycubic's LAN MQTT. Over Anycubic Cloud no skip order is known, and Rinkhals' Moonraker is not asked for
Klipper's `EXCLUDE_OBJECT` (whether Anycubic's Klipper build carries it is not known), so `can.skip` is false for both
and the page says why instead of offering the skip.

## Files on the printer

| Message | Data | State |
|---|---|---|
| `file/listLocal` | `{page_num: 1, page_size: 200, path: "/"}` | verified on firmware 2.0.2.8 |
| `file/fileDetails` | `{root: "local", filename}` | verified on firmware 2.0.2.8 |
| `file/deleteBatch` | `{root: "local", files: [{path: "/", filename}, ...]}` | verified on firmware 2.0.2.8 |

That is the whole file interface known for the local network: list the storage's root, read one file's details,
delete one or several files in one message, and upload (under Printing). The Files tab does exactly that: a list with
multi-select and one `deleteBatch` for the selection.

- **No folders to work with.** `listLocal` answers with `is_dir` records too (firmware 2.0.2.8 reports one,
  `test_model`, shown on the printer as "Built-in Files"), and the request carries a `path`, but listing any path other
  than `"/"` has never been sent to a printer, by this plugin or by Kobralink or KX-Bridge, which both list `"/"` and
  drop the folder records. The plugin does the same.
- **No move, no rename, no new folder.** No message for any of them is known. The printer reports the feature
  `file_rename_support`, but the message behind it has not been read anywhere. So the Files tab shows no folder tree
  and no "Move to". A switch over the list changes between **Print files** and **Time-lapses**, the printer's two lists
  (`listLocal` and `listVideo`); nothing can be moved between them.
- **No download**, of a file or of a video.

## Time-lapse videos

| Message | Data | On the printer |
|---|---|---|
| `file/listVideo` | `{page_num: 1, page_size: 200, path: "/", keyword: ""}` | verified on firmware 2.0.2.8 |
| `file/deleteVideo` | `{path: "/", filename}` | verified on firmware 2.0.2.8 |

`listVideo` is answered on `file/report` with action `listVideo`, code 200 and `data.records`, one per
video: `filename` (such as `cube-20261116215053_8.mp4`), `main_file_name` (the print), `createTime`
(unix seconds, where `listLocal` has milliseconds), `duration` (seconds), `fileSize` (bytes),
`fileKey` and `file_image` (the name of a cover picture on the printer). A print that was stopped
before the first frame leaves a record with `duration` 0 and about 156 bytes.

`deleteVideo` and its two fields come from Anycubic Slicer Next's `VideoDelete {path, filename}`;
`path` is the folder, as in a `deleteBatch` entry. Verified on a Kobra X with firmware 2.0.2.8 on
2026-11-16: the printer answers on `file/report` with
`{"action": "deleteVideo", "code": 200, "data": null, "msg": "done"}`. The plugin takes action `deleteVideo`
with code 0 or 200 as success.

No LAN route is known yet for fetching a video or its cover picture, so the plugin lists and deletes
the videos and does not download them. Both messages are sent while the printer is idle and while it
prints.

## Printer details and Print Assist

From Anycubic Slicer Next 2.0.0.3's Workbench page (its web bundle in `libWorkbench.dylib`), sent on
the `web` topic. **None of these answers has been captured from a Kobra X yet.**

| Message | Data | Answer read |
|---|---|---|
| `info/net` | `{}` | `info/report` `mac` (or `machine_mac`) |
| `info/statistic-query` | none | `info/report` `print_total_minutes`, `print_count`, `material_used_gram_value` (or `material_used_value`, grams); also pushed as action `statistic-reported` after a print (firmware 2.0.2.8 sent that action with no counters) |
| `info/setPrinterName` | `{printerName}` | `info/report` |
| `properties/read` | `["assistant_settings"]` | `properties/report` `assistant_settings: [{option, value}]`, maybe wrapped as `{value: [...]}` |
| `properties/write` | `{assistant_settings: [{option, value}]}` | `properties/report` |
| `print/update` | `{taskid, settings: {fan_speed_pct}}` | the part fan during a print, sent after `fan/setSpeed` (which is always sent) |

The plugin sends the three reads (`info/net`, `info/statistic-query`, `properties/read`) only while the
printer is idle, once per connection, and refuses a write while they are out. A `properties/write`
is settled only by a `properties/report` with action `write`, a rename only by an `info/report` with
action `setPrinterName`: the periodic `info/report` and other clients' answers share those topics.
Without such an answer the page says the change was sent; the next status shows the printer's value.

Print Assist options: 0 belt detection, 1 lost step recovery, 3 filament break alert, 4 filament jam
alert, 5 remaining filament detection. An option missing from the answer is not supported. Auto-feed
(option 2 in Anycubic's page) is written with `multiColorBox/setAutoFeed`, one message per ACE.
The camera light is `light/control {type: 3, status, brightness}` with brightness 100 on, 0 off, as
Anycubic Slicer Next sends it.

### Job phases

During a job the printer reports its phase on `print/report` with action `start`: `checking`,
`printing`, `hotbed_heating`, `nozzle_heating`, `ace_filament_unfeeding`, `ace_filament_feeding`,
`nozzle_purging`, `nozzle_wiping`, `nozzle_cooling`, `auto_leveling`, `z_offset_calibrating`,
`frequency_sweeping`, `hotbed_cooling_off`, `nozzle_cooling_off` and `finished`. A phase other than
`printing` is preparation; kobracontrol shows the job as printing and keeps the last progress,
layer and time values, because the printer reports 0 meanwhile. `print/report` with action
`getSliceParam` is an answer to another client and is not a job state.

A job that the printer ends itself reports `stoped` with a code other than 0 or 200 (for example
10111); kobracontrol shows that as an error. `stoped` with code 200 is a cancel.

Before the first layer the printer cycled through all four ACE slots twice, about 11 minutes of
preparation for a 5 minute print. The plugin's `print/start` matches Kobralink's field for field
apart from `filepath`, and the G-code holds only the `G9111` start macro, so this is believed to be
firmware behaviour. It is not confirmed.

## Reports

Observed on firmware 2.0.2.8:

- `info/report`: `state` is only `free` or `busy`. `project` is null when idle and a dict during a
  job. `last_project` is not updated for LAN jobs. `features` holds `*_support` booleans.
- `urls.rtspUrl` is in fact an HTTP-FLV URL, `http://<printer>:18088/live/<token>`. It plays
  without `video/startCapture`.
- `multiColorBox/report`: box fields `auto_feed`, `drying_status` (`status`, `target_temp`,
  `duration`, `remain_time`), `humidity`, `temp`, `loaded_slot` and `model_id`; slot fields
  `brand_name`, `color`, `consumables_percent`, `material_name`, `status`, `type` and `weight`.
  `remain_time` counts minutes (measured). The reported `duration` (86400) is not used for display.
- `file/report`: `listLocal` timestamps are milliseconds. `fileDetails` data is
  `{root, filename, file_details{...}}`; the plugin matches it to the file it asked for, because other
  clients poll the same topic.

## Motion and heating

Observed on firmware 2.0.2.8:

- `axis/move` with `{axis: 5, move_type: 2}` homes X, Y and Z. It answers only when finished, after
  about 23 to 41 s; `info` state is `busy` meanwhile.
- Jog: `axis` 1 = X, 2 = Y, 3 = Z; `move_type` 1 = plus, 0 = minus.
- Heating when idle: `tempature/set` with `type` 2 and `target_nozzle_temp` / `target_hotbed_temp`.
- Chamber (S1 Max): the `temp` object also carries `curr_chamber_temp` and `target_chamber_temp` (field names from the
  anycubic-cloud-api tests; a Kobra S1 sends zeroes).
- Setting the chamber target (S1 Max, UNTESTED on a printer). Source: Anycubic Slicer Next 2.0.0.7 (macOS), its device
  page (the Vue app zipped inside `Contents/Frameworks/libWorkbench.dylib`): `mqtt_set_tempature` / `http_set_tempature`
  in `js/app.js` and `buildSeparateTemperaturePlans` / `buildChangedPrintUpdateSettings` in the control save-plan chunk.
  - Idle: its own `tempature/set`, never merged with the nozzle or bed:
    `{"type": 0, "target_hotbed_temp": 0, "target_nozzle_temp": 0, "target_chamber_temp": N}` (cloud order 1216).
  - Printing: `print/update` with `{"taskid": ..., "settings": {"target_chamber_temp": N}}` (cloud order 6).
  - Limits: the app's built-in machine table gives machine_type 20029 (Kobra S1 Max) `chamber_temp_limit` [0, 65];
    no other model in that table has one. The app shows the chamber control once a printer reports a chamber limit or
    `curr_chamber_temp` / `target_chamber_temp`; Kobra Control shows it for model 20029 once `curr_chamber_temp` arrives.
  - Gating as for the nozzle and bed: over Anycubic Cloud it is off with them (`PRINT_SETTINGS_ENABLED`); through
    Rinkhals it is refused (no chamber G-code is known).

## Camera

The printer announces the stream URL in `info/report` (`urls.rtspUrl`). On firmware 2.0.2.8 it is
an HTTP-FLV URL and plays without `video/startCapture`. The plugin sets the Device tab's stream mode
from the URL's scheme (`http`, `https` or `rtsp`). MQTT `video/startCapture` asks the printer to
start the stream. The stream is H.264 (High, 1280x720, about 10 fps, a keyframe a second) in FLV,
video only, about 370 kbit/s (measured on a Kobra X). The tab's camera remuxes it to fragmented MP4
for the page's own player (`fmp4.py`); `ffmpeg` is the fallback. The printer sets that frame rate: the plugin
passes on every frame and caps nothing below 30 a second. The Device tab camera plays the URL the
plugin returns, with OrcaSlicer's own ffmpeg.

Settings > Camera > Camera stream URL, blank by default, replaces that announcement for the printer
in use (each saved printer keeps its own). Use it when another program holds the camera, for example
Rinkhals `mjpg-streamer` (`http://<printer>:8080/?action=stream`) or a go2rtc / HTTPS proxy in front
of it. HTTP FLV plays in the page, plain HTTP MJPEG is read by the plugin, and HTTPS, RTSP and a URL with a login go
to `ffmpeg` (H.264 copied, anything else decoded; [setup.md](setup.md#camera-stream)). A blank URL keeps the
printer's own stream. That stream is opened only when its host is the printer: the same name, or a
literal IP the printer's hostname resolves to. A name the printer announces is never looked up, and a
lookup that fails or runs out of time leaves the stream closed. An IP the name resolves to that is this
computer's own (loopback), `0.0.0.0` or multicast is never accepted, and the stream is opened at the literal IP
that was checked, so a later DNS answer can't move it. ffmpeg runs with `-protocol_whitelist` (`http,https,tcp,tls`,
or `rtsp,rtp,tcp,udp` for RTSP), so a redirect or a playlist can't make it read a file, a pipe or a concat list.
A user name and password in the URL go to ffmpeg only: the page's `status.camera_url` and camera errors show
`[hidden]` in their place, and so does Save diagnostics. The Device tab's page can't set or change the URL, also
not through Settings > Printers.

## Verified on a real printer

Checked on firmware 2.0.2.8, through the plugin's service layer outside OrcaSlicer: certificate
search, credentials, connect, status, ACE slots, file list, details, upload and delete, light,
camera stream URL, home, jog, idle heating, print from a `.3mf` with a slot mapping, finish
detection, and filament usage tracking of the job.

## Not yet verified

- On the printer: pause, resume, stop, filament feed and retract, drying start and stop, slot edit,
  skip objects, speed mode, Spoolman booking and the RFID tag match; flow calibration and time-lapse in `print/start`;
  everything under "Printer details and Print Assist". (The time-lapse messages `file/listVideo` and
  `file/deleteVideo` are verified.)
- Inside OrcaSlicer itself: nothing has been tested there. That covers the Device tab, the Print
  dialog, the permissions dialog and the Device tab camera with OrcaSlicer's bundled ffmpeg.

## Credit

Protocol details come from Kobralink's `packages/kobra-protocol` and from KX-Bridge. See
[NOTICE.md](../NOTICE.md). kobracontrol is independent and is
not made or supported by Anycubic.
