# Setup

The Kobra Control tab needs only LAN mode on the printer: the client certificate is built in and the tab
finds the printer on the network. OrcaSlicer's own Print and Send work without any OrcaSlicer setting: Kobra Control
points your Kobra printer preset at its upload bridge and opens its own print setup window (sections 4 and 5).
OrcaSlicer's "Use printer agents instead of print hosts" mode is optional, and we recommend leaving it off: Kobra
Control then sets up the printer preset by itself (section 4) and OrcaSlicer's Device tab shows the whole Kobra Control
page (section 6a). Turn it on only for OrcaSlicer's own Print dialog and Device tab (section 9). A preset that already
sends somewhere else, Kobralink or another Moonraker bridge for example, is left alone and the tab works on its own.

kobracontrol targets stock OrcaSlicer 2.5 or newer. It does not need a patched build such as
[OrcaSlicer-KX](https://gitea.it-drui.de/viewit/OrcaSlicer-KX).

## 1. Install the plugin

Right after a new install a short setup guide opens: it finds the printer, checks the connection and turns on Print
and Send from OrcaSlicer. Open it again from Plugins > Run > Set up Kobra Control or Settings > General > Setup guide.
The steps below are the same, done by hand.

Build the wheel and install it:

```sh
python3 scripts/build.py
```

In OrcaSlicer, use **File > Plugins > Install local plugin**, pick `dist/kobracontrol_any.whl`, then
tick **Activate** and allow what OrcaSlicer asks for. The **Kobra Control** tab appears next to
Prepare, Preview and Device.

## 2. Choose Anycubic Cloud or LAN

### Anycubic Cloud

Leave LAN mode off on a printer registered to your Anycubic account. You only need OrcaSlicer and a browser.
Anycubic Slicer Next can stay uninstalled. Cloud access is optional and off by default.

1. Open **Kobra Control > Settings > Anycubic Cloud** and turn on **Use Anycubic Cloud**.
2. Choose **Sign in at Anycubic**. If OrcaSlicer cannot open the browser, copy the sign-in link shown in the tab.
3. Sign in on Anycubic’s page. The browser may report that the final page cannot open. Copy the complete
   address starting with `https://login/?code=` into Kobra Control and choose **Sign in**. Keep that address private.
4. Choose your printer by name and check its status before sending a file. **Upload and Print** waits for
   confirmation. If the temporary upload expires, send it again. A stored file of the same name stays separate.

After restarting OrcaSlicer, Kobra Control reads its own saved session. A network outage leaves it available to
retry. If the account sign-in expires or a renewed session is refused, sign in again in your browser.
**Sign out** removes the saved session shared by OrcaSlicer windows. Only an explicit import in Settings reads
Anycubic Slicer Next’s sign-in logs. The optional cloud camera uses Agora on supported platforms.
If two cloud files have the same name, Files shows the newest. Give them distinct names before using
OrcaSlicer's native file manager or deleting them. The plugin reads up to 2,000 cloud entries, including
non-printable files. If it cannot read the whole list, refresh it before retrying. For a larger library,
reduce the number of stored entries in your Anycubic account.

See [cloud capabilities and limits](../README.md#anycubic-cloud-opt-in-experimental) before printing.

### LAN

For a local connection, turn on LAN mode on the printer (Kobra X, Kobra 3 or Kobra S1 family, see [models.md](models.md)).
Put the computer and the printer on the same network.

The tab finds the printer by itself, in this order:

1. the address under Settings > Printer address, if you typed one (used as given);
2. the address it found before for the selected printer preset;
3. the printer preset's own address, if an Anycubic printer in LAN mode answers there;
4. a search of the local network (SSDP). A printer it finds is only listed: choose **Use this one** (or
   **Allow and use**) once. The choice is remembered when the preset's Printer Agent is kobracontrol;
   under another agent's preset it is used for that session only.

### Several printers

With more than one Kobra, open **Settings > Printers** and add each one by name and address (or **Find
printers** and **Add** one it found on the network or, signed in, in your Anycubic Cloud account). The first
add keeps the printer you use now, so nothing has to be set again. The printer in use is picked in the
select in the top bar (shown with two or more saved printers) or next to **Start print** in the print
setup. The whole tab, OrcaSlicer's Device tab, Print and Send follow it, and the pick is remembered. While
a saved printer is in use, the name and address under Connection are that printer's. Remove every saved
printer and Kobra Control is back to one printer, found as below.

To have each OrcaSlicer printer preset go to its own printer without picking it first, give each preset that
printer's key: see [A key for each printer](#a-key-for-each-printer).

If you switch printers after OrcaSlicer checks the connection, **Send** and printing without setup
stop before uploading. Check the selected printer and try again. With print setup open, you can
still select the destination explicitly before starting the print.

If a found address stops answering (a new DHCP address, say), it searches again by itself, at most once
a minute. Settings shows the address in use and how it was found, with **Search again**. When the
preset's address is not an Anycubic printer in LAN mode (a Moonraker bridge such as Kobralink at port 7125, say), the tab says
so in one line and lists the printer it found.

When the tab finds a printer OrcaSlicer does not let it reach yet, the printer is listed with **Allow and
use**. Clicking it shows OrcaSlicer's network dialog; allow it and the tab connects. Nothing is asked
or connected without that click.

## 3. Certificate (built in)

The printer accepts only the TLS client certificate that Anycubic Slicer Next carries. kobracontrol
bundles this certificate and reads it from its own package, so there is nothing to do here and
Anycubic Slicer Next is not needed. The plugin never looks into Anycubic Slicer Next on its own.

If a future firmware stops accepting the bundled certificate, you can replace it with the one from
your own Anycubic Slicer Next install: Settings > Anycubic certificate > **Use the certificate from my
own Anycubic Slicer Next install** > **Find certificate**, or Plugins > **Find Anycubic certificate**.
OrcaSlicer asks once whether kobracontrol may read that file (on macOS
`AnycubicSlicerNext.app/Contents/Frameworks/libcloud_mqtt.dylib`); allow it and press Find certificate
again. The plugin saves the copy in its storage folder and uses it instead of the bundled one.

## 4. Print and Send from OrcaSlicer

Nothing to set by hand. When you select a Kobra printer preset that has no printer address (the stock Anycubic
presets have none), Kobra Control:

- turns on its upload bridge (Settings > Upload bridge) and points the printer preset at it: host type OctoPrint,
  address `127.0.0.1:8765`, and the bridge's API key;
- adds **Kobra print setup** to the process preset's **Slicing Pipeline Plugin** setting (Process > Others).

OrcaSlicer shows both presets as changed and a notification says so: save them to keep it. System presets are never
saved over: OrcaSlicer saves the change as your own preset. A preset that sends to another address or uses a printer
agent is not changed. OrcaSlicer may ask once to let Kobra Control use the network address 127.0.0.1: answer Yes.

Then slice and press **Print** (or **Send**):

1. Kobra Control's print setup window opens: each filament's slot (same material only, with its Spoolman spool), the
   print options and, with several printers saved, the printer. **Cancel** stops the print: nothing is uploaded.
2. OrcaSlicer's own small upload dialog follows (it can't be skipped). **Upload and Print** prints at once with the
   slots and options you chose: the printer is checked again (idle, the same materials) right before the start, and
   the filament used is booked in Spoolman. **Upload** only stores the file on the printer.
3. Expect a long preparation phase after the print starts: the printer heats, levels and cycles through the ACE slots
   before the first layer (about 11 minutes in one test, for a 5 minute print). It is not hung.

**Export G-code** is never touched. Settings > Print defaults > **Show print setup before sending** turns the window
off: the loaded slots are then used in order (filament 1 = the first loaded slot), which is what Sync to project sets
up. Run Plugins > **Check printer connection** to check the connection, the certificate and the firmware.

If Spoolman did not confirm a filament update, open **Review**. The panel shows up to 20 entries at once.
Check the spool in Spoolman before choosing **I checked it in Spoolman**. That action records your check
locally and makes room for an older entry. Kobra Control keeps unresolved entries across restarts.
It never automatically resends a usage request that may have arrived.

## 5. Sync the printer's filaments to the project

**Sync to project** on the Filament card of the tab (or Plugins > **Sync Kobra slots to project filaments**) sets
the project's filament list from the printer: every loaded slot of every ACE and the spool holder, in print order
(empty slots are skipped, so filament 1 is the first loaded slot). Each slot gets the preset its slot card shows.
Project filaments past the loaded ones are left as they are; none is ever deleted.

On OrcaSlicer 2.5 a plugin can set each project filament's preset only. When the colours differ, or the project has
fewer filaments than the printer has loaded, the message says so: set the colours, or add filaments with **+** above
the filament list, by hand and sync again. An OrcaSlicer with plugin tools sets the colours and adds the filaments
too.

## 6. Several printers and agent-free notes

The print setup window's printer select sends to the printer you pick there; OrcaSlicer's own upload goes to Kobra
Control, which sends it on, so there is no "sent elsewhere" error. Sync to project and the Device tab follow the printer
in use (Settings > Printers).

## 6a. The Device tab shows Kobra Control

With printer agents off, OrcaSlicer's **Device** tab shows the web page at the printer preset's address, which is
Kobra Control's upload bridge (section 4). The bridge answers it with the full Kobra Control page: the Dashboard, the
camera, Stock, Files and Settings, as in the Kobra Control tab, driving the same printer.

A few things only OrcaSlicer itself can do, and in the Device tab they are switched off and say "Works only in the
Kobra Control tab":

- **Sync to project**;
- the **Allow** buttons of Check everything (OrcaSlicer's network permission dialogs);
- the upload bridge's on/off switch, its port and **New key**, the ffmpeg path and the camera stream URL.

If the Device tab says "This page only works in OrcaSlicer", OrcaSlicer opened it without the bridge's API key: select
the printer preset again (or restart OrcaSlicer) so it loads the page with the key. The same page opened in a normal
browser shows that message too, by design.

## Camera stream

The tab plays the stream the printer announces. Leave **Settings > Camera > Camera stream URL** blank for that.
Set it when another program holds the camera, so the printer's own stream has no pictures: Rinkhals with
`mjpg-streamer` (Mainsail, Fluidd, OctoApp, print-watch), or go2rtc or nginx in front of it. The URL is
`http://<printer>:8080/?action=stream`, an `https://` proxy, or `rtsp://`. Each saved printer has its own.
A printer you reach by name still accepts the stream it announces on its IP. The field is edited in the Kobra Control tab
(the Device tab's page cannot ask OrcaSlicer about the stream's host). When you save a new stream on another host,
OrcaSlicer asks whether Kobra Control may reach that host; the next start asks again with the other addresses.
The permission prompt can include the full stream address. Kobra Control hides credentials in displayed errors
and diagnostics. A stream set here also works for a printer reached through Anycubic Cloud and while the
printer is off or out of reach.

Kobra Control shows up to 30 frames a second on every one of these paths:

| Stream | How it plays | ffmpeg |
|---|---|---|
| HTTP-FLV: the printer's own (`:18088/flv`, `/live/...`) | the page's built-in player, at the stream's own rate | not needed |
| MJPEG over plain HTTP: Rinkhals `mjpg-streamer` (`http://<printer>:8080/?action=stream`), go2rtc `.mjpeg`, `.mjpg` | pictures read by the plugin, up to 30 a second | not needed |
| H.264 over RTSP, HTTPS, or with a user name and password | ffmpeg copies the video into the built-in player without decoding it: the stream's own rate, next to no CPU | needed |
| Anything else: MJPEG over HTTPS or with a login, H.265, a system without H.264 playback | ffmpeg turns it into pictures, up to 30 a second and 1280 pixels wide. This one uses the CPU | needed |

When one way can't play the stream, Kobra Control goes on to the next by itself. That includes a built-in player that
gets the stream but shows no moving picture for 10 seconds, or only a frame or two each time it catches up, as a Linux
web view can. OrcaSlicer may then ask about ffmpeg twice, because the two ffmpeg commands differ. After such a still
picture, once ffmpeg shows the stream, the camera stays with ffmpeg until the last page showing it stops showing the
video (turned off, hidden or away from the Dashboard; choosing another printer does this when only one page shows the
camera) or the stream address changes, as when the printer restarts; a reconnection can bring a new address too. When
another page shows the camera too, a printer switch may not end it, and going back to the first printer then keeps
ffmpeg. The next start tries the built-in player again. Other built-in player errors, and a still picture ffmpeg can't
show either, are tried again after 1, 5 and 25 minutes, then every hour.

**30 is the most Kobra Control shows, not what every camera sends.** On stock firmware in LAN mode the printer encodes
its `:18088` stream itself and decides its frame rate, often about 10 to 15 frames a second on a Kobra X. Kobra Control
shows every frame that arrives and can't add any. For more, use a source that sends more, such as Rinkhals with
`mjpg-streamer` set to 30.

**If playback fails in Flatpak**, check which FFmpeg build is available inside the sandbox. Requirements
only checks whether the executable exists. On supported systems the built-in player can show HTTP-FLV with
H.264 without FFmpeg. For the fallback, choose an executable that supports FLV input in **Settings > Camera**.
Turn the camera off and on again after changing the build. A damaged or inaccessible stream can also fail
to open. Check its address if the camera reports a read error without identifying a missing demuxer.

## 7. G-code checks before sending

When OrcaSlicer's Print or Send goes through kobracontrol, the plugin reads the plate's G-code before the
upload: the first 1 MB and the last 256 kB. It never changes the file, and a warning never stops the print.
Each warning shows as an OrcaSlicer notification and in the log; the Print dialog's last line ("Print
started" or "File uploaded") says to look at the notification. Plugins > **Check printer connection** names the same settings when the
selected Anycubic printer preset has them.

| Check | Warning when | What to change in the printer preset |
|---|---|---|
| Settings block | No `; CONFIG_BLOCK_END` in the file. | Turn off **Printer settings > Basic information > Advanced > Skip G-code config block** and slice again. |
| Preview picture | No `; thumbnail ... begin` block. | Set **Printer settings > Basic information > Advanced > G-code thumbnails**, for example to `300x300/PNG`, and slice again. |
| PNG preview | Thumbnails only in JPG, QOI or another format. | Use `/PNG` sizes in **G-code thumbnails**. |

Why these two blocks: on firmware 2.0.2.8 the printer's file details (`file/fileDetails`, see
[protocol.md](protocol.md)) carry the picture as a PNG and the printer model, each filament's type,
colour and weight, the layer height, temperatures and speeds, which OrcaSlicer writes in the preview
block and in the settings block. That the screen needs them is inferred from that answer: a file without
them has not been tried on a Kobra X, so the warnings say "probably" and "likely cause". The settings
block finding was first reported for the Kobra 3 V2. Both settings are in OrcaSlicer's Advanced mode.

## 8. Use your own filament preset for a spool (optional)

OrcaSlicer's sync from AMS in the Print dialog picks a filament preset for each ACE slot from the id the
Device tab reports for it. A slot linked to a Spoolman spool gets that spool's Spooler preset, else the
Generic preset of its material. To have it pick a preset you tuned yourself:

1. In Spoolman, open **Settings > Extra fields** and add a field under **Spool**, **Filament** or both:
   key `orca_filament_preset`, type **Text**. Kobra Control only reads the field; [Spooler](https://github.com/bloodf/spooler)
   can create it and fill it from its spool editor.
2. Type the name of your OrcaSlicer filament preset in that field, as OrcaSlicer shows it, for example
   `My PLA @Anycubic Kobra X`. The spool's value wins; an empty spool field falls back to the filament's.
3. The preset must be one of your own (a user preset, not a system or Spooler one) and compatible with the
   selected printer. The exact name is used first, then a name that differs only in upper and lower case.

What sync from AMS can do with it (OrcaSlicer loads the first compatible preset that is its own base and carries
the reported `filament_id`):

- **A standalone preset** (one that inherits nothing, such as a copy made with **Detach from system preset**):
  the Device tab reports the `filament_id` from the preset's own file, so sync loads it. If another compatible
  standalone or system preset has the same id (a detached copy keeps its parent's id), OrcaSlicer takes whichever
  comes first in its list, which may not be yours.
- **A preset that inherits from another** (what **Save as** makes by default): it carries its parent's id, so
  OrcaSlicer's sync can never pick it and would load the parent. The slot keeps the usual id; pick the preset by
  hand after syncing, or detach it.
- A preset whose file has no `filament_id` also keeps the usual id.

If the name isn't one of your own presets compatible with the printer, or matches several of them when upper and
lower case are ignored, the slot keeps the usual preset and the
Kobra Control tab shows a notice once per name in each OrcaSlicer session. The colour, the spool link and the
Spoolman usage booking are not affected.

## 9. Optional, not recommended: OrcaSlicer's printer agents

Leave this off unless you want OrcaSlicer's own Print dialog and Device tab instead of Kobra Control's. Print, Send,
Sync to project and the Device tab page (section 6a) work without it. Open
**Preferences > Developer > Experimental Features**, tick **Use printer agents instead of print hosts** and restart
OrcaSlicer. Then, in a copy of your Anycubic printer preset, set the printer's address to the printer's IP and
**Printer Agent** to `kobracontrol`. Kobra Control's print setup window then opens after OrcaSlicer's Print dialog, and
OrcaSlicer's sync from AMS uses the presets the slot cards show (section 8). Settings > Requirements shows the agents
as "Optional" until OrcaSlicer runs the kobracontrol agent, then "OK".

## Upload bridge (OrcaSlicer's OctoPrint host)

Kobra Control turns it on and fills in the printer preset by itself (section 4). It lets OrcaSlicer's own **Print**,
**Upload** and **Upload and Print** (the OctoPrint host type) reach the printer through Kobra Control. To set it up by
hand instead, for a preset that already has another address:

1. In the Kobra Control tab, open **Settings > Upload bridge**, turn on **Accept uploads from OrcaSlicer**,
   keep or change the port (8765 by default) and press **Save settings**. OrcaSlicer may ask once to let
   Kobra Control use the network address 127.0.0.1: answer Yes. The status then reads
   "Listening on 127.0.0.1:8765".
2. Press **Copy** next to the API key.
3. In OrcaSlicer, edit the Anycubic printer preset and open its connection settings (the icon next to the printer):
   - **Host type**: OctoPrint
   - **Hostname, IP or URL**: `127.0.0.1:8765` (the port from step 1)
   - **API Key / Password**: paste the key
   - **Device UI**: leave it empty. With an address there, OrcaSlicer's Device tab opens that address instead of
     Kobra Control.
4. Press **Test**. OrcaSlicer should report a successful connection.

**Upload** stores the plate's G-code on the printer. **Upload and Print** after Kobra print setup prints at once with
the slots chosen there. An Upload and Print that did not go through Kobra print setup (the step is not in the process
preset, or another program sent it) stores the file, then waits: the Kobra Control tab shows "A print from OrcaSlicer
is waiting" with **Start print** and **Don't print**. Start is refused unless the printer is idle; such an Upload and
Print sent while the printer is busy is refused before anything is uploaded. A waiting print is forgotten after 10
minutes (the file stays on the printer). Start uses the print options from **Settings > Print defaults** and the
loaded ACE slots in order, as a print from the Files tab does.

### A key for each printer

With printers saved in **Settings > Printers**, **Settings > Upload bridge** also lists a **Key of each printer**. The
API key above them sends to the printer in use; a printer's own key always means that printer:

1. In OrcaSlicer, make one printer preset per printer, each with the connection settings above (OctoPrint,
   `127.0.0.1:8765`).
2. Press **Copy** next to a printer's name, paste the key into that printer's preset as **API Key / Password**, press
   **Test** and save the preset.

Selecting the preset then makes its printer the one in use, so the Kobra Control tab and the Device tab show it, and
Print and Send go to it even if you pick another printer in Kobra Control afterwards. The print setup window opens on
the preset's printer; a printer you pick there wins for that print.

A key stays the same when you rename a printer or change its address. It stops working when you remove the printer or
press **New key**: OrcaSlicer's upload is then refused, not sent to another printer. Give the preset a new key before
you restart OrcaSlicer: the first time a preset is selected after a start, Kobra Control replaces a key it does not
know with the bridge's own, which sends to the printer in use (a notification says it set the preset).

What the bridge does and does not do:

- It listens on 127.0.0.1 only. Other computers on the network cannot reach it.
- Every request needs the API key. The key is kept in the plugin's storage folder in its own file
  (`bridge_key.txt`, readable by your user only), never in the settings file. **New key** replaces it at once, and
  every printer's key with it; paste the new keys into OrcaSlicer afterwards.
- It accepts one upload at a time and at most 8 connections, 30 upload requests a minute, and locks out for a
  minute after 5 wrong keys (the answer then says so). A request without a key is refused but not counted as a
  wrong key, and a path the bridge doesn't serve (a printer agent polling `/server/info`, say) gets "not found"
  before any key check, so neither can lock out OrcaSlicer's uploads. Uploads larger than 1 GB are refused. Requests whose Host is not 127.0.0.1 or
  localhost are refused, and so are upload requests from web pages (an `Origin` or `Sec-Fetch-Site` header).
- The page for the Device tab (section 6a) is served at `/`, and its messages use `/orca/message` and `/orca/poll`.
  These paths accept the page's own requests only: the same Host rules apply, and any `Origin`, `Referer` or
  `Sec-Fetch-Site` header must say the request comes from the bridge's own page. Messages need the API key, which
  OrcaSlicer adds to the page's requests by itself; a wrong key counts towards the lockout. The page runs under a
  strict Content Security Policy (only its own scripts, no connections except to the bridge, no framing).
- It never overwrites the file the printer is printing, and a new upload with the name of a waiting print
  drops that waiting print.
- It speaks only the two requests OrcaSlicer's OctoPrint client makes (`GET /api/version` and
  `POST /api/files/local`). It is not a full OctoPrint server.
- A program already running on this computer can keep it busy (for example by sending wrong keys, which locks
  uploads for a minute) but cannot upload or print without the key. The request line and headers must arrive
  within 10 seconds.
- An **Upload** (without print) is accepted while the printer prints, as OrcaSlicer's Send is; Upload and Print is
  not.
- The API key file is made the first time the bridge is turned on (or New key is pressed), not before.
- Turning it off in Settings, or unloading the plugin, stops it.

## Web access (opt-in)

Web access opens the Kobra Control page in a browser on a phone, a tablet or another computer while OrcaSlicer runs
on this one. It is off by default.

1. In **Settings > Web access**, turn on **Serve the page to browsers**. It listens on `127.0.0.1` (this computer
   only) until you choose otherwise.
2. Press **Create access token** and copy it. It is shown only once; **New token** replaces it and signs every browser
   out.
3. For another device, set **Listen on** to **All networks**, or to **One address of this computer** with your
   Tailscale address (`100.x.y.z`), then **Save settings**. OrcaSlicer may ask to allow the address.
4. Open `http://<this computer's address>:8780` and sign in with the token. If you use a name instead of an address
   (a Tailscale MagicDNS name), add it under **Host names**.

A signed-in browser gets the printer, the camera, the slots, the files and the stock, with the same confirmations as
the tab. Settings, accounts, the certificate, Save diagnostics and the G-code console stay in OrcaSlicer. The page is
plain HTTP: use Tailscale or another VPN from outside and never forward the port on your router. See
[SECURITY.md](../SECURITY.md#web-access-opt-in).

| Problem | What to do |
|---|---|
| The browser says the name is not allowed when you open the page by name | Add that name under **Settings > Web access > Host names** and save. Addresses (`http://100.x.y.z:8780`) work without it. |
| The token is lost | It can't be shown again (only a digest is kept). Press **New token**, copy the new one and sign in again on each browser. |
| You want `https://` through a proxy (`tailscale serve`, Caddy, nginx) | Add the name the browser opens (for example `printer-pc.tail1234.ts.net`) under **Host names**; the sign-in is then accepted from `https://<that name>`. With **Listen on** left at **This computer only**, `tailscale serve http://127.0.0.1:8780` works. |
| Nothing answers from another device | **Listen on** is still **This computer only**, a firewall blocks port 8780, or OrcaSlicer is closed. |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Nothing connects, the printer does not answer on port 18910 or 9883 | LAN mode is off. Turn it on at the printer. |
| "Found an Anycubic printer, but … is in Anycubic Cloud mode" | The printer answers on the network but keeps to Anycubic Cloud. Turn on LAN mode on its screen (Settings > Network > LAN mode), or use it over Anycubic Cloud (Settings > Anycubic Cloud): status, filament and printing only. |
| OrcaSlicer's Send print job says "No available printers" | The printer preset with the `kobracontrol` agent has no printer address, and OrcaSlicer lists an agent's printer only with one. Kobra Control fills it in the first time the tab opens with a printer in use (a notification says so): save the preset. Otherwise type the printer's IP into the preset's print host. |
| Something else is wrong | Settings > General > **Save diagnostics** writes a text report (versions, model, firmware, how the printer is reached, what the network search found, the latest log lines) with passwords, tokens, e-mail addresses, IP and MAC addresses, the host names in links and `host=` values, serial numbers and other long ids hidden (file names and printer names stay). Send that file with the issue. |
| The check reports the certificate is rejected by the printer | The bundled certificate no longer matches this firmware. Install Anycubic Slicer Next and press **Find certificate** to use your own copy (see section 3). |
| Print and Send don't open Kobra print setup, or OrcaSlicer only offers Export G-code | The printer preset sends to another address or uses a printer agent, or the process preset lacks the step. Clear the printer preset's address (Kobra Control then fills it in), or add **Kobra print setup** under Process > Others > **Slicing Pipeline Plugin**, and save the presets. OrcaSlicer's printer agents are optional (section 9). |
| "Something answers at … but it is not an Anycubic printer in LAN mode" | The address is another device, often a bridge such as Kobralink, or LAN mode is off. Leave Settings > Printer address blank so the tab searches, or enter the printer's own IP there. |
| "No Anycubic printer answered the network search" | The printer is off, on another network, in LAN mode off, or the network blocks multicast. Enter its IP under Settings > Printer address. |
| Connection check fails with a timeout or connection refused | The address is wrong, or the printer is on another network. Use the printer's current IP. |
| The printer's screen shows no filament or no picture for a file sent from OrcaSlicer | Likely the printer preset skips the G-code settings block or writes no PNG preview. See section 7. |

Not supported: a standalone mode without OrcaSlicer (web access and Anycubic Cloud need OrcaSlicer running), a G-code
console over Anycubic's LAN protocol (it has none; printers reached through Rinkhals have one), and Kobra models with
no network at all (the original Kobra, Kobra Go and Neo).
