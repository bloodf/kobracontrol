# Anycubic models

Which Anycubic printers Kobra Control drives, how it tells them apart, and where each fact comes from. The table in
code is `src/kobracontrol/profiles.py`; this page explains it.

## How the model is known

The printer names its model when Kobra Control logs in: the decrypted `/ctrl` answer carries `modeId` (the model
code) and `modelName`. The model code is also part of every MQTT topic
(`anycubic/anycubicCloud/v1/printer/public/<modeId>/<deviceId>/...`), so Kobra Control already talked to whatever the
printer said it was. A printer whose `/ctrl` answer has no `modeId` is known by the `modelId` of its `/info` answer,
else by the model its `modelName` names; only a printer that says none of these is taken for a Kobra X.

The model decides:

- the highest nozzle and bed temperatures the page and OrcaSlicer's Device tab let you set, and the clamp in the
  plugin itself (`service.cmd_set_temp`);
- whether a refused MQTT login means "another app holds the printer" (one-client printers, below);
- whether a file sliced for another printer gets the "sliced for another printer" warning;
- the model OrcaSlicer is told about (Device tab, printer agent).

A model code that is not in the table connects **read-only**: status and files show, but heating, moving, feeding,
drying and printing are refused with a message that names the code. Pause, resume and stop stay available, so a print
started elsewhere can still be stopped.

## The table

| Model | Code | LAN on stock firmware | Nozzle / bed max | Bed (mm) | Feeder | Camera | One client | Status |
|---|---|---|---|---|---|---|---|---|
| Kobra X | 20030 | yes | 320 / 120 | 260 x 260 x 260 | head feeder box (-1) + ACE | `/live/<token>` | no | verified, firmware 2.0.2.8 |
| Kobra 3 / Combo | 20024 | yes (firmware 2.3.3.9 and later) | 300 / 110 | 255 x 255 x 260 | ACE | `:18088/flv` | yes | experimental |
| Kobra 3 V2 | 20027 | yes | 300 / 110 | 255 x 255 x 260 | ACE | `:18088/flv` | yes | experimental |
| Kobra 3 Max | 20026 | yes (inferred) | 300 / 90 | 426 x 420 x 501 | ACE | `:18088/flv` | yes | experimental |
| Kobra 3 Max V2 | 20032 | yes (inferred) | 300 / 90 | 426 x 420 x 501 | ACE | `:18088/flv` | yes | experimental |
| Kobra S1 / Combo | 20025 | yes | 320 / 120 | 250 x 250 x 250 | ACE | `:18088/flv` | yes | experimental |
| Kobra S1 Max | 20029 | yes (firmware 2.6.9.6, 2.7.1.4) | 350 / 120 | 350 x 350 x 350 | ACE | `:18088/flv` | yes | experimental |
| Kobra 4 | 20028 | yes (listed by anycubic_ha_local) | 300 / 100 | 260 x 260 x 260 | ACE | `:18088/flv` | yes | experimental |
| Kobra 2 Pro / Plus / Max | 20021 / 20022 / 20023 | no | 260 / 110 | 220 / 320 / 426 | none | none | – | Anycubic Cloud only (opt-in, experimental) |

"Experimental" means: same LAN protocol by every public source, never tried with Kobra Control. The page shows a
notice on these printers and asks for testers.

Not covered: the Kobra 2 Neo, the original Kobra, Kobra Go, Vyper and other Marlin printers have no network protocol
Kobra Control could use.

## Anycubic Cloud

A printer chosen under Settings > Anycubic Cloud is reached through Anycubic's servers (`cloud.py`): status from the
account's MQTT reports plus the printer and job lists every 15 s, and print, pause, resume and stop as REST orders,
each after a fresh look at the printer and its job. The model code comes from the printer list (`machine_type`); the
same table applies, and a Kobra 2 code counts as known there. The ACE units come from the printer's details
(`/v2/printer/info` `multi_color_box`, one object or a list, as hass-anycubic_cloud reads them; an ACE 2 Pro is model
40002 there as on the LAN). A cloud print sends the slot mapping as `ams_info`, the same entries as the
LAN's `ams_box_mapping`.

The Files tab can list, print and delete G-code in cloud storage, on the printer or on USB where supported.
A stored cloud file is checked again against the selected account, printer and file ID. When several files
share a name the tab shows the newest. The native file manager only supplies a name, so it cannot safely
choose between them. Cloud storage deletion also requires unique names.

