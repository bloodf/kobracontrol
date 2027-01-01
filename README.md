<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/kobracontrol-hero-dark-en.png">
    <img alt="Kobra Control: run your Anycubic printer from OrcaSlicer over your LAN" src="assets/readme/kobracontrol-hero-light-en.png" width="100%">
  </picture>
</p>

<h1 align="center">🟣 Kobra Control</h1>
<p align="center"><b>Run your Anycubic Kobra printer from OrcaSlicer over your LAN.</b><br><sub>An OrcaSlicer plugin · by bloodf</sub></p>

<p align="center">
  <a href="https://cloud.orcaslicer.com/p/59c786285255"><img alt="Install from Orca Cloud" src="https://img.shields.io/badge/Orca_Cloud-Install-6240c8?style=for-the-badge"></a>
  <a href="https://github.com/bloodf/kobracontrol/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/bloodf/kobracontrol?style=for-the-badge&color=6240c8"></a>
  <img alt="OrcaSlicer 2.5+" src="https://img.shields.io/badge/OrcaSlicer-2.5%2B-555?style=for-the-badge">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/bloodf/kobracontrol?style=for-the-badge&color=555"></a>
</p>

<p align="center">
  <a href="#-install">Install</a> · <a href="#-features">Features</a> · <a href="#-how-to-use">How to use</a> · <a href="#-faq">FAQ</a> · <a href="README.pt-BR.md">Português</a>
</p>

## ✨ What it does

Kobra Control (`kobracontrol`) is an OrcaSlicer 2.5 plugin for Anycubic printers with a LAN mode: the Kobra X, and (experimental) the Kobra 3, Kobra 3 V2, Kobra 3 Max, Kobra 3 Max V2, Kobra S1, Kobra S1 Max and Kobra 4. It talks to the printer directly on your local network, and OrcaSlicer's own Print and Send reach the printer through it with no OrcaSlicer setting to change: Kobra Control opens its own print setup window and starts the print. OrcaSlicer's printer agent mode is optional and best left off: with it off, OrcaSlicer's Device tab shows the whole Kobra Control page. It also adds a **Kobra Control** tab with a dashboard, the camera, the ACE filament slots, the printer's files and Spoolman. It needs no cloud account and no extra Python packages; an opt-in Anycubic Cloud connection covers printers without a LAN mode.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/kobracontrol-dashboard-dark-en.png">
    <img alt="The Dashboard during a print: 37 % done, time left, nozzle and bed temperatures, the camera picture and the filament slots" src="assets/readme/kobracontrol-dashboard-light-en.png" width="100%">
  </picture>
</p>

## 📦 Install