ACE slot actions, the light and the optional Agora camera depend on model and platform support. The
Kinesis camera is unsupported. Manual motion, homing, temperature and fan controls, speed changes and
ACE drying remain unavailable over the cloud. See [current limits](../README.md#anycubic-cloud-opt-in-experimental).

### LAN mode off

A Kobra 3 or Kobra S1 family printer is either in LAN mode or in Anycubic Cloud mode. In cloud mode it still answers
`GET /info` on port 18910, with `ctrlType: "cloud"` and no LAN token (anycubic_ha_local). Kobra Control then says the
printer was found but LAN mode is off, and where to turn it on (Settings > Network > LAN mode on the printer's
screen), instead of "no printer answered". Save diagnostics lists each address the search found with this reason.

## One client at a time

The Kobra 3 and Kobra S1 families accept one LAN MQTT client at a time (anycubic_ha_local and Printer Tools notes).
When Anycubic Slicer Next, Home Assistant, Kobralink or another OrcaSlicer is connected, the printer refuses the login.
After three refused logins in a row Kobra Control says which app is the likely cause and stops retrying on a timer; the
**Try now** button tries again. The Kobra X accepted two clients at once on the owner's printer, so it keeps retrying as
before.

## Sources

- Model codes: anycubic_ha_local `custom_components/anycubic/anycubic_local/const.py` and Rinkhals `tools.sh`
  (both list 20021 to 20030). The Kobra 3 Max V2's 20032 is the code an owner's printer reported (GitHub #245).
- Bed sizes: Anycubic Slicer Next's own machine profiles (`printable_area`, `printable_height`). The Kobra 3 Max V2's
  come from OrcaSlicer's machine profile (`fdm_anycubic_kobra_3_max_v2_common.json`).
- Temperature maxima: Anycubic's published specifications (store pages and wiki). The Kobra X keeps Kobralink's
  320 / 120 (`packages/shared/src/control.ts`), because its machine profile sets none. The Kobra 2 values are the
  cloud's `temp_limit` for a Kobra 2 Pro. Anycubic's Kobra 3 Max V2 page lists a 300 °C nozzle in its specification
  table and 350 °C elsewhere; Kobra Control keeps 300 until a tester confirms the printer takes more.
- Payloads for the tests (`tests/test_models.py`): the Kobra 3 info report from Rinkhals `docs/firmware/mqtt.md`
  (firmware 2.3.5.3), the Kobra S1 Max reports from anycubic_ha_local `tests/fixtures` (firmware 2.6.9.6). Addresses
  and ids are replaced.
- Camera: Rinkhals and anycubic_ha_local report `http://<printer>:18088/flv` as `rtspUrl` on the K3 and S1;
  `camera_url_for` follows that URL when its host is the printer (the same name, or the IP the printer's
  hostname resolves to). When Rinkhals `mjpg-streamer` holds the camera, set Settings > Camera > Camera
  stream URL to that stream instead (`http://<printer>:8080/?action=stream`, or a go2rtc / HTTPS proxy).
  The plain HTTP one needs no ffmpeg.
- Camera frame rate: Kobra Control shows up to 30 frames a second, but stock firmware encodes the `:18088` LAN stream
  itself and sets its rate: about 10 measured on a Kobra X (firmware 2.0.2.8), often 10 to 15. See
  [Camera stream](setup.md#camera-stream).

## What a tester should check

For each experimental model, in this order (nothing below moves or heats the printer unless you click it):

1. The tab connects and shows the right model name, firmware and temperatures.
2. The ACE slots show the right materials and colours (no head feeder box on these models).
3. The camera turns on.
4. The temperature fields stop at the limits in the table.
5. Print a small file from the Files tab, then from OrcaSlicer's Print button with the kobracontrol printer agent.
6. Pause, resume and stop a print.
7. With Anycubic Slicer Next open and connected to the printer, Kobra Control shows the "takes one app at a time"
   message instead of retrying.

Then press Settings > General > **Save diagnostics** and send the file it names (Open folder shows it), with the
model, firmware and what happened. The report holds the versions, how the printer is reached, what the network
search found at each address and why it was not used, and the latest `kobracontrol:` log lines, with passwords,
tokens, serial numbers and addresses hidden. No Python or log hunting is needed.

Developers can also run the read-only probe. It needs the whole repository (Code > Download ZIP, or a clone), not
[probe.py](https://raw.githubusercontent.com/bloodf/kobracontrol/main/scripts/probe.py) alone. Do not use "Save page
as" on GitHub's page for the file: that saves HTML, and Python stops at line 1 with a SyntaxError.

```sh
python3 scripts/probe.py <printer-ip>
```

It prints the report and also writes it to `scripts/probe-output.txt` (masked like Save diagnostics), so no `> out.txt`
redirection is needed; `--out FILE` picks another file.