Kobra Control is listed on Orca Cloud: open [its page](https://cloud.orcaslicer.com/p/59c786285255) and subscribe. Subscribing downloads it but does not turn it on. Then, in OrcaSlicer:

1. Open the plugin list. On macOS: **File > Plugins** in the menu bar at the top of the screen. On Windows and Linux: click the small **▾** arrow next to **File** at the top left of the OrcaSlicer window, then **Plugins** (it is not inside the File menu there).
2. The first column of the list is headed **Activate**. Tick the box in that column on the **Kobra Control** row.
3. Allow what OrcaSlicer asks for. The **Kobra Control** tab appears next to Prepare, Preview and Device.

To turn it off again, untick the same box. To remove it, select **Kobra Control** in the same list and uninstall it there, or unsubscribe on Orca Cloud.

From a file:

1. Download `kobracontrol_any.whl` from the [latest release](https://github.com/bloodf/kobracontrol/releases/latest).
2. In OrcaSlicer open the plugin list (macOS: **File > Plugins**; Windows and Linux: the **▾** arrow next to **File** > **Plugins**), choose **Install local plugin** and pick the wheel.
3. Tick its box in the **Activate** column and allow what OrcaSlicer asks for. The **Kobra Control** tab appears next to Prepare, Preview and Device.

| Requirement | Detail |
|---|---|
| OrcaSlicer | 2.5.0 or newer, the stock build. No patched build is needed. |
| Printer | An Anycubic printer from the list below on the same network, with LAN mode enabled. The Kobra X is checked on firmware 2.0.2.8. |
| `ffmpeg` | Optional. The Kobra Control tab plays the camera with its built-in player; `ffmpeg` is only needed when that player can't (an RTSP stream, or a system without H.264 video support, possible on Linux). The Device tab camera works without it. |
| Anycubic Slicer Next | Not required. The client certificate the printer asks for is bundled. |
| Spoolman | Optional, for spool tracking. |

### Supported printers

The printer says which model it is when Kobra Control logs in, and Kobra Control picks that model's limits (most of all the highest nozzle and bed temperatures it lets you set). All of these printers use the same LAN protocol according to every public source (Kobralink, KX-Bridge, Rinkhals, anycubic_ha_local), but only the Kobra X has been tried with Kobra Control. The others are **experimental: testers are welcome**. If you own one, please [open an issue](https://github.com/bloodf/kobracontrol/issues) with what worked and what did not. The full table and its sources are in [docs/models.md](docs/models.md).

| Printer | Model code | Status | Nozzle / bed max |
|---|---|---|---|
| Kobra X | 20030 | Verified (firmware 2.0.2.8) | 320 / 120 °C |
| Kobra 3, Kobra 3 Combo | 20024 | Experimental | 300 / 110 °C |
| Kobra 3 V2 | 20027 | Experimental | 300 / 110 °C |
| Kobra 3 Max | 20026 | Experimental | 300 / 90 °C |
| Kobra 3 Max V2 | 20032 | Experimental | 300 / 90 °C |
| Kobra S1, Kobra S1 Combo | 20025 | Experimental | 320 / 120 °C |
| Kobra S1 Max | 20029 | Experimental | 350 / 120 °C (chamber 65 °C, experimental) |
| Kobra 4 | 20028 | Experimental | 300 / 100 °C |

The Kobra 3 and Kobra S1 families let only one app at a time connect over the LAN. If Anycubic Slicer Next, Home Assistant or Kobralink is connected, Kobra Control says so and waits for you to press **Try now** instead of trying again and again. A printer that reports a model code not in this list connects read-only: you see its status and files, but heating, moving, filament and printing stay off until its model is added. The Kobra 2 series has no LAN mode on stock firmware: it works through Anycubic Cloud (below).

### Anycubic Cloud (opt-in, experimental)

**You can use Anycubic Cloud directly from OrcaSlicer without installing or opening Anycubic Slicer Next.** For a Kobra 2, Kobra 2 Pro, Plus or Max, or a printer you keep in cloud mode, turn on **Settings > Anycubic Cloud**. Choose **Sign in at Anycubic** to open the sign-in page in your browser. Copy the final address starting with `https://login/?code=` back into Kobra Control, even if the browser cannot open that page. Select your printer by name. The [setup guide](docs/setup.md#anycubic-cloud) covers the steps and confirmation before printing.

Kobra Control never sees your password. It saves the account session for the next OrcaSlicer launch and retries temporary network failures. Settings shows the sign-in expiry date and prompts you in the last two weeks. If Anycubic refuses a renewed session, sign in again. If you already have Anycubic Slicer Next, choose **Optional import from Anycubic Slicer Next** to use its saved sign-in instead.

| Over the cloud | |
|---|---|
| Works | Status (temperatures, job, progress), the ACE slots (loading and unloading filament, editing a slot, auto-feed; the cloud reports no remaining filament, so it shows as unknown), print from OrcaSlicer or the tab, pause, resume and stop (pause and resume ask first), the Files tab (your Anycubic Cloud files, the printer's own files and its USB stick: list, print, delete), the print options Anycubic Cloud lists for your model (experimental: auto-leveling, vibration compensation, flow calibration and time-lapse, the same list Anycubic Slicer Next 2.0.0.7 uses; a model without any gets none), the light (experimental: on and off buttons, as the cloud doesn't report its state; if the light doesn't change, your printer doesn't support it over the cloud yet), the camera (experimental: played in the page through Agora, as Anycubic's own app does; on Linux only when OrcaSlicer's web view has WebRTC; on Windows not in the Kobra Control tab, which OrcaSlicer loads as a page without the browser features the encrypted camera needs (not a secure context, so no Web Crypto). OrcaSlicer's Device tab may play it there, untested on Windows with a real camera so far: it needs printer agents off, **Accept uploads from OrcaSlicer** on in Settings > Upload bridge, and the printer preset's Connection on the bridge (Host Type OctoPrint, the bridge's address and API key, Device UI empty). Kobra Control sets that up by itself only for a preset with no Printer Agent and no print host of its own; and not yet for printers whose cloud camera uses Amazon Kinesis Video Streams) |
| Off until confirmed on a real printer | Nozzle and bed temperatures, the fan and the speed mode during a print, and ACE drying. They are built but turned off, because they heat the printer and nobody has confirmed them on a real one yet. The page greys them out and says why. |
| Does not | Moving, homing, heating or the fan while idle. The page leaves them out or turns them off and says why. |
| Goes to Anycubic | Your sign-in token, the printer list, the print files you send (unchanged) and the print, ACE, file and light orders you give, to `cloud-universe.anycubic.com`, `mqtt-universe.anycubic.com` and Anycubic's file storage on Amazon S3 |
| Camera | The cloud camera is optional. When enabled, the page uses an Anycubic viewing ticket to receive video from Agora via WebRTC. |
| Kept on your computer | `cloud.json` in the plugin's storage folder (readable only by you on macOS and Linux), never logged. **Sign out** deletes it. |

**The risk.** Kobra Control uses Anycubic's unofficial app interface the way Anycubic Slicer Next does. Anycubic can change or block it at any time, and using it may be against Anycubic's terms: your account could be limited. Signing in may end the session Anycubic Slicer Next has open on the same account. A printer in LAN mode is not on the cloud; use the LAN connection for it. Untested on a real printer so far: testers welcome. Details are in [SECURITY.md](SECURITY.md#anycubic-cloud-opt-in).

### Rinkhals (experimental)

A Kobra 3, Kobra S1 or S1 Max running [Rinkhals](https://github.com/rinkhals-community/Rinkhals), the community firmware, works without Anycubic's LAN mode. Enter the printer's address as usual: when the LAN mode doesn't answer and Rinkhals' Moonraker does (port 7125), Kobra Control connects through it on its own and the Dashboard header says **Rinkhals**. Status (temperatures included), moves, the fan, the light, the camera, the printer's files, uploads, pause, resume and stop, and loading and unloading ACE filament work. Setting the nozzle and bed temperatures and ACE drying are off until they are confirmed on a real printer: they heat it, and the page greys them out and says why. Starting a print still needs LAN mode on the printer (Settings > Network > LAN mode), because Rinkhals hands a print to the printer's own software only then; the page says so. Editing a slot's material and colour and auto-feed aren't available. Untested on a real printer so far.

### Verified on the printer

Run on a real Kobra X through the plugin's service layer, outside OrcaSlicer. The dates come from the [changelog](CHANGELOG.md) and [docs/protocol.md](docs/protocol.md).

| What was checked | Firmware | Date |
|---|---|---|
| Connect, credentials, status, ACE slots, file list, details, upload and delete, light, camera stream | 2.0.2.8 | 2026-11-14 |
| Homing, jogging and heating while idle | 2.0.2.8 | 2026-11-14 |
| A print from a `.3mf` with a slot mapping, finish detection and the job's filament use | 2.0.2.8 | 2026-11-14 |
| How the printer answers the network search (SSDP) | 2.0.2.8 | 2026-11-15 |
| Listing the time-lapse videos | 2.0.2.8 | 2026-11-16 |
| Deleting a time-lapse video | 2.0.2.8 | 2026-11-16 |

Not tried on the printer yet: pause, resume, stop, filament feed and retract, drying, slot edit, skip objects, speed mode, Spoolman booking, flow calibration and time-lapse at print start, the Printer panel and Print Assist, and the G-code checks. Nothing has been tested inside OrcaSlicer itself (Device tab, Print dialog, permission dialogs).

Kobra Control is an independent project. It is not made or supported by Anycubic.

## 🧰 Features

<table>
  <tr>
    <td width="50%" valign="top">
      <img alt="The Settings page with the connection answering and the certificate ready" src="assets/orca-cloud/kobracontrol-feature-01-lan-en.png" width="100%">
      <p><b>Send prints over your local network</b><br>Print and Send work from OrcaSlicer's own dialogs. The tab finds the printer by itself and the client certificate is built in.</p>
    </td>
    <td width="50%" valign="top">
      <img alt="The Dashboard in its default layout: the print, the filament slots, controls, temperatures, the printer panel and the camera picture" src="assets/orca-cloud/kobracontrol-feature-02-status-en.png" width="100%">
      <p><b>Keep an eye on your print</b><br>Progress, layer, time left and the clock time the print should finish, next to temperatures, fan, speed, light and the camera.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img alt="Four ACE slots with material, colour, weight left and drying at 50 °C" src="assets/orca-cloud/kobracontrol-feature-03-ace-en.png" width="100%">
      <p><b>Manage the filament in each slot</b><br>Every print head and ACE slot shows its colour and material, with feed, retract, auto-feed, drying and the Spoolman spool linked to it.</p>
    </td>
    <td width="50%" valign="top">
      <img alt="The printer's file list and the selected file's details: size, time, layers and filament" src="assets/orca-cloud/kobracontrol-feature-04-files-en.png" width="100%">
      <p><b>Choose files before you print</b><br>Browse the printer's files and see time, layers, filament and which ACE slot prints each colour before you press <b>Start printing</b>.</p>
    </td>
  </tr>
</table>

| Feature | What you get |
|---|---|
| Print and Send | Slice and press **Print**: Kobra Control's print setup window opens (each filament's slot, same material only, with its Spoolman spool, and the print options), then OrcaSlicer's own small upload dialog. **Upload and Print** starts the print at once with that choice and tracks filament use for eligible Spoolman bookings; **Cancel** sends nothing; **Export G-code** is never touched. While the printer is printing, the window offers **Upload only**: the file is stored on the printer and you start it from **Files** later. Kobra Control sets this up by itself: it points your Kobra printer preset at its upload bridge and adds **Kobra print setup** to the process preset (save both). Before sending, it reads the sliced G-code and warns when the settings block or a PNG preview picture is missing. For a Kobra X, the window times each filament change from the `;;;` lines of Anycubic's change G-code and shows the print time with those changes in place of OrcaSlicer's fixed time per change, and the filament weight with the purge OrcaSlicer does not count. **Purge by filament** lists metres and grams per colour. The adjusted total includes cost when prices are known. For a complete set of measured changes on a Kobra X, you can choose **Include this purge in Spoolman for this print only** when Kobra Control tracks usage. This starts off for every print. A custom profile without change commands can show an estimate from the flush volume matrix. That estimate leaves time and Spoolman unchanged. |
| Sync to project | **Sync to project** on the Filament card (or **Plugins > Run**) sets the project's filaments from every loaded ACE and spool holder slot, in print order, with the preset each slot card shows. Empty slots are skipped and no project filament is ever deleted. On OrcaSlicer 2.5 the colours and the number of filaments are set by hand (the message says when); an OrcaSlicer with plugin tools sets them too. |
| Mixed filaments (FullSpectrum) | A mixed ("virtual") filament has no slot: it prints through its physical components. Kobra Control reads which physical filaments the slice used, and their grams (purge included), by filament number, and never gives a mixed filament a slot or a weight. **Sync to project** leaves mixed slots as they are and asks for more filament slots when more are loaded than the project has physical ones. Without Kobra's print setup window, a print is refused when it picks a slot for some physical filaments but not for one the slice used. |
| Printer agent (optional) | With OrcaSlicer's **Use printer agents instead of print hosts** on, the agent id is `kobracontrol`. After OrcaSlicer's Print dialog, Kobra Control's own print setup window opens, so there are two dialogs: OrcaSlicer has no hook to replace its own. The window starts from OrcaSlicer's choice and shows each filament's slot (same material only, with its Spoolman spool) and the print options, then sends exactly that. Send uses OrcaSlicer's dialog only. Before sending, it reads the sliced G-code and warns when the settings block or a PNG preview picture is missing. |
| Device tab | Status, temperatures, pause, resume, stop, light, fan, speed and the camera in OrcaSlicer's own Device tab. ACE slots show there as filament slots, with sync and slot mapping in the print dialog. |
| Device tab without printer agents | With printer agents off, OrcaSlicer's Device tab opens the upload bridge, which answers with the whole Kobra Control page. Sync to project, OrcaSlicer's permission dialogs and the bridge's own settings stay in the Kobra Control tab and say so. |
| Dashboard | The print with its progress and actions, the filament slots, one Controls module (temperatures, fan, speed mode, light), the camera (top right by default), moves and homing and a Printer panel. A control that is off says why in its tooltip. Alerts take one line each (**Details** shows the rest) and close with one click; a closed alert comes back only for a new or different problem. |
| Your dashboard | **Edit layout** on the Dashboard: drag widgets to move them, drag their edges or corners to resize them, remove them, add them from the list (also a Temperatures readout, an Activity log of what you asked the printer and what came back, and a Files shortcut), and set the ones that have settings (camera shape, log lines, which readings show). Keep several named layouts and switch between them. Layouts are saved in Kobra Control's settings. |
| Stock | Spooler's spool stock in its own tab: choose a slot on the left, then **Link** on a spool's row. Group the stock by material, manufacturer or location. |
| Filament presets | Each slot card shows the OrcaSlicer preset the slot reports to OrcaSlicer's Device tab, by its plain name (a warning icon when another may fit better). **Change** picks another and remembers it for that spool, tag or filament (`matches.json`, shared with Spooler and U1 Control). |
| Printer panel | Firmware, MAC address, print counters, **Rename** and the **Print Assist** switches. |
| Skip objects | **Skip objects…** on the print while it runs: a top-down picture of the plate with every object outlined and numbered. Click an object (or Tab to it and press Space) to mark it red, click again to unmark it; objects already skipped are grey. **Skip selected** asks first, naming the objects. The outlines come from G-code sent from OrcaSlicer in this session with **Exclude objects** on (Process > Others); for any other file the objects are listed by name. LAN only: over Anycubic Cloud or through Rinkhals the section says why it is not offered. |
| Files | A file browser: search, sort by any column, select one or several files and **Delete** them in one go (the checkboxes, Shift and Ctrl/Cmd, or the keyboard). The active file stays protected while printing or paused, even in a batch. A matching name stays protected if the printer omits the storage location. Cloud printer and USB deletes require an idle printer. The Kobra X has no folders and no way to move a file, so there is no folder tree and no **Move to**. Select one file for its picture, details and print options. Under each file's details, choose which slot prints each of its filaments, as in the print setup window (same material family only; another kind, such as PLA in a PLA Silk slot, is named before you print). Each filament starts on the slot the printer would use anyway, so leaving it untouched prints as before. Over Anycubic Cloud the slots are offered for each tool the loaded slots print, since the cloud gives no file details; through Rinkhals the printer picks the slots itself, because its print start takes only the file. The print panel also warns when the file was sliced for another printer. Start printing waits for the checks and the confirmation repeats any warning, including a failed check. If the file or slots change, review the details again. Rinkhals starts by filename only, so print options and time-lapses are unavailable. |
| Time-lapses | The printer's time-lapse videos, as a second list in the Files tab (**Print files** | **Time-lapses** over the table), with print, date, length and size, and **Delete** for one or several. The printer offers no way to download a video over the local network yet. |
| Spoolman | Link a Spoolman spool to a slot: pick its colour, then the spool when several share it (fullest first). With usage reporting on, Kobra Control books completed prints it tracked through **Upload and Print** or the printer agent when it has filament weights and linked spools. When Spooler handles usage on the same server, Kobra Control leaves the booking to Spooler. Starting a stored file from **Files** creates no Kobra Control booking. Experimental: with a tag field set, an RFID tag in Anycubic's format links the spool that carries its SKU. |
| Works with Spooler | [Spooler](https://github.com/bloodf/spooler) turns your Spoolman filaments into OrcaSlicer filament profiles. With it installed, the Stock tab shows Spooler's stock. Kobra Control also works alongside [Print Calculator](https://github.com/bloodf/orca_print_calculator). |
| Several printers | **Settings > Printers**: save each Kobra you use (name and address, or an Anycubic Cloud printer), rename or remove them, or add one that **Find printers** found on your network or in your cloud account. Pick the printer in use from the select in the top bar or next to **Start print** in the print setup; the Dashboard, camera, slots, controls, Files, Print and Send all follow it, and the pick is remembered. Each saved printer also has its own key under **Settings > Upload bridge**: paste it into that printer's OrcaSlicer preset, and the preset always goes to that printer ([how](docs/setup.md#a-key-for-each-printer)). With no printers saved, Kobra Control works with one printer as before. |
| Web access (opt-in) | The same page in a browser on this computer, your network or a VPN such as Tailscale, while OrcaSlicer runs. Off by default; see [Web access](#web-access-opt-in). |
| Moving installs | A new install takes the printers and settings of the newest earlier Kobra Control install on this computer, once, before it writes anything, and never replaces a file it already has. Going from the Orca Cloud copy back to a wheel installed from a file keeps your printers too, but not your Anycubic Cloud sign-in (sign in again) and only when one Orca account has Kobra Control here, since OrcaSlicer doesn't tell a plugin who is signed in. |
| Settings | Seven pages: Connection (name, address, certificate, Anycubic Cloud), Printers (the saved printers), Printing (print defaults, camera and `ffmpeg` path), Spoolman, Upload bridge, Web access and General. A switch saves at once; what you type waits for **Save settings**. General has **Save diagnostics** (a text report for a bug report, with secrets and addresses hidden), Requirements, one list (the printer on the network, its login, the certificate, OrcaSlicer's printer agents, Spoolman, Anycubic Cloud, ffmpeg, Anycubic Slicer Next, Spooler) that says OK, Needs attention or Optional for each, with what to do and **Allow** for a missing OrcaSlicer permission; **Check again** runs one read-only pass over all of it. Language is there too. If the printer presents a different TLS certificate than last time, every tab shows a warning. |
| Plugins > Run | **Check printer connection** reports the certificate, credentials, MQTT and firmware version. **Sync Kobra slots to project filaments** does what Sync to project does. **Find Anycubic certificate** looks for the client certificate and reports the result. |

Not supported: a standalone mode without OrcaSlicer (web access and Anycubic Cloud need OrcaSlicer running), a G-code console over Anycubic's LAN protocol (it has none; the console works for printers reached through Rinkhals), and Kobra models with no network at all (the original Kobra, Kobra Go and Neo).

<a id="-how-to-use"></a>
## 🛠️ How to use

1. Turn on LAN mode on the printer and put the printer and the computer on the same network.
2. Open the **Kobra Control** tab. It looks for the printer by itself. The first time, OrcaSlicer asks once whether kobracontrol may connect to that address. Allow it.
3. Use the **Dashboard** to follow the print, set temperatures, turn the camera on with **Turn on**, and feed, retract or dry filament.
4. To print a file stored on the printer, open **Files**, press **Print** on the file, check the panel and press **Start printing**.
5. To print from OrcaSlicer itself, select your Kobra printer preset. Kobra Control points it at its upload bridge and adds **Kobra print setup** to the process preset; save both presets when OrcaSlicer marks them as changed. Press **Sync to project** on the Filament card to load the printer's filaments into the project.
6. Slice and press **Print**. Check each filament's slot in Kobra Control's print setup window, then choose **Upload and Print** in OrcaSlicer's upload dialog: the print starts.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/kobracontrol-files-dark-en.png">
    <img alt="The Files tab: three files on the printer and the print panel for desk_organiser_plate_1.gcode with a warning that slot 2 holds ABS instead of PETG" src="assets/readme/kobracontrol-files-light-en.png" width="100%">
  </picture>
</p>

OrcaSlicer's **Use printer agents instead of print hosts** mode is not needed, and we recommend leaving it off. With it off, Kobra Control sets up the printer preset by itself (step 5), and OrcaSlicer's **Device** tab shows the whole Kobra Control page. Turn it on only if you want OrcaSlicer's own Print dialog and Device tab instead (see [docs/setup.md](docs/setup.md), section 9). A printer preset that already sends somewhere else, Kobralink or another Moonraker bridge for example, is left alone: the tab works on its own and OrcaSlicer keeps using that preset's host.

The tab looks for the printer in this order: the address in **Settings** if you set one, the address it found before for the selected printer preset, the preset's own address if an Anycubic printer in LAN mode answers there, then a search of the local network (SSDP, the way Anycubic Slicer Next finds printers). A printer the search finds is used only after you choose it.

After a print starts, the printer can spend many minutes in preparation (heating, levelling, and cycling through the ACE slots) before the first layer. In one test that took about 11 minutes for a 5 minute print. The printer is not hung; the job is reported as printing meanwhile.

Full steps and a troubleshooting table are in [docs/setup.md](docs/setup.md).

### Web access (opt-in)

Open the Kobra Control page from a phone, a tablet or another computer while OrcaSlicer runs on this one.

1. In **Settings > Web access**, turn on **Serve the page to browsers**. It listens on `127.0.0.1` (this computer only) until you choose otherwise.
2. Press **Create access token** and copy the token. It is shown only once; **New token** replaces it and signs every browser out.
3. To reach it from another device, set **Listen on** to **All networks**, or to **One address of this computer** with your Tailscale address (`100.x.y.z`), then **Save settings**. OrcaSlicer may ask to allow the address.
4. Open `http://<this computer's address>:8780` in the browser and sign in with the token. If you use a name instead of an address (a Tailscale MagicDNS name), add it under **Host names**.

A signed-in browser sees the printer, the camera, the slots, the files and the stock, and uses the same printer controls as the tab, with the same confirmations. Settings, the printer choice, the certificate, Anycubic Cloud's sign-in and its camera, Save diagnostics, the G-code console, renaming the printer, its Print Assist switches, a slot's preset Change and the Dashboard layout stay in OrcaSlicer; the browser page leaves those controls out or shows them off with "Open Kobra Control in OrcaSlicer for this". The page is plain HTTP: on your own network anyone who can read the traffic can read the token and the session, so **use Tailscale or another VPN** to reach it from outside and **never forward the port** on your router. Behind an HTTPS proxy such as `tailscale serve`, add the name the browser opens under Host names. OrcaSlicer has to be running; a standalone mode without OrcaSlicer is not available yet. Details are in [SECURITY.md](SECURITY.md#web-access-opt-in).

## 🔒 Privacy and safety

### What the plugin can access

| OrcaSlicer permission | What it is used for |
|---|---|
| Network: the printer's address and the multicast group 239.255.255.250 | HTTP on port 18910 (credentials, G-code upload), MQTT over TLS on port 9883 (status and commands) and the network search. OrcaSlicer asks once for a printer found later. |
| Network: your Spoolman address, only if you set one | Spool links and filament use. |
| Network: listening on `127.0.0.1` (port 8765 by default), for the upload bridge | Print and Send: OrcaSlicer hands the sliced file to it as to an OctoPrint host, with its key. Only this computer can reach it. |
| Network: the host of a camera stream URL you set (Settings > Camera) | The camera picture from that program (Rinkhals `mjpg-streamer`, go2rtc, a proxy). OrcaSlicer asks when you save it. |
| Network: the printer's address on ports 7125 and 80, for a printer running Rinkhals | Moonraker (status, files, uploads, commands) and the camera stream its web server hands out. |
| Read: OrcaSlicer's temporary folder | The sliced file that Print and Send hand over. It is read, checked and uploaded as it is, never changed. |
| Read: Anycubic Slicer Next's files, only when you press **Find certificate** | Its client certificate. OrcaSlicer asks first. |
| Run: `ffmpeg`, only for the camera in the tab | Turning the printer's stream into pictures. OrcaSlicer shows the command and asks. |
| Network: `cloud-universe.anycubic.com`, `mqtt-universe.anycubic.com` and Anycubic's S3 upload hosts, only when Anycubic Cloud is on | Sign-in, printer list, status, uploads and print orders over the cloud (opt-in). |
| Network: Anycubic's picture host (`cloud-slice-prod.s3.us-east-2.amazonaws.com`), only when Anycubic Cloud is on | The pictures of your cloud print jobs. |
| Network, from the page: Agora's servers (`*.agora.io`, `*.sd-rtn.com`, `*.rtesvc.com`, `*.rtnsvc.com`, `*.realtimemesh.com`, `*.sdrtnsvc.com`), only while a cloud camera is on | The cloud camera's picture, with the channel and token Anycubic Cloud hands out. |
| Your browser: Anycubic's sign-in page (`uc.makeronline.com`), only when you press **Sign in at Anycubic** | You sign in there; Kobra Control gets only the address the browser ends on, and trades its one-time code with Anycubic Cloud for the sign-in. |
| Read: Anycubic Slicer Next's folders, only when you press **Use my Anycubic Slicer Next sign-in** | The newest sign-in token it left there (a bounded search). OrcaSlicer asks first. |
| Network: listening on `127.0.0.1` (or the address you choose), only when Web access is on | The page for browsers that sign in with the access token. |
| Threads | Network work off OrcaSlicer's main thread. |

Print files and commands go to the printer, spool links and filament use go to Spoolman, and nothing goes anywhere else, unless you turn on Anycubic Cloud: then they go to Anycubic for your cloud printers. There is no telemetry and no analytics. The plugin writes files in its own storage folder (settings, the print ledger, the printers it found) and, in OrcaSlicer's shared plugin data folder, only `<data>/kobracontrol/presence.json` (so Spooler finds it), `<data>/kobracontrol/prints.json` (finished prints for Spooler's print history) and, when Spooler is installed, the preset picked for a slot in Spooler's `matches.json`. It reads Spooler's stock list when Spooler is installed.

### Network and certificate

Kobra Control connects only to the printer and to your Spoolman server, if you set one. The printer is reached over HTTP on port 18910 and MQTT over mutual TLS on port 9883, at the address you set or one the plugin found on your local network and confirmed as an Anycubic printer in LAN mode. The network search sends SSDP queries to the local multicast group 239.255.255.250 only. Kobra Control talks to Anycubic's cloud only when you turn on Anycubic Cloud.

Use it on a network you trust. The printer hands out its MQTT credentials to anyone on the network, and its TLS certificate is self-signed and not verified, so the connection is protected against passive reading only.

The printer accepts only the TLS client certificate that Anycubic Slicer Next carries. That certificate is a shared client identity, the same in every copy of Anycubic Slicer Next, not a per-user secret, and the plugin bundles it. Neither that certificate's key nor the MQTT credentials are ever sent to the page or written to logs.

In the tab, stopping a print, heating, homing, turning the motors off, skipping objects, feeding or retracting filament, starting a drying cycle, printing a stored file and deleting files all ask first. Details are in [SECURITY.md](SECURITY.md).

## ❓ FAQ

<details>
<summary>Do I need Anycubic Slicer Next installed?</summary>

No. The client certificate is bundled, so there is no certificate step. If a future firmware stops accepting the bundled copy, **Find certificate** (in **Settings**, under the certificate's advanced option) replaces it with the one from your own Anycubic Slicer Next install.
</details>

<details>
<summary>The print started but nothing moves for minutes. Is it stuck?</summary>

No. The printer heats, levels and cycles through the ACE slots before the first layer. In one test that took about 11 minutes for a 5 minute print.
</details>

<details>
<summary>Can I keep using Kobralink or another Moonraker bridge?</summary>

Yes. Leave your printer preset as it is. The Kobra Control tab finds the printer and works on its own, and OrcaSlicer's Print, Send and Device tab keep going through the bridge. When the preset's address is a bridge and not the printer, the tab says so in one line.
</details>

<details>
<summary>Why does OrcaSlicer ask for permission to run ffmpeg?</summary>

Only when the built-in player can't play the camera does the Kobra Control tab use `ffmpeg` to turn the printer's stream into pictures. When it starts, OrcaSlicer shows the full command with the printer's stream address and asks. It asks again when that address changes, which happens when the printer restarts. The Device tab camera does not need `ffmpeg`.

**FFmpeg found but no picture.** Requirements locates the executable. The camera checks format support when you start playback. For HTTP-FLV, use the built-in player on systems with H.264 playback, or choose an FFmpeg build that includes the FLV demuxer under **Settings > Camera**. With Flatpak the executable must be available inside the sandbox. After changing the build, turn the camera off and back on. A bad stream can also produce an input error, so check its address before changing FFmpeg.

If another program holds the camera and the printer's own stream has no picture (Rinkhals `mjpg-streamer`, go2rtc, an HTTPS proxy), set that program's address in **Settings > Camera > Camera stream URL**, for each printer that needs it. Leave it blank to play the printer's own stream. The stream address can appear in the permission prompt. Keep credentials private. See [Camera stream](docs/setup.md#camera-stream).
</details>

<details>
<summary>Nothing connects, or "No Anycubic printer answered the network search".</summary>

Check that LAN mode is on at the printer and that the printer and the computer are on the same network. If your network blocks multicast, type the printer's IP under **Settings > Printer address**.
</details>

<details>
<summary>"Something answers at … but it is not an Anycubic printer in LAN mode".</summary>

The address belongs to another device, often a bridge such as Kobralink, or LAN mode is off. Leave **Settings > Printer address** blank so the tab searches, or type the printer's own IP there.
</details>

<details>
<summary>Do I need OrcaSlicer's "Use printer agents instead of print hosts"?</summary>

No, and we recommend leaving it off. Print and Send go through Kobra print setup and the upload bridge, and OrcaSlicer's Device tab shows the Kobra Control page. Turn it on only if you want OrcaSlicer's own Print dialog and Device tab for the printer: tick it under **Preferences > Developer > Experimental Features**, restart OrcaSlicer and set **Printer Agent** to `kobracontrol` in a copy of your Anycubic printer preset.
</details>

<details>
<summary>OrcaSlicer's Print lists no printer, or two Anycubic presets reach the same printer.</summary>

Give each Anycubic printer preset that uses the `kobracontrol` Printer Agent its own printer's address. With **Use printer agents instead of print hosts** on, OrcaSlicer hides the button that sets it, so add it to the preset file: close OrcaSlicer, open the preset's `.json` in OrcaSlicer's data folder (`user/<your id>/machine/`), add `"print_host": "192.168.1.50"` with your printer's IP, save, and start OrcaSlicer again. Without it, Print finds the printer only after the Kobra Control tab has connected. Since 0.12.3, switching presets reconnects the Device tab and Print to that preset's printer without a restart.

Leave **Settings > Printer address** blank when you have more than one Anycubic printer: an address typed there is used for every preset.
</details>

<details>
<summary>"Could not connect to OctoPrint" when I print to the printer.</summary>

The printer has no OctoPrint server, so a physical printer of the type OctoPrint pointed at the printer's own address can't reach it. Two ways out:

- **Let Kobra Control set it up** (recommended). Clear **Hostname, IP or URL** in that physical printer. Kobra Control then points the preset at its upload bridge and adds Kobra print setup to the process preset; save both presets.
- **Point it at Kobra Control by hand.** In the Kobra Control tab open **Settings > Upload bridge** and copy the two values it shows (each has a **Copy** button) into the physical printer: **Hostname, IP or URL** `127.0.0.1:8765` (not the printer's IP) and **API Key / Password** the bridge's key, or with several printers saved the key of the one this preset is for. Press **Test**. Add **Kobra print setup** under Process > Others > **Slicing Pipeline Plugin** so Upload and Print starts with your slots; without it Upload and Print waits in the Kobra Control tab for you to press **Start print**.

The Dashboard says so, with a button to the upload bridge, when the selected Anycubic printer preset sends to OctoPrint.
</details>

<details>
<summary>The Stock tab: does it need Spooler?</summary>

No. With Spooler running and sharing its stock list, the tab shows Spooler's list. Without it, or with a Spooler version that shares its list only with U1 Control, the tab lists the spools straight from the Spoolman set in **Settings** (or the one Spooler uses), and says so.
</details>

<details>
<summary>Can a spool use my own tuned filament preset?</summary>

Yes, through OrcaSlicer's sync from AMS. In Spoolman add a Text extra field with the key `orca_filament_preset` to spools or filaments (**Settings > Extra fields**) and type your preset's name in it; the spool's value wins over the filament's. It must be one of your own presets and compatible with the printer. Sync can only load a standalone preset (one that inherits nothing, such as a detached copy); a preset made with **Save as** inherits its parent and sync would load the parent, so the slot keeps the usual preset. A name that isn't found shows a notice once. Details in [docs/setup.md](docs/setup.md#8-use-your-own-filament-preset-for-a-spool-optional).
</details>

<details>
<summary>Kobra Control acts like an older version, or OrcaSlicer's Plugins window lists it more than once.</summary>

More than one copy of Kobra Control is installed, and OrcaSlicer runs only one of them, maybe an old one. This happens after installing from a file and also subscribing on Orca Cloud, or after installing a second download that the browser saved as `kobracontrol_any (1).whl`. **Settings > General > Requirements** in the Kobra Control tab names each other copy, with where it is installed and its version. Keep one: in OrcaSlicer's **Plugins** window remove the others, then restart OrcaSlicer. To update a file install, install the new `kobracontrol_any.whl` under the same file name, so it replaces the old copy.
</details>

<details>
<summary>Where are Kobra Control's logs? What do I send with a bug report?</summary>

Press **Settings > General > Save diagnostics**. It writes a text file into a `diagnostics` folder inside the plugin's own storage folder, shows its full path and has **Open folder**. The file holds the versions, how the printer is reached, the last log lines and more, with passwords, tokens, e-mail addresses, IP and MAC addresses, the host names in links and `host=` values, serial numbers and other long ids hidden (file names and printer names stay; read it before you post it). Attach that file to the issue. There is no separate Kobra Control log file to look for, and no Python is needed.
</details>

<details>
<summary>Can I download the time-lapse videos?</summary>

Not yet. The printer has no known way to hand a video over the local network, so the tab lists and deletes them only.
</details>

## 🌍 Languages

English, Brazilian Portuguese, Spanish, German, Simplified Chinese, Polish and Russian. The tab follows OrcaSlicer's language, and **Settings > Language** changes it.

## 🧩 More plugins by bloodf

| | Plugin | What it does | |
|:-:|---|---|---|
| <img src="https://raw.githubusercontent.com/bloodf/orca_organizer/main/assets/orca-cloud/orca_organizer-tile.png" alt="Organizer icon" width="40"> | 🧩 [Organizer](https://github.com/bloodf/orca_organizer) | Arrange parts by their real outline and fill a plate with more copies. | [Install](https://cloud.orcaslicer.com/p/5bf381fd42d4) |
| <img src="https://raw.githubusercontent.com/bloodf/embedder/main/assets/orca-cloud/embedder-tile.png" alt="Embedder icon" width="40"> | 🧲 [Embedder](https://github.com/bloodf/embedder) | Magnet and NFC pockets, with the pause at the right layer. | [Install](https://cloud.orcaslicer.com/p/58222d4f9e52) |
| <img src="https://raw.githubusercontent.com/bloodf/orca_print_calculator/main/assets/orca-cloud/orca_print_calculator-tile.png" alt="Print Calculator icon" width="40"> | 💰 [Print Calculator](https://github.com/bloodf/orca_print_calculator) | Price every plate: filament, energy, labour, fees and margin. | [Install](https://cloud.orcaslicer.com/p/521c07cf6de2) |
| <img src="https://raw.githubusercontent.com/bloodf/spooler/main/assets/orca-cloud/spooler-tile.png" alt="Spooler icon" width="40"> | 🧵 [Spooler](https://github.com/bloodf/spooler) | Your Spoolman stock inside OrcaSlicer, with what is left on each spool. | [Install](https://cloud.orcaslicer.com/p/50c35dcbd6f3) |
| <img src="assets/orca-cloud/kobracontrol-tile.png" alt="Kobra Control icon" width="40"> | 🟣 **Kobra Control** · you are here | Run the Anycubic Kobra X from OrcaSlicer over your LAN. | |
| <img src="https://raw.githubusercontent.com/bloodf/u1control/main/assets/orca-cloud/u1control-tile.png" alt="U1 Control icon" width="40"> | 🔵 [U1 Control](https://github.com/bloodf/u1control) | Run the Snapmaker U1 from OrcaSlicer: toolheads, camera, files. | [Install](https://cloud.orcaslicer.com/p/55b8c347d443) |
| <img src="https://raw.githubusercontent.com/bloodf/flashforgecontrol/main/assets/orca-cloud/flashforgecontrol-tile.png" alt="Flashforge Control icon" width="40"> | 🟠 [Flashforge Control](https://github.com/bloodf/flashforgecontrol) | Monitor Flashforge prints, temperatures and filament slots over LAN. | [Source](https://github.com/bloodf/flashforgecontrol/tree/main) |
| <img src="https://raw.githubusercontent.com/bloodf/crealitycontrol/main/assets/orca-cloud/crealitycontrol-tile.png" alt="Creality Control icon" width="40"> | 🟢 [Creality Control](https://github.com/bloodf/crealitycontrol) | Follow Creality prints and check CFS slots on supported firmware. | [Source](https://github.com/bloodf/crealitycontrol/tree/main) |

Each plugin works independently. Flashforge Control and Creality Control are available as source code.

## 🤝 Contributing

Bug reports, logs and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md). The developer documentation is in [docs/](docs/): [setup](docs/setup.md), [architecture](docs/architecture.md), [protocol](docs/protocol.md), [releasing](docs/release.md) and the [Orca Cloud description](docs/orca-cloud-description.md). See also the [changelog](CHANGELOG.md), the [security notes](SECURITY.md) and [NOTICE.md](NOTICE.md) for credits to the projects the protocol code is ported from.

## 📄 License

GPL-3.0-only. See [LICENSE](LICENSE).

When distributing code, preserve the required notices. Mark and date changes and provide corresponding source when required. This also applies to AI-assisted adaptations. For independent work inspired by the project, I appreciate the optional credit “Inspired by [Kobra Control](https://github.com/bloodf/kobracontrol) by bloodf”. See [AGENTS.md](AGENTS.md).

Printer photo: Anycubic product image (see [NOTICE.md](NOTICE.md)).

<p align="center"><sub>by bloodf</sub></p>
