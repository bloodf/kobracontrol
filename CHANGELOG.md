# Changelog

All notable changes are listed here, in the [Keep a Changelog](https://keepachangelog.com/) format.

## [Unreleased]

## [0.39.5] - 2027-01-01

### Fixed

- Anycubic Cloud camera: on Windows, the Kobra Control tab no longer says OrcaSlicer's web view has no WebRTC. It has WebRTC, but the Agora player also needs Web Crypto (`crypto.subtle`) to join the camera's encrypted channel, and the tab has none: OrcaSlicer on Windows loads it with WebView2's `NavigateToString`, which drops the page's `file://` base address, so the page is not a secure context. macOS and Linux load it with its `file://` base. The tab now says in plain words, in every language, that the browser features the encrypted camera needs are unavailable there, with no **Turn on** again, and it asks Anycubic Cloud for no viewing ticket. The same message covers a secure context without `crypto.subtle`, so it doesn't name the cause. It suggests LAN mode, or OrcaSlicer's Device tab, which shows Kobra Control from the upload bridge at `http://127.0.0.1`, a secure context. That route needs OrcaSlicer's printer agents off, **Accept uploads from OrcaSlicer** on in Settings > Upload bridge, and the printer preset's Connection pointing to the bridge: Host Type OctoPrint, the bridge's address and API key under Hostname, IP or URL and API Key / Password, and Device UI empty (OrcaSlicer opens that address instead when it is set). Kobra Control fills the preset in by itself, unsaved, only when it has no Printer Agent and no print host of its own; a preset that keeps Printer Agent `kobracontrol` or a `cloud:<id>` print host is left alone and has to be changed by hand. Shown in the Device tab itself, the message suggests only LAN mode. A missing WebRTC still gives the old message. Playing the cloud camera in the Windows tab is still not possible, and the check stays: in headless Chrome, the bundled Agora SDK's encrypted join fails without `crypto.subtle`, and a loopback page in an iframe of the tab would not be a secure context either. Tested in headless Chrome on macOS only, with no network, not on Windows, not in OrcaSlicer and not with a printer's camera; the Device tab route is untested on Windows with a real camera. German now calls OrcaSlicer's Device tab Gerät-Tab everywhere, as OrcaSlicer does. Reported by tdue21 on Orca Cloud.
- Upload bridge: the OrcaSlicer setup steps in Settings > Upload bridge, and the manual steps in the setup guide, now say to leave the printer preset's **Device UI** field empty, in every language with OrcaSlicer's own name for the field. With an address there, OrcaSlicer's Device tab opens that address instead of Kobra Control.
- LAN camera: after stopping, no more video reaches the page; on a busy computer a little more of the stream could still arrive. Tested with simulated streams only.

## [0.39.4] - 2026-12-31

### Fixed

- LAN printers: after a No in OrcaSlicer's network permission dialog, Kobra Control no longer brings the dialog back about once a minute. The connection now waits and the tab says why. Only your action asks again: **Try now** in the Kobra Control tab or on the Device tab page, **Allow** in Check everything, **Save settings** or connecting the printer yourself. A Yes there connects at once; a Yes in a dialog OrcaSlicer showed late counts at the next **Try now**. A printer that is just offline still reconnects on its own. The message for a Kobra 3 or S1 printer that another app holds now names **Try now** too, the button beside it, instead of **Retry**, in every language. The first-run offer of another printer and the Printers tab cards have no **Try now** button, so there the refusal is one line without it. Tested with a simulated OrcaSlicer permission check only.
- LAN: switching to another printer, or closing Kobra Control, now stops the old printer's connection for good. A LAN answer that came after the stop could still connect to the old printer; a timeout could still read the saved certificate pins, look for Rinkhals' Moonraker at the old address and connect through it; a stop while connecting could leave the session open. A stopped connection now ends there. Time limits and the Rinkhals fallback of a running connection are unchanged. Tested with simulated printers only.
- Turning Kobra Control off, or OrcaSlicer unloading it, no longer starts its printer service again in the background. A Spoolman read or Device tab update of the printer agent that was still under way restarted the service, with three threads nothing stopped and, with Spoolman set, a request to Spoolman. It now does nothing. Tested with simulated printers and a simulated Spoolman only.
- LAN camera: once the Kobra Control tab's built-in player has switched to ffmpeg because the picture stayed still while the printer's stream kept coming, and ffmpeg shows that stream, it no longer tries the built-in player again after 1, 5 and 25 minutes and then every hour. In a web view that can't play that stream, each try could interrupt the video for more than 10 seconds. The camera now stays with ffmpeg until the last page showing it stops showing the video (turned off, hidden or away from the Dashboard; choosing another printer does this when only one page shows the camera), the stream address changes (as when the printer restarts; a reconnection can bring a new one too) or OrcaSlicer closes. When another page shows the camera too, a printer switch may not end it, and going back to the first printer then keeps ffmpeg. The next start tries the built-in player again, and nothing is saved in Settings. Other built-in player errors, and a still picture while ffmpeg shows no picture of that stream (missing, not checked yet or failing on it), are still tried again on the old schedule. This does not make the built-in player play that stream; why it stays still there is not known yet. Tested with simulated printers and players only, not in OrcaSlicer's Linux Snap or with a printer. GitHub #248, thanks @einherrmerlin.

## [0.39.3] - 2026-12-31

### Fixed

- The Filament widget on the Dashboard can be made 4 columns wide, so a 4 x 4 Filament widget is possible. It was added in 0.39.2, which did not reach Orca Cloud, so it is listed here again. In **Edit layout**, drag its right or left edge, or use Shift and the arrow keys, then **Save layout**; the size is kept after a restart. At 4 columns the slot cards take fewer per row and the widget grows taller to show all of them, with each slot's status, amount, preset, Change, Feed, Retract and edit buttons. Saved layouts and the default layout are unchanged. Checked again in headless Chrome at the narrowest Dashboard that can still be edited, with an overlay scrollbar and with a classic one, with simulated printers only. Asked for by tdue21 on Orca Cloud.
- LAN camera: the Kobra Control tab's built-in player no longer stays on "Starting the camera…" while the printer's stream keeps coming. When the player fell more than 1 s behind, it jumped to 0.1 s before the newest frame. A 6.67 fps stream, as in that report, has no next frame there, so a web view could wait at that spot, and the player jumped again about every second. It now jumps to half a second before the newest frame, and not again until the player has played on past that half second; a frame or two after the jump, then a stop again, as that report measured, does not count as playing. When the stream keeps coming but the picture stays still for 10 seconds, the camera switches to ffmpeg, as when the player can't play the stream at all; without a usable ffmpeg it says so. A pause in the stream, a hidden page or a player that isn't playing doesn't count. Tested in headless Chrome and with a simulated player only, not in OrcaSlicer's Linux Snap or with a printer. GitHub #248, thanks @einherrmerlin.
- LAN camera through ffmpeg: a camera slower than 30 frames a second no longer drops to about one picture every 5 seconds. ffmpeg repeats such a camera's frames to make 30 a second, and a repeated frame is the same JPEG. The page never confirmed a picture it already showed, so Kobra Control waited 5 seconds before it sent the next one. The page now confirms it at once, so the picture keeps the camera's own rate, a still scene doesn't hold it up, and the next change shows at once. A new picture is still sent only after the page has shown the last one, and the ffmpeg command is unchanged. Tested in headless Chrome with simulated 6.67 fps pictures only. GitHub #249, thanks @einherrmerlin.

## [0.39.2] - 2026-12-31

### Fixed

- The Filament widget on the Dashboard can be made 4 columns wide, so a 4 x 4 Filament widget is possible. It stopped at 5 columns, even though its slot cards fit in 4. In **Edit layout**, drag its right or left edge, or use Shift and the arrow keys, then **Save layout**; the size is kept after a restart. At 4 columns the slot cards take fewer per row and the widget grows taller to show all of them, with each slot's status, amount, preset, Change, Feed, Retract and edit buttons. Saved layouts and the default layout are unchanged, and the other widgets keep their least sizes. Tested in headless Chrome with simulated printers only. Asked for by tdue21 on Orca Cloud.

## [0.39.1] - 2026-12-31

### Fixed

- OrcaSlicer's Send print job window no longer greys out an ACE slot holding a filament variant when the slot is reported with a Spooler or user preset. With such a preset OrcaSlicer compares the slot's type to the sliced type exactly, and most PLA Matte, PLA High Speed, PLA Silk and PLA+ presets, Generic and Anycubic ones included, are typed `PLA`. A variant now goes out as its base type (`PLA Matte`, `Matte PLA`, `PLA+` -> `PLA`, `TPU 95A` -> `TPU`), and OrcaSlicer's own types keep their exact name, so `PET`, `PC-ABS`, `PA6-CF` or `PLA-AERO` still only match themselves. A few presets carry the variant in their type, such as Goofoo's `PLA Silk` and `PETG HF`: a slot reported with a Spooler or user preset made from one goes out with that preset's own type when OrcaSlicer reads it as the slot's type, so it isn't greyed out either; a preset of another type, such as `PLA-CF` on a `PLA` slot, never replaces the slot's. Kobra print setup now reads the variant from each filament's preset (`filament_ids` and `filament_settings_id` in the project or the G-code), so a Generic PLA Matte or Spooler `Matte Black PLA` filament takes an RFID `PLA Matte` slot without a variant warning. Plain `PLA` sent to a variant slot still warns, and the printer still gets the type OrcaSlicer sent. An untagged `PLA` slot names no variant (the ACE says `PLA` for any spool without a tag), so it takes a PLA Matte, Silk or High Speed filament without a variant warning, as before; an RFID tag saying plain `PLA` still warns. An untagged ACE slot linked to a Spoolman spool stored as plain `PLA` takes the variant from the spool's name or preset (`Matte PLA Tan` -> `PLA Matte`). An RFID tag of the same family always wins over the spool, and a colour name such as `Metal Grey` alone is never read as a variant. Reversed names such as `Matte PLA`, `High Speed PLA`, `PLA-HS` and `ABS Plus` stay in their family. A quoted filament type in the G-code settings, such as `"PLA Flex"`, is read without its quotes. The first version of this change was tried on a Kobra S1 Combo in OrcaSlicer 2.5; the corrections on top of it were tested with simulated printers only. GitHub #247, thanks @ianloic.

## [0.39.0] - 2026-12-30

### Added

- Kobra 3 Max V2 (model code 20032) support, experimental. It connected read-only before. Now it can heat, move, feed and print like the Kobra 3 Max, with a 300 °C nozzle and 90 °C bed limit, a 426 x 420 x 501 mm bed and one LAN client at a time. OrcaSlicer is told the matching Kobra 3 Max V2 model id. GitHub #245, thanks @rogges107-coder.

## [0.38.0] - 2026-12-28

### Added

- Kobra X print setup shows purge in metres and grams by filament and the adjusted print cost when prices are available. When Kobra Control tracks usage in Spoolman, you can include purge from a complete set of change commands for the current print. This is off by default. A flush matrix estimate for custom profiles only changes the displayed material and cost. GitHub #239.

### Fixed

- The dashboard and Stock tab keep a spool visible while the ACE reports that it is feeding or retracting that slot. Actions that need a ready slot still require status 5. A gap in the reported slot list no longer shifts other spools to the left on the printer picture. GitHub #235.
- The Anycubic Cloud camera is no longer refused on Linux when OrcaSlicer's web view has what it needs: `RTCPeerConnection`, a secure context and `crypto.subtle`, as on macOS and Windows. A Linux web view without them, as in most OrcaSlicer builds, still says why and points to LAN mode, and no ticket is asked for. The camera stays in OrcaSlicer and off in Web access. Not tried on a Linux computer with such a web view yet. Thanks @maxthebai for the idea in GitHub #243.
- The plugin package now carries `NOTICE.md`, with the third-party credits and MIT notices of the Anycubic Cloud sources and the Agora SDK, next to `LICENSE` and the page's licence texts.

## [0.37.0] - 2026-12-27

### Added

- Kobra print setup times each Kobra X filament change from the sliced G-code. Anycubic's change G-code writes the change it times between `; FLUSH_START` and `; FLUSH_END` as `;;;` lines (`M400 P<ms>` waits, `G1` moves and extrusions, `SET_VELOCITY_LIMIT`), which Anycubic Slicer Next counts and OrcaSlicer reads as comments. Kobra Control adds them up for every change and puts them in place of the fixed time OrcaSlicer counts per change (`machine_load_filament_time`, plus the unload and tool change times), so the print time in the print setup window no longer depends on a guessed 38 s, or on 0 s. A note under the time names the number of changes, their average time and OrcaSlicer's own estimate. On the two changes attached to the issue it gives 36.1 s and 32.0 s, where Anycubic Slicer Next gives 36.4 s and 32.1 s. Blocks inside the settings block are never read. GitHub #239, thanks @SuhovDE.
- The print setup window also adds the purge of those changes to the filament weight, with each filament's own diameter and density (1.75 mm and 1.24 g/cm³ when the G-code gives none). When OrcaSlicer counts the purge already (`; EXTERNAL_PURGE` in the change G-code, or purge in the prime tower), nothing is added and the window says so. G-code without these blocks, such as single-colour prints and the Kobra 3 and S1, shows the same as before.

## [0.36.1] - 2026-12-24

### Fixed

- **Add raw printer reports** in **Save diagnostics** no longer stays empty over Anycubic Cloud. The cloud connection now records into the report, so the print options the cloud lists for the printer (`printOptions/cloud`) and the ACE and spool holder reports show up. Turning the option on while already connected adds the print options read for this session right away, without reconnecting. GitHub #235, thanks @luizbon.
- Web access no longer drops a status update when a poll answer is lost: polls carry an acknowledgement so the missed update is sent again. Behind an HTTPS proxy, the web access session cookie is marked `Secure`.
- When OrcaSlicer refuses the Anycubic Cloud MQTT connection, Kobra Control waits for **Retry** or a new sign-in instead of trying again on a timer.
- The cloud camera works with Agora SDK 4.25.0, which added new access point domains to its lists.
- Settings are saved as new files readable only by you (`0600`) and moved into place, so a crash never leaves a half-written file.
- A cloud print that was sent no longer shows as failed when the status refresh right after it fails.

## [0.36.0] - 2026-12-24

### Added

- Over Anycubic Cloud, a print can now carry auto-leveling, vibration compensation, flow calibration and time-lapse, for the printer models the cloud lists them for. Kobra Control reads that list as Anycubic Slicer Next 2.0.0.7 does (`GET /v2/device/getPrintOption`) and sends the options the way it does. The Files tab and the print setup window show only the options listed for your printer; a model the cloud lists none for keeps them off, as before. If Anycubic refuses a print with these options, it is sent once more without them. Taken from Anycubic Slicer Next 2.0.0.7 and not yet tried on a real Kobra S1. GitHub #235, thanks @luizbon.

## [0.35.2] - 2026-12-23

### Fixed

- A Spoolman address with a user name and password, such as `https://user:password@spoolman.example.com`, now works: Kobra Control signs in to Spoolman with HTTP Basic Auth, as Spooler does. GitHub #233, thanks @egormanga.

### Security

- The Spoolman password stays out of OrcaSlicer's Device tab, web access, the Requirements and Check everything rows, the filament use list and the print history shared with Spooler. Saving settings in the Device tab keeps the stored password. Spoolman may only redirect Kobra Control to the same scheme, host and port, so the password is never sent over plain HTTP after HTTPS. An address with spaces or line breaks in it is refused.

## [0.35.1] - 2026-12-21

### Fixed

- With Anycubic Cloud on, OrcaSlicer no longer keeps asking for network access to the IPv4 and IPv6 addresses of `mqtt-universe.anycubic.com:8883`. The plugin looked the name up first and connected to the address it got, which OrcaSlicer's permission for the host name does not cover, so each address was asked about as a new host. The connection is now made by host name, so the one permission for `mqtt-universe.anycubic.com` covers it. It tries IPv4 first and IPv6 only when IPv4 fails, and never a second time after OrcaSlicer refused it. Not tried in a real OrcaSlicer yet. GitHub #231, thanks @BellaTrix-PoE.

## [0.35.0] - 2026-12-21

### Added

- Each saved printer has its own API key for the upload bridge, listed with a **Copy** button under Settings > Upload bridge. Paste it into that printer's OrcaSlicer preset and Print, Send and Kobra print setup go to that printer without picking it in Kobra Control first. Selecting the preset also makes its printer the one in use, for the Kobra Control tab and OrcaSlicer's Device tab. A printer you pick in the print setup window still wins for that print, and an upload with a removed printer's key is refused, not sent to another one. The bridge's own key works as before. **New key** replaces every printer's key too, so paste the new ones into their presets. See [A key for each printer](docs/setup.md#a-key-for-each-printer). Thanks @lenonmoreschi.

## [0.34.2] - 2026-12-21

### Fixed

- A Kobra X with an external ACE Pro over Anycubic Cloud should now show the ACE's slots next to the spool holder: 7 slots with one ACE Pro, and no fourth spool holder slot with a grey `?`. The Filament card showed only the spool holder and said that no ACE was connected. The plugin now reads the same printer details as Anycubic Slicer Next and asks the printer itself for its filament slots, and an older copy kept by the cloud no longer replaces the printer's answer. This was built from how Anycubic Slicer Next works and has not been tested yet on a real Kobra X with an ACE Pro over Anycubic Cloud. If the slots are still missing, turn on "Add raw printer reports" under Settings > General, wait a minute and use Save diagnostics: the report now includes what the cloud says about the slots. Thanks @lenonmoreschi.

## [0.34.1] - 2026-12-20

### Fixed

- Anycubic Cloud sign-in and access no longer fail with `CERTIFICATE_VERIFY_FAILED` (`unable to get local issuer certificate`) on a computer that lacks the root certificates of Anycubic's servers, as can happen on Windows and in Linux AppImage or Flatpak installs. The plugin now brings the public roots of Anycubic Cloud and its Amazon S3 storage and uses them next to the system's own. Certificates and host names are still always verified. Thanks @lenonmoreschi.

## [0.34.0] - 2026-12-18

### Added

- Rinkhals `mjpg-streamer` and other plain HTTP MJPEG cameras (`http://<printer>:8080/?action=stream`, `.mjpeg`, `.mjpg`) play without ffmpeg, at up to 30 frames a second. Not tried on a printer yet.
- RTSP, HTTPS and password-protected H.264 cameras play in the built-in player at their own frame rate. ffmpeg copies the video instead of decoding it, so it takes next to no CPU. Another codec, or a system without H.264 playback, still gets pictures without any setting to change. Not tried on a printer yet.

### Changed

- The camera shows up to 30 frames a second on every path. The ffmpeg picture fallback went from 5 frames a second at 640 pixels to 30 at up to 1280 pixels, and uses more CPU for it.
- The printer's own stream reaches the page in about half as many messages at 30 frames a second, and stays closer to live. A wrong timestamp no longer slows it to 10 frames a second for a moment.
- This does not change what the printer sends: stock firmware sets the frame rate of its LAN stream (`:18088`), often about 10 to 15 frames a second on a Kobra X. See [Camera stream](docs/setup.md#camera-stream).

### Fixed

- The Printers tab shows the camera picture of the printer in use while its camera plays as pictures in the Dashboard, also when the page can play H.264.
- OrcaSlicer's Device tab no longer keeps an old status and camera picture until `Ctrl + R`. When the plugin restarted or was updated, its connection to the page dropped for a moment, or the printer in use changed from the other page, the page now asks for the printer again by itself. GitHub #214, thanks @kobra-orca.

## [0.33.0] - 2026-12-16

### Changed

- The tab is built on the shared UI foundation 6.0.0 (Tailwind CSS 4 and Reka UI) instead of PrimeVue: the same look and the same controls, in a page about 43 kB smaller and a wheel about 39 kB smaller. The wheel now ships the foundation 6 notices (aria-hidden, Clsx, Floating UI, Lucide, Manrope, ohash, Reka UI, Tailwind CSS, tailwind-merge, TanStack Virtual, Vue, VueUse) and none of PrimeVue's. Needs Chrome 111, Safari 16.4 or newer (Tailwind CSS 4's browser floor).

### Fixed

- Turning off the Upload bridge in Settings > Printing no longer clears the Printer Agent on presets that still point at 127.0.0.1:8765.
- Local camera playback diagnoses FFmpeg builds missing FLV demuxer support (for example inside Flatpak sandboxes) and guides choosing a compatible build or stream inside the sandbox (#214, thanks @kobra-orca).
- Anycubic Cloud sign-in and renewal work from the browser with Anycubic Slicer Next closed. Switching accounts invalidates pending printer choices, camera requests and file confirmations.
- Cloud storage checks beyond the first 100 entries. Incomplete lists and ambiguous names block deletion and native name-only printing. Confirmed prints and deletions follow the selected files across refreshes.
- Cancelling before dispatch stops the order. The plugin rechecks the active printer and job before retrying a refused order.

## [0.32.0] - 2026-12-14

### Please test

- **Camera stream URL** (Settings > Camera): point it at a Rinkhals mjpg-streamer, go2rtc or HTTPS proxy stream; the picture should play, also for a cloud-only printer and while the printer is off.
- **Skip objects** during a print sent from OrcaSlicer with Exclude objects on: the plate preview, numbering and Skip selected.
- **Choosing slots when printing from Files**: pick a slot per filament and check the print uses it.
- **Web access** (Settings > Web access): sign in from a browser on another device with the access token, also behind `tailscale serve` or another HTTPS proxy with the name under Host names.
- **The cloud camera** (Anycubic Cloud printers): the picture should still start in the Kobra Control tab and the Device tab.
- **Language**: Kobra Control should follow the language OrcaSlicer runs in.

Heating, print settings during a print and ACE drying over Anycubic Cloud stay off in this release.

### Added

- **Camera stream URL** (Settings > Camera). Optional, per printer, blank by default. Set it to a Rinkhals `mjpg-streamer` stream, a go2rtc stream or an HTTPS proxy when that program holds the camera and the printer's own `:18088/flv` stream has no pictures. The printer's stream is unchanged while the field is blank. Thanks @compact161.
- **Skip objects with a plate preview.** While a print runs, **Skip objects…** draws the plate from above with each object outlined and numbered. Click an object, or press Space or Enter on it, to mark it for skipping (it turns red); click again to unmark it. Objects already skipped are grey. The list under the picture carries the same numbers, and **Skip selected** asks first, naming the objects. The outlines come from files sent from OrcaSlicer in this session with Exclude objects on (Process > Others); other files list their objects by name. Over Anycubic Cloud and through Rinkhals the section says skipping is not available there. Not tried on a printer yet. GitHub #205, thanks @tamquy9999.
- A printer reached by name accepts the camera URL it announces on its own IP. A stream the printer announces on any other host is still not opened.
- **Choose the slots when printing from Files.** Under a file's details each filament has the print setup's slot picker: choose the ACE or spool holder slot it prints from (same material family only). Each starts on the slot the printer would use anyway, so an untouched print goes as before; once you pick one, a slot of another material blocks Start printing and another kind of the same material (PLA in a PLA Silk slot) is named in the confirmation. Works with several printers (each printer's own slots) and over Anycubic Cloud, where one filament is offered per loaded tool because the cloud gives no file details. Through Rinkhals the printer chooses the slots, since its print start takes only the file; the panel says so.
- **Moving from the Orca Cloud copy back to a file install keeps your printers.** A wheel installed from a file now takes the printers, addresses and setup state of an Orca Cloud install of Kobra Control on this computer, as updates already did, never replacing a file it has. Your Anycubic Cloud sign-in and the upload key stay with the Orca Cloud copy (sign in again), and nothing is taken when more than one Orca account has Kobra Control here, because OrcaSlicer doesn't tell a plugin which account is signed in.
- **Web access** (Settings > Web access, off by default). Open the Kobra Control page in a browser on this computer, your network or a VPN such as Tailscale while OrcaSlicer runs, and sign in with an access token shown once in Settings. The browser sees the printer and uses its controls; Settings and accounts stay in OrcaSlicer. GitHub #206, thanks @tamquy9999.

### Fixed

- A camera stream URL set in Settings now plays for a printer reached only through Anycubic Cloud (in place of Anycubic's cloud camera) and while the printer is off or out of reach. It is a camera of its own (go2rtc, a webcam), so the printer's state no longer stops it.
- Signing out of Anycubic Cloud asks first: every cloud printer disconnects until you sign in again.
- Web access works behind an HTTPS proxy such as `tailscale serve`, Caddy or nginx: the sign-in and the page are accepted from `https://<name>` when that name is listed under Settings > Web access > Host names. Before, the sign-in was refused.
- Windows: Print and Send through the upload bridge no longer reports "upload failed" for a file that reached the printer. The object outlines for Skip objects are read before the bridge removes its temporary file, and a temporary file that can't be removed is only logged.
- Settings > Upload bridge in the Kobra Control tab no longer shows an empty API key after the Device tab or a web access browser loads.
- Web access: two browsers signed in at the same time no longer turn each other's camera off and on every few seconds. Each browser page keeps its own claim on the camera and on printer updates.
- A Kobra 3 or S1 that is slow to answer (still starting up, or a weak network) is no longer reported as "another app holds the printer". Only a refused login counts toward that message; other failures keep retrying on their own.
- Setup guide: choosing Local network no longer gets stuck on the Anycubic account step when Anycubic Cloud was turned on before, and no longer opens Anycubic's sign-in page in your browser.
- Kobra X head hub: a spool loaded without tapping its tag no longer stays linked to the previous spool in Spoolman. When the colour no longer matches, the slot is linked by colour as usual, so the next print is booked against the right spool.
- A camera stream URL set in Settings that the built-in player can't read now stays with ffmpeg until you change the URL. Before, the built-in player tried it again after a minute, five minutes and so on, and the picture stopped each time.
- A printer model Kobra Control does not know yet stays status-only for the fan and the camera light too. Before, a fan or light command was still sent to it.
- A very long job name no longer leaves a space or a dot before ".gcode" in the printer's file name.
- Skip objects: an object named "None" can be skipped, and objects already skipped are not sent to the printer again.
- Kobra Control follows the language OrcaSlicer runs in again. Released OrcaSlicer versions report their language in a different place than Kobra Control read it from, so it showed English or the system language instead.
- A page request whose answer never comes (a laptop that slept, a dropped connection over web access) now gives up after a minute and says so, instead of waiting for ever: Connecting shows its Retry again, and saving settings, a slot's preset change, the skip list, the Files list, the web access token and the cloud camera stop waiting. Commands keep their own timeouts.
- Web access: the Stock tab's Link works when Spoolman is set (it was always off with "No Spoolman address"); the browser is told only that an address is set, never the address.
- Web access: controls that stay in OrcaSlicer are left out or off with one reason ("Open Kobra Control in OrcaSlicer for this") instead of failing after the click: Rename, Print Assist, a slot's preset Change, the cloud camera, Edit layout, the first-run search, printer choice and certificate, and the links to Settings. The page reads which messages are allowed from the web access server itself, so the two can't disagree.
- Anycubic Cloud prints no longer carry auto-leveling or vibration compensation: no reference sends them over the cloud, so they stay out of every cloud order. The Files tab shows its options off over the cloud and sends them off. Correction to 0.31.0's "Cloud prints now carry the print window's options": the print window locks every option for a cloud printer, so none of them was ever chosen there; only the Files tab sent its defaults.
- Web access: opening the page at a name that is not allowed (or signing in through a proxy) shows a short page saying to add the name under Kobra Control > Settings > Web access > Host names, instead of a bare `{"error": "refused"}`. The name the browser used is not repeated.
- Printers tab: a cloud job that is still preparing has a Stop button, as on the Dashboard.
- Translations: the Printers tab's button labels and the print setup's slot summary are whole sentences with the printer's name in them, so every language can order the words its own way.
- Print setup: pressing Refresh and then choosing another printer no longer leaves the Refresh spinner running.
- Skip objects: **Skip selected** is off with the same reason as the other controls while the printer is out of reach, and a skip that got no answer reads the object list again, since it may have been applied.
- Settings: a value the plugin refuses is named by its label in your language ("check Camera stream URL"), not by its internal key, and its field is marked until a save goes through.
- Accessibility: an object marked for skipping in the plate preview is hatched and outlined thick, not only red; the jog buttons are 44 px on a touch screen.
- Settings > Web access: a new access token is taken off the screen once copied, or after a minute, with a note saying so.
- A print ledger file that can't be read at the moment Kobra Control saves (cut short by a crash or a full disk, or held by another program) is set aside as `usage_ledger.json.bad-<time>` and the prints waiting to be booked are kept; before, they were saved over as if another window had removed them, without a message.
- An unexpected error while booking a finished print no longer drops its filament use: what was not booked is listed under Filament use as not confirmed, to check in Spoolman.
- A new storage folder (a second download of the wheel, or a new Orca Cloud listing) now also takes the earlier install's prints waiting to be booked and its Filament use list (added to, never replacing, what is there), the certificate found with Find certificate and the pinned printer certificates, the web access token and the spool holder materials. The Anycubic sign-in, the bridge key, the web access token and the certificate files are created readable by you only.
- Resetting a slot card's preset to automatic forgets only this printer's choice. The choice made in Spooler or on another printer for the same filament stays, and no `spooler` folder is created on a computer without Spooler.
- A preset picked for a tagged spool is found again when the printer reports the tag with other upper/lower case or spacing.
- A sliced file with a filament weight that is not a number, infinite or negative no longer sends that weight to Spoolman (a negative one added filament back to the spool).
- Malformed data no longer breaks a whole read: a Spooler stock row whose colours are not a list, a deeply nested answer from Anycubic Cloud, and an ACE box report whose id is a list or an object.
- Find certificate skips named pipes and device files in the chosen folder instead of waiting on them forever.
- Docs: the README, the setup guide and SECURITY.md list every network permission (upload bridge, camera stream URL host, Rinkhals ports, Anycubic's picture host) and every file written outside the storage folder; the setup guide has a Web access section with troubleshooting; the "not supported" lines no longer contradict web access and the Rinkhals G-code console.

### Changed

- Built on ui-foundation 5.27.0. The cloud camera's Agora addresses are passed to the page host instead of patching its shared CSP, and the vendored filament matcher is the slim copy without the Open Filament Database part, which Kobra Control no longer uses. No change you can see.

### Security

- The camera's ffmpeg may open only the stream's own protocols (`-protocol_whitelist`), so a redirect or a playlist can't make it read a local file.
- A user name and password in the camera stream URL are hidden in the page, in camera errors and in Save diagnostics.
- Save diagnostics also hides host names in links and in `host=`/`Host:` values (a `.local` or Tailscale printer name, the Spoolman host), IPv6 addresses, whole UUIDs and quoted passwords that contain spaces. The README and setup guide list what is hidden.
- The Device tab's page can't set a camera stream URL through Settings > Printers either; it is set in the Kobra Control tab, where OrcaSlicer asks about its host.
- A printer reached by name can't point the camera at this computer's own address.
- The camera's name lookup never holds up OrcaSlicer's window: it uses the last answer while the name is looked up again, and only one lookup runs per name at a time. A name not answered yet is no longer logged as a stream "not on the printer".
- The Device tab's page is shown camera stream URLs without their user name and password.
- Web access listens on 127.0.0.1 unless you choose another address, needs the access token (kept only as a digest), uses an HttpOnly, SameSite=Strict session cookie, refuses other web sites (Host and Origin checks), and gives a signed-in browser no settings, keys, certificates, cloud sign-in or diagnostics. It is plain HTTP: use Tailscale or another VPN from outside, and never forward its port.

## [0.31.2] - 2026-12-11

### Please test

- **Two slots that read the same NFC tag** (Spoolman tag field set in Settings > Spoolman): the Spoolman spool should stay where it is and not move from one slot to the other. Two spools of the same Anycubic product in the ACE Pro should still each link by colour.

Heating, print settings during a print and ACE drying over Anycubic Cloud stay off in this release.

### Fixed

- **A Spoolman spool no longer jumps between two slots that read the same tag.** When two loaded slots reported the same NFC tag at once, automatic linking linked the tagged spool to one slot and then moved it to the other. Kobra Control now leaves a tag two loaded slots share alone for the rest of the session, so link those slots by hand. Slots that share a factory tag naming no spool, such as two spools of the same Anycubic product, still link by colour as before.

## [0.31.1] - 2026-12-11

### Please test

- **Updating keeps your printers**: after installing this version, your saved printers, settings and Anycubic Cloud sign-in should still be there, with no setup guide opening.
- **Printing a file from OrcaSlicer's file manager**: with "Show print setup before sending" on, the Kobra print setup window should open and let you pick the slot for each colour.
- **A multicolour print where OrcaSlicer's Send print job window shows only "Ext"**: the Kobra print setup window should start with each colour on its closest slot, and the print should use those slots.

### Fixed

- **Your printers survive an update.** OrcaSlicer gives each install of a plugin its own data folder: a wheel saved under a new file name (a second download becomes "kobracontrol_any (1).whl"), or a move from a file install to Orca Cloud, started with an empty one, so every printer had to be added again. A new data folder now takes the saved printers, settings, cloud sign-in and upload bridge key of the newest earlier Kobra Control install, once, and the setup guide no longer opens as if it were a new install.
- **Printing a file already on the printer asks which slot each colour uses.** Printing from OrcaSlicer's file manager (a file sent to the printer or to Anycubic Cloud) used the loaded slots in order without asking, so a multicolour file started on the first colours. With "Show print setup before sending" on, the Kobra print setup window now opens for it as it does for Print. Over Anycubic Cloud, which gives no file details, it lists one filament per loaded slot.
- **A multicolour print sent with only "Ext" in OrcaSlicer's dialog no longer fails.** When OrcaSlicer's Send print job window can't map the printer's slots it offers only the external spool, and every colour went to it. Several filaments on the external spool now count as no choice: the Kobra print setup window starts from its own colour match, and without it the loaded slots are used.

## [0.31.0] - 2026-12-11

### Please test

- **NFC tags on a Kobra X** (Spoolman tag field set in Settings > Spoolman): unload a spool, tap its tag, load it, and check the slot links to that spool. Load a spool without tapping and check the slot keeps its link. Thanks to @Trentan for the captures and the prototype this is built on.
- **Opening OrcaSlicer after loading tagged spools on an ACE Pro**: the slots should link to their spools when Kobra Control connects.
- **A printer that is switched off**: the page should say Offline in one calm line and pick the printer up again when it is back.
- **Several printers on Anycubic Cloud**: live status, Pause and Stop on each, now over one shared cloud connection.

Heating, print settings during a print and ACE drying over Anycubic Cloud stay off in this release.

### Added

- **Spools loaded while OrcaSlicer was closed are linked when it opens.** If a Spoolman tag field is set, each loaded ACE Pro slot whose NFC tag names one spool is linked to it on connect. Slots with no tag, an unknown tag or a tag two slots share are left alone, and a slot you linked by hand to an untagged spool of its colour keeps that link. The Kobra X's own filament hub is left out of this, because it keeps the last tag of a slot after the spool is pulled, so on connect Kobra Control can't tell a fresh tap from an old one. By @Trentan (#190, #189).

### Changed

- **A printer that is switched off is no longer an error.** When a printer is off, asleep or out of reach (on the LAN or on Anycubic Cloud), the page says so in one calm line with when it was last seen, and the badge says Offline. No red alert, no countdown, no toast, and nothing comes back after you close it. Kobra Control keeps trying quietly and picks the printer up again when it answers. Things you have to act on (an ended cloud sign-in, another app holding the printer, something else answering at the address) are still said. The Printers tab shows an offline printer as Offline without an error line.
- **One Anycubic Cloud connection for the whole account.** All your cloud printers now share one MQTT session instead of one each. If Anycubic refuses the login, Kobra Control stops asking until you sign in again or press Retry, and says so once. Network drops are retried with a growing, slightly random delay, so several printers and windows don't all retry at the same moment. When Anycubic's broker reports a printer offline, it shows as offline at once.

### Fixed

- **The shared OrcaSlicer data folder is only taken from inside OrcaSlicer's own data directory**, and the start guide no longer opens twice when the plugin is turned on again quickly (ui-foundation 5.26.1).
- **A long cloud print behind many newer jobs is still found.** When more than 100 newer jobs on your other printers pushed it off the first page, the printer showed idle, Pause and Stop couldn't find the job, and a new print could be started on it. Kobra Control now looks the job up among the printing ones, and a printer Anycubic reports as busy is treated as busy even when its job can't be found.
- **Settings > Anycubic Cloud no longer shows "Signed in" after the session ended.** The sign-in is read again each time Settings opens, and the end date updates while OrcaSlicer stays open.
- **Cloud camera:** when the printer refuses to start its camera, the page says so at once instead of after 30 seconds, and stopping the camera while it is still joining no longer leaves the video session open.
- **Cloud session renewal:** a renewal that fails after you signed in again no longer eats into the new sign-in's renewals, and a broker refusal right after a renewal renews the right session.
- **Settings > Anycubic Cloud:** Add is off when 16 printers are already saved, as in Settings > Printers.
- **Cloud prints now carry the print window's options.** Time-lapse, auto-leveling, vibration compensation and flow calibration chosen in the print window go with an Anycubic Cloud print as they do on the LAN (they were dropped before). Time-lapse uses the cloud's own field; the other three are not documented for the cloud yet, so if Anycubic refuses them the print is sent without them and the log says so. Drying stays off over the cloud.
- **A cloud job that is still getting ready is no longer offered Pause.** While Anycubic reports the job as not yet printing (heating, levelling and the like), Stop stays available and Pause waits until the print runs, as on the LAN.
- **A printer that leaves a shared cloud session stops its traffic.** When one cloud printer disconnects while others stay, its topics are unsubscribed.
- **Anycubic Cloud live status refused with MQTT code 5.** Since 0.29.2 Kobra Control logged in to Anycubic's MQTT broker with a client id of its own making (the session token plus the printer id), which the broker can refuse as "not authorized" (CONNACK 5) even though the sign-in itself worked. It now uses the client id Anycubic's own slicer uses, the one confirmed against the live broker. If the broker still refuses a freshly renewed session, the page says once that the sign-in was not accepted and asks you to sign in again, instead of renewing again and again. An account without an email address (the broker's login needs one) now gets a clear message instead of the same refusal.
- **NFC tags link Spoolman spools on the Kobra X's own filament hub.** The Kobra X reports a tapped tag differently from the ACE Pro, so its tags were ignored. Now unloading a spool, tapping a tag and loading it links the tag's spool. Because the hub keeps a slot's last tag after the spool is pulled, a spool loaded without tapping its tag is not linked to the spool whose tag the slot still shows. ACE Pro slots behave as before. Found, fixed and tested on a Kobra X by @Trentan (#188, #198).

## [0.30.0] - 2026-12-10

### Please test

- **Sign in at Anycubic** in Settings > Anycubic Cloud (the browser sign-in) and tell us whether it works for your account.
- **One cloud Send, or Upload only, to a cloud printer**, then check the file shows in the Files tab. Uploads you keep are now stored in your cloud files instead of as temporary uploads.

Heating, print settings during a print and ACE drying over Anycubic Cloud stay off in this release.

### Added

- **A G-code console for printers reached through Rinkhals (experimental).** Turn on Settings > General > G-code console, and the Activity widget gets a line where you type G-code; the printer's answer shows in the log. Anycubic's LAN mode and Anycubic Cloud take no G-code, so it works only with a Kobra 3, S1 or S1 Max running Rinkhals on your network. It's off by default, can only be turned on in the Kobra Control tab, and works only while the printer is idle. It sends moves, the fan, motors off and status commands (such as M114 or GET_POSITION). Heating commands are refused, whatever their spelling or case, and so are macros and other commands, since Kobra Control can't check what they do. Nothing is sent when a line is refused. Asked for by maker_paul01 on Orca Cloud.
- **Sign in to Anycubic Cloud without Anycubic Slicer Next.** Settings > Anycubic Cloud has **Sign in at Anycubic**: it opens Anycubic's own sign-in page in your browser (or gives you the address to copy, if the browser can't be started). After you sign in, the browser lands on a page that can't open (its address starts with `https://login/?code=`); paste that address, or just its code, into Kobra Control and it signs in. Your password stays on Anycubic's page. The start guide works the same way. Using Anycubic Slicer Next's sign-in or pasting a token still works.
- **Settings show when the cloud sign-in ends**, and ask for a new one in its last two weeks. Anycubic gives no way to extend it from outside its own apps. An ended sign-in is no longer sent to Anycubic again and again: Settings say it ended.
- **Try again for a filament use Spoolman didn't confirm.** When Spoolman doesn't answer while a print's filament use is booked, the entry under Filament use > Review now has **Try again** next to "I checked it in Spoolman". It can't book the same grams twice. Before each booking, Kobra Control now notes how much of the spool Spoolman counts as used. Try again reads it again first, and if it has already gone up by the print's grams, the earlier booking did arrive: nothing is sent, and the entry moves to the checked list as "already in Spoolman". Try again only shows where Kobra Control can tell. Older entries, a print whose end it didn't see, and a call cut off when OrcaSlicer closed keep only "I checked it in Spoolman". Asked for by Er_Nando_Blando on Orca Cloud.
- **Russian translation.** The tab, the print setup window, the setup guide and the plugin's messages in Russian. Kobra Control follows OrcaSlicer's language, or pick Русский under Settings > Language.

### Changed

- The page's script now ships compressed inside the page and unpacks when the tab opens, so the page with seven languages stays within what OrcaSlicer on Windows (WebView2) can show. Nothing changes in how the tab looks or works.

### Fixed

- **A cloud Send or Upload only keeps the file in your cloud files**, and Print starts the file just uploaded by its own id, so an older file of the same name can't be printed in its place. A file stored twice under one name lists once, the newest.
- **Turning Anycubic Cloud on always asks OrcaSlicer for access to Anycubic's servers**, so the start guide's cloud sign-in no longer fails on a refusal nobody was asked for.
- **Signing out wins over a session renewal on its way**, and signing in again reconnects the cloud printers.
- **A long print behind newer cloud jobs is still found**, and the print setup no longer offers options the cloud drops.
- **The cloud camera**: an older stop no longer hides a newer start, and it resumes only what was playing.
- **The MQTT connection keeps pinging while nothing comes in**, so a quiet session no longer ends at the keepalive timeout.
- **Spoolman Try again waits two minutes before sending again a booking that may still land**, so the same grams can't be booked twice. A Spoolman address change no longer keeps the old server's spool ids.
- **A settings file that can't be read right now is never overwritten.**
- **A duplicate printer address or cloud printer is refused** instead of dropping a saved printer.
- **Links to outside sites open in your system browser** instead of inside the plugin's tab.
- **Diagnostics mask tokens inside addresses.**
- Rinkhals printers show their pictures on the Printers tab, and the camera no longer opens a console window on Windows.

## [0.29.3] - 2026-12-08

### Added

- **A cloud printer running Rinkhals gets moves, the fan and the camera.** When a printer connected over Anycubic Cloud also runs the Rinkhals firmware, Kobra Control now finds Rinkhals at the printer's LAN address and sends moves, homing, motors off and the fan through it, and shows its camera. Prints, files, the ACE and the light still go through the cloud, and the printer stays one entry in the list. The address comes from the printer's entry in Settings > Printers, or from the printer preset's address. The page header says "Anycubic Cloud + Rinkhals", and the Dashboard banner says which path does what. Heating and ACE drying stay off, as before. If Rinkhals stops answering, the cloud-only controls come back on their own.

## [0.29.2] - 2026-12-08

### Fixed

- **Kobra Control no longer fights Anycubic Slicer Next or the phone app over the cloud session.** With another Anycubic app signed in to the same account, each sign-in ends the other's session. Kobra Control used to renew its session every time, which logged the other app out again and again. It now renews at most 3 times an hour. After that it stops, and Settings > Anycubic Cloud says the sign-in expired until you sign in again.
- **Several cloud printers stay connected together.** Each cloud printer now connects to Anycubic's server under its own name. Before, they shared one, and the server dropped one printer each time another connected.
- **Turning Anycubic Cloud off or signing out ends the cloud printers' connections.** Before, they kept running in the background.
- **A slow or failed answer from Anycubic Cloud no longer drops a cloud printer.** A timeout or a server error keeps the live connection, and the next status read tries again. The connection still ends when the session has expired or the printer is offline.
- **The Printers tab says why a printer is offline.** An offline card now shows the reason, for example that the printer doesn't answer, is no longer on your Anycubic account, or that Anycubic Cloud is off.

## [0.29.1] - 2026-12-08

### Fixed

- **Anycubic Cloud keeps working after the account signs in somewhere else.** Signing in to Anycubic Slicer Next, the phone app or another OrcaSlicer ends Kobra Control's cloud session, and every cloud call then failed with code 10001 ("Login information has expired") until you signed out and in again. Kobra Control now makes a new session from your saved sign-in and repeats the call, for the printer list, status, files, prints and the camera alike. Calls that fail at the same moment share one renewal.
- **Settings say when the cloud sign-in has really expired.** When the saved sign-in can't make a new session either, Settings > Anycubic Cloud now says "Sign-in expired" and shows the sign-in buttons, instead of "Signed in" while every call fails. The printer list says it couldn't be read instead of "Loading the printers…" forever, and the offline message's settings button opens Anycubic Cloud for a cloud printer.

## [0.29.0] - 2026-12-08

### Added

- **Experimental: an RFID tag picks its Spoolman spool.** Under Settings > Spoolman, name a spool extra field (for example `kobra_tag`). When an ACE slot reads an RFID tag, the spool whose field holds the tag's SKU is linked to that slot, before any colour match. Only a newly read tag does this: a spool you link by hand stays linked while the same tag is in the slot, and empty spools are skipped. After you link a spool by hand to a slot with a tag no spool has yet, a notification offers **Remember**, which saves the tag on that spool (and adds the field to Spoolman if it is missing). The printer reports only the SKU of tags written in Anycubic's format, not the tag's UID or other formats, so give each tag you write its own SKU. Not tried on a printer yet.
- **Set the chamber temperature on a Kobra S1 Max (experimental).** The Controls widget now has a chamber row next to the nozzle and bed ones, shown once the printer reports its chamber temperature. It works like them: it asks before heating, Turn off sends 0, and targets above 65 °C (Anycubic's limit for the S1 Max) are refused. It sends the same message as Anycubic Slicer Next but hasn't been tried on a real printer yet; please report whether it works on yours. Over Anycubic Cloud it stays off with the other heaters until confirmed, and it isn't available through Rinkhals.

### Fixed

- **The Printers tab keeps reaching a printer that has no saved address after you pick another one.** Such a printer is found on your network while it is the one in use. Its card now keeps the address it was found at until OrcaSlicer closes, instead of saying "no address saved" as soon as you switch away. The address is still never saved, so a printer whose address changes is found again next time.
- The privacy section of the README now says that with Anycubic Cloud on, files and commands go to Anycubic for each of your cloud printers, not only one.

## [0.28.0] - 2026-12-08

### Added

- **The setup guide asks how to reach the printer: the local network (LAN mode) or Anycubic Cloud.** For the cloud it turns Anycubic Cloud on, signs in with Anycubic Slicer Next's sign-in (or a pasted token) and lists your account's printers next to the ones on your network. The guide opens once more for everyone.
- **Camera for Anycubic Cloud printers.** A cloud printer's Dashboard now has the same camera card as a LAN one: Turn on asks Anycubic Cloud for a camera session and plays the printer's live video in the page, as Anycubic Slicer Next does, with no Anycubic software needed. It uses the Agora Web SDK (MIT), shipped with the plugin and loaded only the first time a cloud camera is turned on. The video stops when you turn it off or leave the tab. Printers whose cloud camera uses another service say so, and Linux isn't supported (as in Anycubic Slicer Next). Settings > Diagnostics shows whether the page supports WebRTC.
- **A Printers tab shows every saved printer at once.** With two or more saved printers, LAN and Anycubic Cloud alike, a Printers tab lists each one with its state, the file it prints, progress and time left, nozzle and bed temperatures and a picture. A bar counts printers by state, the ones that need a look come first, and from five printers on the cards get smaller. Pause, Resume and Stop work on each card and ask first as on the Dashboard; Open makes a printer the one in use and shows its Dashboard. A LAN printer's picture is one camera frame every few seconds (ffmpeg, two printers at a time). A cloud printer shows its job's picture when Anycubic Cloud has one, and Live opens its camera on the Dashboard. The printers are only asked while the tab is open; LAN printers opened for it are let go when you leave it.

### Changed

- **Cloud printers are saved printers, like the LAN ones.** Signing in adds your Anycubic account's printers to Settings > Printers by themselves, each once, so the printer select in the top bar switches between LAN and cloud printers alike. The Anycubic Cloud settings keep the sign-in and list the account's printers with Use and Add. A cloud printer chosen in an earlier version becomes a saved printer with the same name once its LAN address is set (in Settings or the printer preset); until then it keeps working as before. An address only found on the network is never saved, so a printer whose address changes is still found.
- **A cloud printer shows the same Dashboard as a LAN one.** The moves widget, Rename, Print Assist and the print options on Files stay on screen over Anycubic Cloud, greyed out with the reason, instead of disappearing.

## [0.27.1] - 2026-12-07

### Changed

- **Controls that heat the printer and haven't been confirmed on a real printer are off until they are.** Over Anycubic Cloud, that's the nozzle and bed temperatures, the fan and the speed mode during a print, and ACE drying. Through Rinkhals, it's the nozzle and bed temperatures and ACE drying; moves, the fan, the light, files, pause, resume, stop and ACE loading and unloading still work there. The page greys these controls out and says why, and the plugin refuses them without sending anything.
- **The light over Anycubic Cloud is marked experimental.** A note under its On and Off buttons says that if the light doesn't change, your printer doesn't support it over the cloud yet.

## [0.27.0] - 2026-12-07

### Added

- **More of the printer works over Anycubic Cloud.** The Files tab lists, prints and deletes the files on the printer itself and on its USB stick, next to your cloud files. During a print you can change the nozzle and bed temperatures, the fan and the speed mode. The light has On and Off buttons; the cloud doesn't report whether it is on, so the page doesn't claim it. Moves, heating while idle and the camera still need LAN mode, and the cloud banner says so.
- **A Kobra 3, S1 or S1 Max running Rinkhals works without Anycubic's LAN mode.** When the LAN mode doesn't answer at the printer's address and Rinkhals' Moonraker does, Kobra Control connects through Moonraker by itself and the Dashboard header says Rinkhals. Status, temperatures, moves, the light, the camera, files, uploads, pause, resume, stop, ACE loading and unloading and drying work with the same checks as on the LAN. Starting a print needs LAN mode on the printer, and the Dashboard and Files say so.

## [0.26.0] - 2026-12-07

### Added

- **The ACE works over Anycubic Cloud.** Loading and unloading filament, editing a slot's material and colour, auto-feed and drying now go through the cloud, with the same checks as on the LAN: loading waits until the printer is idle or paused, drying also runs during a print. Temperatures, moves, the light and the camera still need LAN mode, and the cloud banner says so.
- **Settings > Requirements names every other installed copy of Kobra Control, with where it is and its version.** OrcaSlicer runs only one copy, maybe an old one; the row says how to keep just one. The README FAQ explains it too.
- **Save diagnostics also says whether the printer gave an upload address and a camera**, the last details `scripts/probe.py` reported that the report lacked, so nobody needs Python for them.

### Fixed

- **Over Anycubic Cloud, a slot's remaining filament shows as unknown.** The cloud doesn't report it, and the slots read 0 % with a Low warning. The spool is now drawn full in the slot's colour with the unknown badge.
- **Kobra Control's log lines now reach OrcaSlicer's log file** (`log/python_*.log` in OrcaSlicer's data folder). They went to the console, which OrcaSlicer doesn't keep, so there was nothing to find on Windows.
- **Save diagnostics hides more secrets.** Values named like `api_key`, `access_token`, `refresh_token`, `client_secret` or `apiKey`, and `Bearer` tokens, are now hidden too.
- **`scripts/probe.py` writes its report to `probe-output.txt` next to itself** (`--out` picks another file), so no `> out.txt` is needed, which didn't work in PowerShell. Run on its own, without the rest of the repository, it says so instead of failing with an import error.
- **The docs point to Save diagnostics instead of a log folder**, link the raw `probe.py`, and warn that a copy saved from GitHub's page is HTML and can't run.

## [0.25.5] - 2026-12-07

### Fixed

- **Sync to project sets every slot's colour even when OrcaSlicer refuses the tool call for it.** The colours now go through the slot colour setting instead. Shared Orca UI foundation 5.22.5, which also brings fixes to filament matching, the setup guide and the Device tab page.
- **A request from the page in the Device tab that fails is reported as failed.** Before, it was answered as if it had worked.
- **Anycubic Cloud uploads go only to Anycubic's storage.** An upload address pointing anywhere else is refused before any of the file is sent.
- **A jog with an impossible distance is refused.** An infinite distance was turned into a full-length move.
- **Turning on Anycubic Cloud no longer freezes OrcaSlicer while it looks up the cloud addresses.** OrcaSlicer still asks you about each one.
- **IPv6 printer addresses and cloud printers are asked for correctly when OrcaSlicer loads.** Before, an IPv6 address was asked for in a form OrcaSlicer couldn't use, and a cloud printer was asked for as if it were on your network.
- **An Anycubic Cloud printer that drops its session right after connecting is no longer shown as connected**, and its session is closed when the first status read fails.
- **Slot cards show clean preset names, also in their tooltip.** Two presets with the same name are told apart by their printer, or by "(Spooler)", instead of showing OrcaSlicer's internal name.
- **The Stock tab scrolls as one page.** The spool list scrolled inside a page that scrolled too.
- **Turning the upload bridge off while it was restarting no longer leaves it running.**

## [0.25.4] - 2026-12-07

### Fixed

- **The setup guide asks OrcaSlicer about your printer's address before it uses it.** The printer you picked or typed in the guide could be refused network access until OrcaSlicer was restarted.
- **A printer address typed in Settings is allowed as soon as you save it.** Before, a new address could be refused until OrcaSlicer was restarted.
- **Spooler's stock messages are in your language.** The Stock tab showed Spooler's state and the reason for a missing stock list in English.
- **The print setup's "colour differs" note matches Kobra Control's own colour check.** The window used a different colour measure from the one Kobra Control has used since 0.25.0, so the two could disagree.
- **Linking a spool no longer undoes another link made at the same moment.** When Spoolman refused one link, a link made to another slot meanwhile was lost too.
- **The ffmpeg field is locked in the Device tab**, like the other settings only Kobra Control's own tab can change. Editing it there only led to a refused save.
- **The setup guide opens by itself right after a new install again.** On a first install, Kobra Control couldn't find its storage folder while loading, so the guide didn't open and Spooler couldn't see it until a restart.

## [0.25.3] - 2026-12-06

### Fixed

- **Colour matching treats an unreadable colour as unknown.** A colour value that can't be measured is now never counted as close to another colour. Shared Orca UI foundation 5.22.3.

## [0.25.2] - 2026-12-06

### Fixed

- **On OrcaSlicer 2.6, the Device tab recognises your printer from the first moment.** If OrcaSlicer's Anycubic profile couldn't be read, the printer could first be announced under the old model name and show as Unknown until the next update. Kobra Control now reads OrcaSlicer's version as soon as it loads.
- **The setup guide can search for printers again after a search fails.** Shared Orca UI foundation 5.22.2.

## [0.25.1] - 2026-12-06

### Fixed

- **A slot that changes colour gets the matching Spoolman spool again.** Since 0.25.0, a slot that went from blue to red PLA could stay linked to the blue spool even when a red one was in Spoolman. The check for "this spool still matches" was left on the old colour scale.
- **Two OrcaSlicer windows no longer erase each other's spool holder materials.** On a Kobra 3, S1 or 4 without an ACE, the material set for one printer's holder could disappear when another window saved one for a different printer. Each save now adds to what is already saved, and each window shows the other's changes.
- **The printer's model name is only used to look up OrcaSlicer's own Anycubic profiles.** A printer reporting an unusual model name could make Kobra Control read a file outside the profile folder.

## [0.25.0] - 2026-12-05

### Changed

- **Colour matching works more like your eyes do, so some automatic choices change.** Kobra Control now compares colours with CIEDE2000, a measure of how different two colours look to people, instead of a plain RGB distance. This changes:
  - **The print setup's automatic slot choice.** When several slots hold the same material, a different colour may now be picked as the nearest. The material still always comes first.
  - **The "colour differs" note in the print setup.** It now shows for some pairs that look clearly different but were close in RGB (two distinct blues), and no longer shows for some that look alike (gold and honey, light and mid grey).
  - **Which Spoolman spool is linked to a slot automatically, and which of Spooler's filament presets is used for a spool.** Some near colours now match that didn't, and some distant colours no longer match.

  Shared Orca UI foundation 5.22.1. Nothing to set; a choice you made yourself is kept.

## [0.24.4] - 2026-12-05

### Fixed

- **Your Anycubic printer is recognised on OrcaSlicer 2.6.** OrcaSlicer's main branch renamed its printer model ids (the Kobra X's `Anycubic Kobra X` is now `anycubic-anycubic-kobra-x`), so the Device tab would have shown the printer as Unknown. Kobra Control now reads the id from the Anycubic profile OrcaSlicer loaded (then the bundled one, then by OrcaSlicer's version), so OrcaSlicer 2.5 and 2.6 both work with nothing to set. A Kobra 4, which has no OrcaSlicer profile, is announced as before.

## [0.24.3] - 2026-12-05

### Fixed

- **Setting the spool holder's material works on printers without an ACE that keep none themselves** (reported on a Kobra 4). Kobra Control asked the printer to store it, and the printer refused: "The printer refused the last slot change". Kobra Control now keeps the material and colour you choose for that printer's spool holder itself, also after a restart, and uses them on the slot card, in OrcaSlicer's Device tab, for print mapping and for Sync to project.
- The "refused the last slot change" alert no longer appears when no slot was changed. A printer without filament boxes could raise it on every status check.

### Added

- **Settings > General > Diagnostics: Add raw printer reports.** Off by default. While it's on, Save diagnostics also includes the printer's own messages about its slots and Print Assist, which helps add support for a printer Kobra Control hasn't been tried on. Passwords, serial numbers and addresses in them are hidden like the rest of the report.

## [0.24.2] - 2026-12-04

### Fixed

- **Your printers and the upload bridge are asked for again when OrcaSlicer starts.** OrcaSlicer 2.5.3 doesn't tell a plugin where its folder is while it loads, so Kobra Control read none of its saved settings then: OrcaSlicer wasn't asked for network access to your saved printers or, with the upload bridge on, to 127.0.0.1, and the bridge could fail to start. Kobra Control now finds its folder itself at load.

## [0.24.1] - 2026-12-04

### Fixed

- **The setup guide's Spools step no longer says Spooler isn't installed** and no longer makes OrcaSlicer report that it blocked Kobra Control. The guide read OrcaSlicer's plugin install records, which OrcaSlicer doesn't let plugins read; it now only looks at what is running, and a Spooler that isn't running here shows as "Not running here" with its Orca Cloud page. A Spooler that ran in an earlier OrcaSlicer session no longer looks like it runs in another window. Shared Orca UI foundation 5.21.5.
- The setup guide follows the system's light or dark theme.

## [0.24.0] - 2026-12-04

### Added

- **A setup guide.** Right after a new install (and only then: nothing changes for people who already use Kobra Control), a short guide opens in a window of its own: find your printer on the local network or type its address, check the connection, turn on Print and Send from OrcaSlicer, and see whether Spooler is there for your Spoolman spools. Open it again any time from Plugins > Run > **Set up Kobra Control** or Settings > General > **Setup guide**. In every language.
- **Works with the other plugins.** Kobra Control now tells the other bloodf plugins in the same OrcaSlicer (Spooler, U1 Control) which printers it holds on the local network, through the shared plugin mesh (Orca UI foundation 5.20 and 5.21). The presence file older Spooler versions read stays as it was; with two OrcaSlicer windows only one writes it.

### Changed

- The wheel's size cap goes from 775,000 to 791,000 bytes, to make room for the shared start wizard that comes next.


## [0.23.14] - 2026-12-04

### Fixed

- **PA6-CF and PA12-CF spools are reported as their own presets.** A nylon-CF spool showed no preset on its slot card; it now gets its own PA6-CF or PA12-CF preset, never plain PA or the other nylon. A preset without the spool's filler (CF, GF) ranks below one with it. Shared Orca UI foundation 5.19.9.

## [0.23.13] - 2026-12-04

### Fixed

- **Opening a second OrcaSlicer window no longer interrupts the first one's Spoolman booking.** It took the first window's booking in progress for one left by a crash, listed it to check and dropped it. Each window now marks itself as alive, so only a closed or crashed window's bookings are recovered.
- **Nothing is booked in Spoolman unless it was saved first.** If the print ledger couldn't be saved (another window busy with it, a full disk), or another window had already taken the print, the booking now waits instead of going ahead; a failed save is said once.
- **Upload only goes to the printer chosen in Kobra print setup**, not whichever printer is selected when OrcaSlicer's upload arrives.
- **A settings file that can't be read for a moment is no longer set aside** (with your settings reset); only a damaged one is, and never while the plugin is starting up, before OrcaSlicer has granted its permissions.
- Print setup choices nobody took are removed after 15 minutes.
- The page in OrcaSlicer's Device tab no longer receives the upload bridge's API key when the Kobra Control tab's settings are refreshed.

## [0.23.12] - 2026-12-04

### Fixed

- **A PET-CF spool is reported as a PET-CF preset again**, not plain PETG. 0.23.10's shared filament matching took any PETG-family preset for PET-CF; a carbon-fibre (or glass-fibre) spool now gets a preset of its own filler first, and only falls back to the family's Generic preset when there is none. Shared Orca UI foundation 5.19.8.

## [0.23.11] - 2026-12-04

### Added

- **Send a file while the printer prints, start it later.** When the printer is busy, Kobra print setup offers **Upload only**: OrcaSlicer's upload then stores the file on the printer without printing it, even with Upload and Print, and you start it from **Files** when the current print ends. OrcaSlicer's Send (printer agent) and the bridge's Upload already stored files during a print. Printing while the printer is busy is still refused, and the file being printed is never overwritten.

## [0.23.10] - 2026-12-04

### Fixed

- **Two OrcaSlicer windows never save over each other.** When another window holds a shared file (settings, the print ledger, the upload bridge key) for more than a few seconds, the save now fails and says so ("another OrcaSlicer window is saving …; try again") instead of writing without the lock and maybe losing what the other window saved.
- **A print sent from two OrcaSlicer windows is booked in Spoolman once.**
- **Prints over Anycubic Cloud are booked in Spoolman.** The cloud only says busy or free: a print that goes free at 95 % or more is booked; one that goes free earlier is listed under the prints to check, with a note.
- **A Kobra 3 no longer gets a preset made for a Kobra 3 Max** from Spooler (only a nozzle size may follow the printer's name).
- **An https camera stream plays** (through ffmpeg) instead of retrying "no stream" forever.
- A connection error right after the printer accepted the session no longer leaves that session open (a one-app printer stays free), and a session dropped at the last moment of connecting no longer shows as connected.

### Changed

- Shared Orca UI foundation 5.19.7: material matching no longer takes PE for PETG, and "PLA Matte" finds its own preset first.

## [0.23.9] - 2026-12-04

### Fixed

- **The Device tab no longer stops the Kobra Control tab's camera.** Each page now holds its own status and camera lease: hiding one (switching away from OrcaSlicer's Device tab, say) no longer pauses the statuses or turns off the camera in the other.
- **Printing from a second OrcaSlicer window keeps its print setup.** With two windows open only one runs the upload bridge; the slots and options chosen in the other window's Kobra print setup were dropped when its upload arrived. The choice is now handed over through the plugin's storage folder.
- **Anycubic Cloud: a reconnect between the upload and the start no longer loses the file.** The uploaded file's cloud id is kept across reconnects.
- **An upload bridge key file saved with a BOM, or with something else in it, no longer locks the bridge.** A BOM is dropped and the key kept; anything that is not a key gets a new key.
- "nan" or "inf" is refused as a fan speed, temperature or drying setting (it was taken as the maximum).
- A cloud printer address that isn't a number ("cloud:abc") names no printer instead of failing.
- The page in OrcaSlicer's Device tab no longer receives the upload bridge's API key (it never needs it).

## [0.23.8] - 2026-12-04

### Changed

- Shared Orca UI foundation 5.19.5: filament matching saves made from two OrcaSlicer windows no longer overwrite each other.

### Fixed

- **Two OrcaSlicer windows no longer overwrite each other's settings.** A change made in one window (a printer added, Spoolman's address) was lost when the other window saved anything. Each save now starts from the file as it is, under a lock both windows share.
- **A damaged or empty settings file no longer loses your printers.** Kobra Control keeps the last good copy (settings.json.bak) and uses it, sets the damaged file aside and notes it in the log.
- **Two windows starting together share one upload-bridge key**, so neither rejects the key the other wrote into the printer preset.
- **Two windows no longer drop each other's print records** in the print ledger or in the print list Spooler reads, and a finished print is booked in Spoolman once, not once per window.
- **A damaged sliced file is refused instead of printed.** A .3mf that was cut short (a full disk, an interrupted copy) was sent to the printer as G-code and started. Kobra Control now says the file is damaged and sends nothing.
- **A damaged saved certificate no longer blocks the connection.** A saved client certificate with a byte-order mark or other non-ASCII bytes stopped every connection attempt with "unexpected answer from the printer". The bundled certificate is used instead, as for a missing one.
- **A missing certificate on a one-client printer (Kobra S1 and others) is reported as a missing certificate**, not as "another app holds the printer", and retrying doesn't stop.
- **Retry while connected no longer removes the wait after the next drop.** Pressing Retry or saving a certificate while the printer was connected made the next disconnect reconnect at once, without the usual pause.
- **A printer whose network answer has no identity is used again after a restart**, instead of being reported as "a different Anycubic printer" at its own address.
- **Settings names the source of a printer you chose from a search** ("the printer you chose"), instead of showing a raw message key.
- **Find sign-in no longer stops on an odd token** in Anycubic Slicer Next's files; it skips it and keeps looking.
- **Spoolman accepts an IPv6 address without http://**, such as `[fd00::5]:7912`.
- **The Device tab's tray presets keep refreshing after the computer's clock is set back.**
- **A print sent while another print's filament use is being booked in Spoolman is always saved** in the print ledger.
- **ACE units reported without an id keep their own slots** instead of being merged into one.

## [0.23.7] - 2026-12-04

### Fixed

- **The dashboard shows your printer, not always a Kobra X.** The picture in the status card was the Kobra X photo for every model. A Kobra 3, 3 V2, 3 Max or 4 (and the Kobra 2 series) now gets a drawing of a bed-slinger printer, a Kobra S1 or S1 Max an enclosed printer, each with its four slot colours and its model name, over the LAN and Anycubic Cloud alike. A model Kobra Control doesn't know gets a neutral printer. The Kobra X keeps its photo. Reported on Orca Cloud on a Kobra 3 Max.

### Changed

- **Over Anycubic Cloud the Camera card stays and says why there is no picture:** the camera works only in LAN mode, and how to turn it on. Anycubic's cloud camera is a video call through Anycubic's own servers, which a plugin can't join.

## [0.23.6] - 2026-12-04

### Fixed

- **TPU on the spool holder can be sent from OrcaSlicer's Print dialog.** With printer agents on, OrcaSlicer refused TPU in any of the printer's slots ("TPU is not supported by AMS.") and greyed out Send, because it treats every slot as an AMS slot. A TPU spool on the spool holder (the print head's own feeder) is now shown to OrcaSlicer as its external spool: pick **Ext** for the TPU filament in the Print dialog and the print uses that holder slot. TPU in an ACE is still refused there. Without printer agents (Kobra print setup), TPU was never refused. Reported in #132.
- **Activating the plugin no longer depends on the temp folder.** Kobra Control looked up the temp folder while it was being activated, before OrcaSlicer had granted it any access; on a fresh start that lookup tries to write a file, which OrcaSlicer refuses, and activation could fail. The temp folder is now read from the environment.

## [0.23.5] - 2026-12-04

### Fixed

- **Some G-code sizes were refused as "malformed upload".** When the end of the upload fell on a particular byte inside the bridge's read buffer (about one size in 65,536), the upload bridge refused it. Every size goes through now.
- **Restarting the upload bridge no longer breaks an upload in progress.** Changing its port or switching it off and on deleted the temp file of an upload that was still arriving; only leftovers older than an hour are removed now.
- **A key file that can't be read for a moment no longer locks OrcaSlicer out.** The bridge answers "try again" without counting it as a wrong key, and keeps the key file instead of making a new key (only a missing file makes one). The Device tab page does the same (shared Orca UI foundation 5.19.3).
- **An upload bridge you turned off stays off.** When the selected preset already sends to the bridge, Kobra Control no longer turns the bridge back on in the next session.
- **A key that can't be saved is no longer reported as "port could not be opened".**
- Settings no longer risk an error when the bridge stops while its state is being shown.

## [0.23.4] - 2026-12-04

### Fixed

- **Uploads can no longer be locked out by requests without a key.** A printer agent that polls the printer preset's address without a key (OrcaSlicer's Moonraker agent asks for `/server/info`, with printer agents off too) counted as wrong keys: after 5 polls the upload bridge refused everything for a minute, OrcaSlicer's own upload included, and polls kept it locked. A request without a key is now refused without counting, a path the bridge doesn't serve gets "not found" before the key check, and only a key that is present and wrong counts.
- **The lockout says why.** After 5 wrong keys the bridge answers "locked for a minute after several wrong API keys; check the key in the printer preset, then try again", in every language.
- **A printer preset on the upload bridge no longer keeps a Printer Agent.** When such a preset is selected, Kobra Control clears its Printer Agent field (save the preset to keep it), so OrcaSlicer runs no agent against the bridge.

## [0.23.3] - 2026-12-03

### Fixed

- **Turning on the camera no longer asks a permission question with no target.** When the camera ran through ffmpeg, OrcaSlicer showed an "open" prompt that named nothing, and answering No broke the camera. Kobra Control now reads ffmpeg's output without opening anything, so only the ffmpeg prompt itself is left (the full command, as before).

## [0.23.2] - 2026-12-03

### Changed

- **OrcaSlicer's printer agents: optional, and best left off.** The setup steps, README and plugin description no longer tell you to turn on "Use printer agents" or set Printer Agent to kobracontrol. With it off, select your Kobra printer preset and save the printer and process presets Kobra Control fills in: Print and Send open Kobra print setup, and the Device tab shows the Kobra Control page. Turn printer agents on only if you want OrcaSlicer's own Print dialog and Device tab instead.

## [0.23.1] - 2026-12-03

### Fixed

- **No more "This printer preset uses the … printer agent" toast for other printers.** It showed for a Snapmaker U1 preset, and with OrcaSlicer's printer agents off, where the preset's Printer Agent is not used at all and the advice to set it was wrong. It now shows only for a Kobra printer preset that uses another printer agent while OrcaSlicer's printer agents are on.

## [0.23.0] - 2026-12-03

### Added

- **OrcaSlicer's Device tab shows Kobra Control.** With printer agents off, the Device tab opens the printer preset's address, which is the upload bridge: it now answers with the whole Kobra Control page (Dashboard, camera, Stock, Files, Settings) instead of "not found". Sync to project, OrcaSlicer's permission dialogs (Allow) and the upload bridge's own settings stay in the Kobra Control tab and say so. The page only answers itself: other sites and other host names are refused, and messages need the bridge's API key, which OrcaSlicer adds by itself.

### Changed

- The upload bridge serves several connections at once (at most 8, one upload at a time), so the Device tab's page never holds up an upload.

## [0.22.2] - 2026-12-03

### Fixed

- **A Kobra 3, Kobra S1 or other model without an ACE no longer gets code 11503.** Only the Kobra X has a filament hub in its head. When another model without an ACE reports its spool holder as a slot, prints from OrcaSlicer, the print setup and the Files tab now start with no filament hub mapping, as Anycubic's own apps send, instead of being refused with "filament hub not exist". Reported on Orca Cloud on a Kobra S1 Max.
- **A printer that leaves its model code out is no longer taken for a Kobra X.** The model is read from the printer's other answers (its `/info` model code, else its model name) first, so a Kobra 3 Max is not announced to OrcaSlicer as a Kobra X, which made OrcaSlicer refuse its print settings. Reported on Orca Cloud.
- **No more repeated "Spoolman usage ... waits for a retry: no address set" notices.** A finished print with no Spoolman address, saved with it or set since, is no longer kept for a retry every minute; with Spoolman set up but unreachable, the notice shows once per print, and the print is still booked when Spoolman answers. Reported on Orca Cloud.

### Changed

- **Sync to project says what is left, not what failed.** On OrcaSlicer 2.5 the note after a sync read like an error. It now reads "Only the colours are left to you: click each filament's colour to match, as this OrcaSlicer doesn't let plugins set colours." (shared Orca UI foundation 5.18.3, all languages). Reported on Orca Cloud.

## [0.22.1] - 2026-12-03

### Changed

- Vue 3.5.47. The page tests and screenshots use the shared Chrome launcher from ui-foundation 5.18.1.

## [0.22.0] - 2026-12-02

### Added

- **Print and Send without OrcaSlicer's printer agent mode.** "Use printer agents instead of print hosts" is no longer needed. Press Print: Kobra Control's print setup window opens (slots, options, printer), and Upload and Print starts the print at once with that choice, checks the printer again right before the start and books the filament in Spoolman. Cancel sends nothing; Export G-code is never touched. It runs as the new **Kobra print setup** slicing pipeline step.
- **Set up by itself.** Selecting a Kobra printer preset with no printer address turns on the upload bridge, points the preset at it (OctoPrint, 127.0.0.1) and adds Kobra print setup to the process preset; save both presets to keep it. A preset that sends somewhere else, or uses a printer agent, is left alone.
- **Sync to project** on the Filament card, and Plugins > Run > **Sync Kobra slots to project filaments**: the project's filaments follow every loaded ACE and spool holder slot, in print order, with the preset each slot card shows. Empty slots are skipped and project filaments are never deleted. On OrcaSlicer 2.5 the colours and the number of filaments are set by hand (the message says when); an OrcaSlicer with plugin tools sets them too.

### Changed

- OrcaSlicer's printer agents are optional everywhere: Requirements, the Dashboard hint and the docs no longer ask to turn them on. They still give OrcaSlicer's own Print dialog and Device tab.
- Page tests run 2 at a time by default.

## [0.21.1] - 2026-12-02

### Fixed

- **The page is back inside its size budget.** 0.21.0 shipped a page 5 kB over Kobra Control's own limit (90% of what OrcaSlicer's Windows view takes). The translations now ship packed in the English key order, so the page is about 83 kB smaller.
- **Two Anycubic Cloud printers can each be renamed** in Settings > Printers without "Another printer has this address".
- Files tab: the file browser takes the window's height under the page; in a narrow window it grows with its content and the page is the only scroll.
- Search and address fields no longer get spelling correction or auto-capitals.

### Changed

- Shared Orca UI foundation 5.17.2.

## [0.21.0] - 2026-12-02

### Fixed

- **Sync from AMS picks the right filament.** OrcaSlicer's "Synchronize AMS Filament Information" now gets each slot's real material and the preset the slot card shows (the linked Spoolman spool's material and preset, a preset picked with Change, Spooler's, else Generic of that material). Before, every slot of an ACE without tagged spools came over as Generic PLA, only the colours were right.
- **All ACE slots in the sync, not one.** Until the printer has reported its ACE the Device tab gets no filament list instead of a single spool-holder slot, so a sync right after connecting no longer sees one colour where four spools are loaded. A printer without any ACE still shows its one spool.
- **One scroll on the Files tab.** The file browser fills the window under the header and any banner; the page no longer scrolls together with the file details pane. The screenshot harness now fails on a scroll inside a scroll.
- The printer select lists each printer's address under its name.
- **Settings > Printers edits the address, not only the name.** Edit changes a saved printer's name and address (a cloud printer keeps its cloud link); the printer in use moves to the new address at once. A name or address another printer has is said under the field.
- **Renaming a saved printer keeps its spools.** Its Spoolman links ("<name> S<n>") move to the new name, so the slots stay linked.
- **No Spoolman numbers on the page.** Slot cards, the Stock list, link messages and errors name the spool, never "#57".

### Changed

- Shared Orca UI foundation 5.17.1: Settings > Printers edits a printer's name and address (not only its name).

## [0.20.0] - 2026-12-02

### Added

- **Save diagnostics** (Settings > General): writes a text report to send with a bug report: the plugin, OrcaSlicer and system versions, the printer's model, firmware and connection, what the network search found at each address and why it was not used, and the latest log lines. Passwords, tokens, serial numbers and addresses are hidden. The page shows where it was saved and opens the folder. `scripts/probe.py --out FILE` writes its report to a file too.
- **Files over Anycubic Cloud** lists your Anycubic Cloud storage, prints a file from it and deletes from it.

### Fixed

- **A printer with LAN mode off is named as such.** A Kobra 3 or Kobra S1 in Anycubic Cloud mode answers the network search; Kobra Control now says it found the printer, that LAN mode is off and where to turn it on, instead of "no printer answered".
- **The ACE over Anycubic Cloud.** The ACE units (an ACE 2 Pro included) are read from the printer's cloud details, so the slots show instead of "Spool holder only"; a cloud print sends the slot mapping.
- **The Anycubic Slicer Next sign-in is found on Windows.** It is searched in all of Anycubic Slicer Next's folders (under AppData Roaming and Local on Windows), newest first, within size and time limits, not only in its log folder.
- **Over Anycubic Cloud the page offers only what works.** The Dashboard leaves out the temperature, fan, light and move controls, the camera, Rename, Print Assist and the ACE drying and auto-feed switches, shows the temperatures instead and says in one line what the cloud gives and how to get the rest. The experimental-model notice fits the cloud case.
- **OrcaSlicer's Send print job lists the printer.** A printer preset with the kobracontrol agent and no printer address made OrcaSlicer show "No available printers"; Kobra Control fills the address in (the cloud printer or the printer in use) and says so: save the preset to keep it.

### Changed

- **A smaller download.** The plugin file leaves out the source comments (line numbers kept) and is packed at the highest compression: about 758 kB instead of 777 kB, with Save diagnostics added.

## [0.19.1] - 2026-12-02

### Fixed

- **Upload-and-Print to two printers keeps both waiting prints.** Each saved printer has its own print waiting for Start; sending to one no longer drops the other's.
- **Spools follow filament changes on every connected printer.** A printer kept open for a print still running there links the closest Spoolman spool when its filament changes, under its own name, not only the printer shown in the tab.
- **Filament-use problems in plain words.** The unconfirmed-use banner, its list and the notices say why in a short sentence (Spoolman did not answer, no longer has that spool, refused the change) and name the spool, never its Spoolman number or the raw error. With several saved printers the banner names the printer.
- **Narrow windows.** The Spoolman banner no longer draws its Review button over the title; the Stock list and the filament-use list show each spool or print as a small card instead of cutting columns off to the side.
- The heater rows keep "Target 220 °C · at target" on one line beside the field.
- Print setup with several saved printers: the printer is picked in the Printer card, not in a second select by the buttons; the Plugin settings link is readable in dark mode.
- The spool picker and Change's preset list follow the page when it scrolls or the window is resized while they are open.
- Settings on a narrow window reads as a menu of pages instead of a highlighted item over an empty screen.
- README and Orca Cloud pictures re-rendered from the current page, the Portuguese ones included.

### Changed

- Shared Orca UI foundation 5.16.0: alerts use its one-line banner, "More options"-style sections use its disclosure, and the layout bar and Settings > Printers use its own texts in the page language.

## [0.19.0] - 2026-12-02

### Fixed

- **Saved printers no longer share each other's spools.** A printer no longer binds, books or moves spools linked to another saved printer through the model-name rule ("Anycubic Kobra X S<n>") when that is the other printer's name, and the automatic spool follower never takes a spool that sits on another saved printer. Saved printers get unique names ("Shop", "Shop 2") and an address or cloud printer is saved once.
- **Switching printers mid-print still books the print.** The old printer keeps its connection until its print ends, so the finish is seen, Spoolman is charged and ACE feeds are acknowledged; then it is closed. A print is booked under the printer it was sent to, with the Spoolman settings at the start, even when you switch during the upload.
- **A saved cloud printer while Anycubic Cloud is off** is no longer looked for on the network under its name: the tab says to turn the cloud on, the Device tab stays on its printer and Save does not fail. A saved printer with an address and a cloud id uses the address while the cloud is off.
- OrcaSlicer's Device tab follows a printer picked in Print setup as soon as OrcaSlicer is free, not at its next connect, and a pick of a printer that does not answer yet is saved once instead of on every refresh.
- Filament use notices name the printer when several are saved.

### Added

- Kobra Control's presence lists each saved printer's address and Spoolman link name (`locations`), so Spooler can tell several Kobras apart.

## [0.18.0] - 2026-12-02
### Fixed
- **The Prepare tab's printer sync keeps the Kobra Control preset.** The printer reports no nozzle, so OrcaSlicer read a 0.0 mm nozzle, found no preset for it and switched to a system preset without the kobracontrol agent; the Device tab then lost the printer. The status now carries the selected preset's nozzle diameter and the printer's model. Before the printer answers, the Device tab entry takes the preset's model instead of "Anycubic Kobra X", so a Kobra S1 is no longer offered a Kobra X preset.

### Changed
- Shared Orca UI foundation 5.15.3 (dependency update; no visible change on the page).

### Added

- **Verifiable release wheels.** Each release wheel now carries a GitHub build provenance attestation, so you can check that a downloaded `kobracontrol_any.whl` was built by this repository's release workflow: `gh attestation verify kobracontrol_any.whl -R bloodf/kobracontrol`.

## [0.17.3] - 2026-12-01
### Fixed

- **The smaller page changes nothing else.** 0.17.1's style compaction also rewrote a few characters of PrimeVue's own code; it now only compacts PrimeVue's styles, and the page built with it differs from one built without it only in spaces and line breaks. Shared UI 5.15.2.

## [0.17.2] - 2026-12-01
### Fixed

- **Icon-only buttons have their full height again.** 0.17.1's smaller page also turned the no-break space that gives an icon-only button its line into a plain space. Shared UI 5.15.1.

## [0.17.1] - 2026-12-01
### Changed

- **Settings > Printers and the printer selects use the shared Orca UI parts** (foundation 5.15.0), the same as U1 Control. **Rename** now edits the name in place (Enter saves, Escape cancels) instead of in a dialog; everything else works as before.
- **The page is about 12 kB smaller,** back under the size OrcaSlicer's Windows WebView still shows with room to spare: PrimeVue's built-in styles are stored without their indentation.

## [0.17.0] - 2026-12-01
### Added
- **Several printers.** Settings > Printers saves each Kobra you use (name and address, or an Anycubic Cloud printer), with rename, remove and quick adds from a network search or your cloud account. A select in the top bar and one next to **Start print** in the print setup pick the printer in use; the Dashboard, camera, slots, controls, Files, OrcaSlicer's Device tab, Print and Send follow it, and the pick is remembered. Switching closes the old printer's connection. With no printers saved, nothing changes: one printer, found by itself or set under Connection.

## [0.16.3] - 2026-12-01
### Fixed
- **A printer without an ACE prints again.** Since 0.14.0 the external spool of a printer with no ACE (a Kobra S1 Max) is a slot, and print/start mapped the print to it as if it were an ACE slot, so the printer refused with code 11503, "filament hub not exist". Prints from OrcaSlicer and from the Files tab now start with no filament hub mapping, as Anycubic's own apps send; the spool you picked for the external slot still tracks the filament used. Reported by @Crashtastic314159 (#89).

## [0.16.2] - 2026-12-01
### Changed
- **A linked slot's spool name opens the spool picker** (with a chevron after it); the line under it reads the material and the spool's number. Shared UI 5.14.4.

## [0.16.1] - 2026-12-01
### Changed
- **Edit layout sits in the Dashboard's page header,** beside the printer's name, instead of taking a row of its own over the cards. While you edit, the bar is over the cards as before.
- **Settings > Requirements** is one list with its one **Check again** under it.
- **A slot card's preset line** uses the shared one-line form: the preset's name is the button that opens the other choices.
- **The page holds the plugin's statuses with less traffic.** It renews its hold every 10 s instead of every 2 s, sends a change (camera, stock list, tab) at once, and lets go the moment the page is hidden instead of a few seconds later. Renewing the stock list no longer rewrites the file Spooler reads on every renewal.
- Shared UI 5.14.2 (lucide 1.84).

### Fixed
- The page tests no longer fail now and then with several workers: each page gets a window and storage of its own, so pages behind the newest no longer run at a few frames a second or clear each other's storage.


## [0.16.0] - 2026-11-28
### Fixed
- **A Kobra slot no longer picks a preset made for another printer.** With another printer selected in OrcaSlicer (a Snapmaker U1, say), the slot cards and the Device tab offered that printer's Spooler presets and called them "made for this printer". Presets are now judged against the connected Kobra's model: one listed for, or named after, another printer is left out, and the slot falls back to Spooler's preset for this printer or the Generic one.
- **Slots keep their rows in a narrow window.** Under about 1000 px the ACE's four slots fell to two rows and the spool holder's three left a hole, although there was room: a stray comment had switched off the rule that sizes them.
- **A long file name stays inside the print question.** It ran out of the dialog's right edge.
- **The Temperatures widget keeps a reading and its unit on one line** at its smallest size ("219.6 °C" no longer drops the unit under the number).

### Changed
- **Slot cards show the OrcaSlicer preset by a clean name.** "_local/spooler/3D Procer PLA Marrom terra @Anycubic Kobra X" reads "3D Procer PLA Marrom terra" (the full name is in the tooltip). The score, the reasons line and the source chip are gone; a match worth checking gets one small warning icon. **Change** and **Automatic** work as before.
- **The dashboard opens with the camera at the top right, above the fold,** then the controls, the moves and the printer's facts; the print and the filament are on the left. The camera card hugs its picture instead of stretching. Temperatures (the controls already show them) and the activity log are no longer in the default layout: add them with **Edit layout > Add widget**. A layout you arranged yourself is kept; an untouched default moves to the new one.
- **Fewer banners, and the page no longer jumps.** The "printer is printing" banner is gone from the Dashboard (the status card says it; a greyed control says why in its tooltip), commands no longer insert a "waiting for the printer" line (the button spins and the answer is a notification), and a print waiting to be booked in Spoolman is no longer announced. The Spooler suggestion has a **Get Spooler** button instead of a bare address. Notifications drop the "Kobra Control:" prefix.
- **Console is now Activity** and says what you asked ("Pause", "Feed ACE 1 · Slot 2"), not the plugin's command names; the plugin's own background reads are left out.
- **A slot card names its spool once.** A linked slot's line under the name ("PLA · #50") opens the spool picker; only an unlinked slot has a **Choose a Spoolman spool** button, and its line no longer repeats the material. What the printer reports reads "≈ 80 g left (8%)". The loaded slot's chip reads "Loaded". **Feed** and **Retract** are not drawn while the printer refuses them (a print), the pencil shows only where no Spoolman spool says the material and colour, and the preset is one line with its name and a chevron.
- **Linking a spool no longer asks first.** It links at once and the notification has **Undo**, on slot cards and in Stock. Print Assist switches flip at once too, with what each does under its name. What moves or heats the printer, starts a print or cannot be undone still asks, and every question's way back reads **Cancel**.
- **Drying starts from 50 °C for 4 hours,** so **Start drying** works at once; the time is in hours (0.5 to 24).
- **Controls:** a heater's **Turn off** shows only while it may be on; the light row no longer repeats "on/off" beside its switch.
- **Status card:** an error is the headline, not small print over "No print is running"; an idle printer says how to start a print, with **Open Files**; **Choose objects…** / **Close** read **Skip objects…** / **Hide objects**; an age under a minute is not written. **Rename** is on the Printer card, beside the printer's facts (the page header no longer repeats the firmware), and "Network address" is "MAC address".
- **Connecting is one line,** not six empty cards each saying so. Offline, the banner reads "Bench Kobra is offline" with the reason and the countdown, and the "Last known" chip is no longer repeated on every card.
- **No printer found has the address field in the card,** with **Connect** and **Search again**. A found printer's **Use this one** is the main button. The certificate card says what to do in two sentences.
- **Stock:** each row's button is **Link** and the bar says once which slot it fills; the list starts on the slot's own material; the header reads "10 spools · updated 31 s ago"; without Spooler the tab offers **Get Spooler** instead of a dead end.
- **Files:** time-lapses are listed by their print's name, not the printer's file name, and an empty one says so in place of its size; the "G-code" tag is gone (every file is one); the two "Nozzle" rows are "Temperatures" and "Nozzle size"; the print question no longer reads the options back; an empty list says how files get there.
- **Settings are five pages** (Connection, Printing, Spoolman, Upload bridge, General) instead of ten, with the certificate folded into Connection. A switch or a choice now saves at once; what you type waits for **Save settings**, which is only live while something is unsaved. **Requirements** is one list in one vocabulary (OK, Needs attention, Optional) with one **Check again**. The upload bridge shows its address, key and steps only once it is on.
- **Print setup window:** each filament reads "PLA → ACE 1 · Slot 1"; the plate's picture is small with the time and filament beside it, so the options no longer run under the buttons; the options are switches, as everywhere else; the job name has a label.
- The page stops asking the plugin for statuses while it is hidden.

## [0.15.2] - 2026-11-28
### Changed
- Shared UI 5.13.3; the PrimeVue override in the UI package is gone.

## [0.15.1] - 2026-11-28
### Changed
- Shared UI 5.13.2 with PrimeVue 5.0.6.

## [0.15.0] - 2026-11-28
### Changed
- **Choosing a slot's spool starts with its colour.** A slot card's spool line opens a swatch per colour on the shelf (with a count when several spools share it) instead of a list of every spool. A colour with one spool picks it; with several, a dialog lists them fullest first, with grams and a fill bar. Material chips (starting at the slot's material) replace the "Same material / Other materials" groups, the search still finds brand, name, material or `#id`, and **No spool** unlinks. Linking and unlinking still ask first, show at once and go back if Spoolman refuses. Nothing is drawn or built for the picker until it is opened: with 2000 spools, loading the spool list costs about 10 ms of page work instead of about 225 ms, and a status refresh about 6 ms instead of 11 ms. Shared UI foundation 5.13.0, PrimeVue 5.0.6.

### Removed
- **Open Filament Database in Kobra Control.** The Settings > Spoolman option, the proposals on slot cards' **Change** and installing them are gone; the Open Filament Database is now in Spooler's **Add spool** only. Kobra Control never contacts it and no longer asks OrcaSlicer for its address. Nothing to do after updating: a settings file with the old option still loads (it is ignored), presets installed from it earlier stay ordinary OrcaSlicer presets and a slot remembered on one keeps reporting it, and a slot remembered on an Open Filament Database entry Spooler installs falls back to the automatic preset.

## [0.14.1] - 2026-11-27
### Changed
- **Choosing a spool is instant.** The spool list is kept (in memory and in the plugin's storage), so a new tab or a restart shows the picker at once while Spoolman is read in the background, and it stays usable when Spoolman is slow or unreachable. Linking a spool shows on the slot right away and goes back if Spoolman refuses; it no longer re-reads the whole list, probes Spoolman before every write, or waits behind a Spoolman read or a feed on the plugin's command queue. The picker lists Spoolman's spools only (Kobra Control's own Spoolman address, else the one Spooler uses).

## [0.14.0] - 2026-11-26
### Added
- **Chamber temperature on the Kobra S1 Max.** The Controls and Temperatures widgets show the chamber's current temperature (and target, when set) once the printer reports it. Read only for now: setting the chamber target is not confirmed in any public protocol reference. Asked for in #90.

### Fixed
- **The external spool shows as a slot when no ACE is attached.** Printers without an ACE now list the external spool as a slot (#89).

## [0.13.2] - 2026-11-25
### Fixed
- **The spool picker no longer holds the page with a large Spoolman inventory.** With thousands of spools, opening a slot's spool list drew every spool, and every status refresh rebuilt each slot's list even while closed. The list now draws only the spools in view and is rebuilt only when the spools, the search or the slot's material change: 2000 spools open with a few dozen rows drawn instead of 2001. Shared UI foundation 5.12.0.

## [0.13.1] - 2026-11-25
### Fixed
- **The Kobra Control tab is no longer blank on Windows.** 0.13.0 remembers closed alerts in the tab's session storage, and some WebView2 setups deny the page its storage, so the page failed to start and showed nothing. Every use of the page's storage now goes through one guard: when storage is denied, closed alerts and the language choice are kept in memory for the open tab. Thanks to @jakubd73 for the report and for pinning down the cause (#91).

## [0.13.0] - 2026-11-25
### Added
- **Check everything.** Settings > Requirements has one button that checks every connection and permission Kobra Control depends on: the printer on the network, its login, the Anycubic certificate, OrcaSlicer's printer agents, Spoolman and Anycubic Cloud. Each shows as works, problem or not set up, and each problem says in plain words what to do. Where OrcaSlicer's permission is what is missing (the printer's address or Spoolman's), **Allow** shows OrcaSlicer's dialog right there and checks again, so there is no hunting through menus after an update. The printer is only asked for its status: nothing pauses, moves, heats or feeds. Asked for by Er_Nando_Blando.

### Changed
- **Smaller Dashboard alerts that stay closed.** Each alert is one line, with **Details** to read the rest, and closes with one click. A closed alert stays closed while its problem lasts, also when a status poll briefly clears it; a new or different problem shows again. "The printer is printing" stays closed for the session once closed, as its reasons change with the print's phases. Errors (printer unreachable, Spoolman bookings that failed) open with their full text and actions. Reported by Er_Nando_Blando.
## [0.12.4] - 2026-11-24
### Changed
- **Spooler reads the ACE slots from Kobra Control instead of connecting to the printer itself.** Kobra 3 and S1 printers accept one LAN connection at a time, so with both plugins on the same printer one of them kept losing it ("Can't reach the printer" in Spooler during prints). Kobra Control now lists the printers it is connected to, with their ACE and spool holder slots, in the presence file it already shares with Spooler; Spooler 0.33.4 and later shows those slots and leaves the printer to Kobra Control. Reported by @Er_Nando_Blando.

## [0.12.3] - 2026-11-24
### Fixed
- **Switching between two Anycubic printer presets switches printers.** With a printer connected, picking another preset still announced the first printer to OrcaSlicer, so the Device tab and Print stayed on it until OrcaSlicer restarted. The selected preset's own address now comes first. Reported by @antonyoatec (#82).
- **A preset's new address wins over the one remembered for it.** A preset saved as a copy while connected to one printer kept that printer even after its address was changed to another one. Kobra Control now remembers the preset's address together with the printer and stops using the old printer once the preset's address changes. Addresses remembered by older versions work as before. Reported by @antonyoatec (#82).
- **Stopping a print no longer shows "Stop print failed".** Some Kobra X firmware answers a stop that worked with code 10601 ("user initiated"); Kobra Control showed that as a refusal and kept the alert. It now counts as a stop, and the print shows as cancelled, not as an error. Reported by Er_Nando_Blando.
- **Spoolman is asked for once, when OrcaSlicer starts.** Kobra Control never asked OrcaSlicer for access to Spoolman (its own or the one Spooler uses), so booking filament use failed with "audit permission required". The Spoolman address in use is now remembered and requested with the printer's at the next start: restart OrcaSlicer once after updating and allow it. Reported by Er_Nando_Blando.
### Changed
- README: how to give a preset its printer's address when OrcaSlicer hides the print host button, and why to leave **Settings > Printer address** blank with more than one printer.

## [0.12.2] - 2026-11-23

### Fixed
- Opening a slot's preset choices no longer expands its card and dashboard row. The choices float above or below the preset line, stay inside the viewport, and scroll when needed.

### Added
- Stock inventory can be grouped by material, manufacturer or location, with collapsible groups, spool counts and remaining-weight totals. Search and spool linking work inside each group.

Version 0.12.1 was held before Orca Cloud publication. This release includes its fixes below. Reports of disappearing spools, unavailable printing and texture-plugin conflicts remain unresolved pending affected-session logs.

## [0.12.1] - 2026-11-23

### Fixed

- **All seven filament sources reach OrcaSlicer's sync with their own presets.** The Device tab's filament presets (Spooler's, from `profiles.json`) are read by the status thread itself instead of waiting for OrcaSlicer's UI thread, so a delayed or stale refresh no longer leaves slots on the Generic preset. A unit's slots are numbered by the index the printer reports for them, not by their place in the report, so a shuffled report keeps each spool, tray and print slot together.
- **The preset's Change button stays inside each filament card.** With four ACE columns or three holders the score and **Change** ran out of the narrow card; they now wrap inside it.
- **The spool picker's search is fuzzy.** Type part of a brand, a name or a material in any case, with or without accents, or just its letters in order ("pmat" finds "Polymaker Matte"). An id ("12" or "#12") finds only that spool, not #120.

## [0.12.0] - 2026-11-22

### Added

- **See and change the preset each slot reports.** Each slot card shows the OrcaSlicer preset the slot is reported as in OrcaSlicer's Device tab (the one its sync from AMS loads), with a score and the reasons (material, manufacturer, made for this printer), and marks it when another preset fits better. **Change** picks another preset for that material and remembers it for what the slot holds (its Spoolman spool, else its RFID tag or SKU, else its manufacturer and material); **Automatic** forgets it. A preset linked in Spoolman still comes first, then your pick, then Spooler's, then the Generic one. Picks are kept in `matches.json`, shared with Spooler and U1 Control when Spooler is installed.
- **Open Filament Database presets (off by default).** Turn on **Open Filament Database** in Settings > Spoolman and a slot card's **Change** list also offers the community presets from the [Open Filament Database](https://openfilamentdatabase.org) for the slot's manufacturer and material, marked "OFD, untuned". Picking one installs it: through Spooler when Spooler is installed and the slot has a Spoolman spool, otherwise into Kobra Control's own preset bundle (`kobracontrol_ofd`), never into your own presets. The slot then reports it, so OrcaSlicer's sync from AMS loads it instead of "Generic PLA". The list is read at most once a day and kept for offline use; while the option is off Kobra Control never contacts OFD.
- **Kobra prints in Spooler's history.** Each print Kobra Control books in Spoolman is also listed in `kobracontrol/prints.json` in OrcaSlicer's data folder (the last 200), so Spooler 0.33.0 and later show them in its print history and Stats tab. The filament use is still booked once, by Kobra Control.

### Changed

- Shared Orca UI foundation 5.10.0. Internal: the filament matching code is now shared with Spooler and U1 Control; presets are picked exactly as before.

## [0.11.0] - 2026-11-21

### Added

- **More Anycubic printers over the LAN (experimental).** Besides the Kobra X, Kobra Control now drives the Kobra 3, Kobra 3 V2, Kobra 3 Max, Kobra S1, Kobra S1 Max and Kobra 4, which use the same LAN mode. The printer says which model it is when Kobra Control logs in. Only the Kobra X has been tried with Kobra Control so far: the page marks the other models "experimental" and asks for testers. The list, the limits and their sources are in [docs/models.md](docs/models.md).
- **Temperature limits follow the model.** The highest nozzle and bed temperatures you can set, in the tab and in OrcaSlicer's Device tab, are the printer model's own (a Kobra 3 bed stops at 110 °C, a Kobra S1 Max nozzle at 350 °C). The plugin enforces them itself too.
- **An unknown model is read-only.** A printer that reports a model code Kobra Control has no profile for shows its status and files, but heating, moving, filament and printing stay off, with a notice that names the code. Pause, resume and stop still work.
- **"Another app holds the printer".** The Kobra 3 and Kobra S1 families accept one app at a time over the LAN. When one of them keeps refusing the login, Kobra Control now says that Anycubic Slicer Next, Home Assistant or Kobralink is probably connected and waits for **Retry** instead of trying again forever.
- Printer presets for all of these models are recognised: the address hint, the setup hints and the G-code preset checks work for a Kobra 3 or Kobra S1 preset as they do for a Kobra X one, and a file sliced for another model gets the usual warning.

- **Anycubic Cloud, opt-in (experimental).** For printers without a LAN mode (the Kobra 2 series) or kept on Anycubic's cloud: turn on Settings > Anycubic Cloud, sign in with the account Anycubic Slicer Next is signed in to (found in its logs) or a pasted token, and choose the printer. The tab and OrcaSlicer's Print then show its status and print, pause, resume and stop through Anycubic's servers. Before every order Kobra Control reads the printer and its job again and refuses when that order no longer fits. Over the cloud nothing heats, moves or feeds, and pause and resume ask first. The sign-in is kept in `cloud.json` in the plugin's storage folder, readable only by you, and never logged. This uses Anycubic's unofficial app interface: Anycubic can change or block it, and it may be against Anycubic's terms. The README and SECURITY.md say what goes where. Parts are ported from OrcaCubic and Bob-41's anycubic-plugin (both MIT; see NOTICE.md). It has not been tried on a real printer yet.

### Changed

- **A new default Dashboard layout.** On the left, the print, then the filament slots, then the console; on the right, the controls, then the temperatures over the printer's facts beside the camera over the moves. A Default layout you never arranged gets it; layouts you saved stay exactly as you saved them.
- The README and SECURITY.md no longer promise "no cloud": Kobra Control still talks only to your printer and Spoolman unless you turn Anycubic Cloud on.
- Texts say "the printer" or "an Anycubic printer" where they used to say "Kobra X". The printer agent is now called "Anycubic (kobracontrol)"; its id stays `kobracontrol`, so existing printer presets keep working. The script **Check Kobra X connection** is now **Check printer connection**.

## [0.10.2] - 2026-11-21

### Fixed

- **ACE slots no longer vanish a few seconds after they show.** Kobra Control asks the printer for its ACE every 5 seconds, and some firmware (seen on 1.1.5.1) sometimes answers without it; each such answer wiped the slots ("The printer reports no filament slots", "Print head only, no ACE connected"). An answer with no boxes now changes nothing, as in KX-Bridge and Kobralink.
- **A report about one box or one slot no longer hides the others.** A printer report that names only the ACE, only the spool holder or only one edited slot updated that much and dropped the rest, so the Filament widget could show one filament while the ACE held four. Each report now updates the boxes and slots it names and keeps the rest.

### Changed

- **Setting up the upload bridge is quicker.** The Dashboard's "The Kobra X doesn't speak OctoPrint" notice now also offers the other way out, keeping the OctoPrint physical printer and pointing it at Kobra Control, with a button to the upload bridge's settings. There the address (`127.0.0.1:8765`) has a **Copy** button next to the API key's.
- The README and the Orca Cloud listing say step by step where the plugin list (**Plugins**) is on each system and that **Activate** is the first column of the plugin list, and how to turn the plugin off or remove it. The Portuguese README gets the OctoPrint answer.

## [0.10.1] - 2026-11-21

### Changed

- Shared UI 5.6.2.

### Fixed

- **Send no longer overwrites the file being printed.** Sending a plate under the name of the file the printer is printing (or has paused) is refused and nothing is uploaded, as the upload bridge already did.
- **A jog no longer runs twice.** When another command held the queue and the page had already said a move's outcome is unknown, the late move still ran after the next one. A move that waited longer than the page does is now dropped, and nothing is sent.
- A temperature report that leaves out a target no longer shows that heater as off while it heats.
- A light report without a brightness, or a refused light command, no longer resets the light to off at 80 %.
- A finished feed reported without a slot number is no longer acknowledged as slot 1.
- An ACE slot reported with a negative number no longer stops OrcaSlicer's Device tab from updating.

## [0.10.0] - 2026-11-21

### Added

- **7 filament sources: the spool holder and the ACE.** When the printer reports its spool holder (the print head's own feeder, next to the ACE), its 3 positions show beside the ACE's 4 slots, grouped as **ACE 1** and **Spool holder** on the Filament widget, the Stock tab and the print setup. OrcaSlicer's Device tab and Print dialog get them as two units named the same way, the ACE first (A1-A4), the holder after it (B1-B3), and a print sends each filament to the right place on the printer: holder position n is print slot n, ACE slot n is print slot 4 + n. A slot's number (its Spoolman location "S<n>") is now the same as OrcaSlicer's tray and Spooler's: ACE 1-4, spool holder 5-7.
- **Your own dashboard.** **Edit layout** on the Dashboard: drag a widget to move it, drag its edges or corners to resize it (it snaps to the grid and keeps a sensible least size), remove it, or add one from the list of every widget: Status, Filament, Controls, Temperatures, Camera, Move, Printer, Console and a Files shortcut. Widgets with settings have a gear: the camera's picture shape, how many console lines show, which readings the Temperatures widget shows. The keyboard works too: arrow keys move a widget, Shift and the arrow keys resize it, Delete removes it. **Save layout** keeps it. Make named layouts, switch between them, rename, delete or reset one to the default. They are saved in Kobra Control's settings, so they come back after a restart. Each widget fits its content to its size: the camera keeps its shape, a taller console shows more lines, a small Temperatures widget is compact. The camera and the console can be maximised. A narrow window shows the widgets in one column.
- **The default dashboard in two halves**, as on U1 Control: the print over the filament on the left; the controls over the temperatures and the printer's facts beside the camera and the moves, on the right; the console across the bottom. Denser slot cards (a smaller spool beside the name, tighter spacing), the print head's three slots and an ACE's four on one row where there is room. Rows now grow to fit their content, so nothing is cut off at any window width and both halves always end level. A Default never arranged gets this layout; arranged layouts stay exactly as saved. Shared UI 5.6.0.
- **Console** widget, in the default layout: what the page sent to the printer, what came back (errors marked) and the printer's state changes, newest last. The Kobra X takes no typed G-code, so there is nothing to type.
- **Setup hints on the Dashboard.** A Kobra X preset that does not use the kobracontrol printer agent yet gets the two steps to print from OrcaSlicer's own Print and Send (with **Don't show again**). A Kobra X preset set up as an OctoPrint physical printer is called out: the Kobra X has no OctoPrint server, so OrcaSlicer only says "Could not connect to OctoPrint".
- The README says where **Activate** is after subscribing on Orca Cloud, and answers the OctoPrint and Stock tab questions.

### Changed

- Shared UI 5.6.1.
- Shared UI 5.4.0 (the dashboard grid).
- Shared Orca UI foundation 5.0.8 (Vue 3.5.46, lucide-static 1.77.0); no visible change.

### Fixed

- A job from OrcaSlicer goes to the printer it names (the print's printer address, as OrcaSlicer's **Multi-device** tab sends it), not to the printer the agent is connected to.
- The ACE and the spool holder are asked for every 5 seconds, as KX-Bridge and Kobralink do, not only when Kobra Control connects. A Kobra X on firmware 1.1.5.1 showed "The printer reports no filament slots" with 4 spools in its ACE; a printer that answers the first request without its ACE now shows the slots as soon as it reports them.
- **The Stock tab no longer waits for ever on "Waiting for Spooler's stock list…".** Released Spooler versions share their stock list only with U1 Control, so the tab never got one. When Spooler shares no list (not installed, stopped, or such a version), the tab now lists the spools straight from Kobra Control's Spoolman (the one set in Settings, or the one Spooler uses) and says so; linking a spool to a slot works the same. Without any Spoolman address it says what to set instead of waiting.
- **Spools no longer vanish a few seconds after opening the tab.** When OrcaSlicer selected the printer (a device or preset event), the page asked the plugin again and cleared the Spoolman spools; the new read was refused while the first one was still out, and the first one's answer was dropped, so the list stayed empty until the next refresh. The spools now stay for the same printer and are cleared only for another one.
- **Print and Send find the printer on OrcaSlicer 2.5.x.** The printer agent now announces the selected preset's printer as soon as OrcaSlicer starts it, under the id OrcaSlicer looks for (`host:port`), and at once rather than queued. Before, a Kobra X preset with no printer address had no printer in the Device tab, and an address once saved under another printer agent (an OctoPrint physical printer, a Moonraker preset) stayed hidden from kobracontrol, so Print could not find the printer although the tab and the camera worked.
- **Retract is offered only where it acts.** The printer unloads the filament in the print head whichever slot is asked, so with one slot loaded, Retract on another slot unloaded the loaded one while the question named the other. Retract is now only on the loaded slot (any slot that holds filament when none is loaded), and a screen reader says why it is off elsewhere.
- **A print sent with no tray chosen books its grams on the right spool.** OrcaSlicer prints from the highest loaded slot when a filament's own slot is empty; the usage was booked only for a filament whose number matched a loaded slot, so a one-colour print from a single spool in slot 3 booked nothing.
- An ACE that leaves out each slot's number no longer has its slots addressed as 5-8 when loading, unloading or editing the second ACE; a slot is numbered by its place in the unit.
- A slot colour reported with fractions no longer breaks the print setup and the Stock tab.
- A project whose slice info holds an infinite number no longer fails to open in the print setup.
- **Settings says when a value was not saved.** A Spoolman address that is not http:// or https:// (or a bridge port out of range) was dropped while Settings said "Saved". Now nothing is saved and Settings says which setting is not valid.
- After switching printers, a status from the printer before the switch no longer shows for a moment.
- The printer connection no longer drops and reconnects for ever when OrcaSlicer has more than 1023 files and sockets open.
- Reading a file's details while the file list refreshes can no longer fail with "dictionary changed size during iteration".

## [0.9.2] - 2026-11-20

### Fixed
- A Kobra X found on the network is no longer connected to or remembered until you choose it. Before, opening a Kobra Control tab could connect by itself to the only Kobra X on the network, even with another printer's preset selected, and save its address and certificate. Now the tab lists the printer with **Use this one** (or **Allow and use** when OrcaSlicer must allow the address first), and OrcaSlicer's network dialog appears only after that click.
- A printer's address is remembered only for a printer preset whose Printer Agent is kobracontrol. Under another agent's preset (a Snapmaker U1, for example) the printer you choose is used for that session, and an address saved there by an earlier version is no longer used.
- Deleting one file or time-lapse no longer says "They are removed from the printer". The confirmation now reads "Deleting from the printer can't be undone." in every language.
- Activating the plugin no longer makes OrcaSlicer ask for the Python audit event "open" with no file named. The tab icon module is now loaded with the plugin, so OrcaSlicer no longer sees a write to its Python cache without a path, which it can only show as a permission prompt with no target.
- The upload bridge saves its key and the uploads it receives through file paths, so OrcaSlicer can show which file a prompt is about.

## [0.9.1] - 2026-11-20

### Changed
- The page ships in the plugin as a plain `kobracontrol/app.html` file next to the code, instead of a compressed, base64-encoded block inside a Python file. Nothing changes in OrcaSlicer.

## [0.9.0] - 2026-11-19

### Changed
- New look, on the shared Orca UI foundation 5.0.7: the pages use OrcaSlicer's own greys and its teal for the
  main action, and the plugin's violet is left for its mark and the line under the open tab. Colour now only says
  something: an icon's subject, a state, a level, a heater's phase, a filament's own colour.
- Dashboard: the printer's name, address and firmware are the page's first line, with **Rename**. The print is one
  compact block across the top with the small printer picture, the percentage, the times and its actions. Only the
  actions that apply are shown: **Pause** while it prints, **Resume** while it is paused, none with no print; **Stop
  print** is outlined red and still asks first. Under it, the filament slots and one **Controls** module (Temperature:
  nozzle and bed; Machine: fan, speed mode, light); beside them the camera, **Move** and the **Printer** panel.
- A slot card is neutral, with a thin strip of the filament's colour across its top. Level bars are green, amber when
  low and red when almost empty.
- The camera keeps a 16:9 box whether it is off, starting, failed or live, so turning it on no longer moves the page.
- Why a control is off is said once, in one banner under the page header ("The printer is printing. Moves are
  available while the printer is idle or paused. ..."), instead of in a line under each module. What a module needs
  explained is behind its (i).
- The README and Orca Cloud pictures show the new look, in English and Brazilian Portuguese. The README's Dashboard
  picture shows the whole page.

### Added
- **Stock** tab: Spooler's spool stock left the Dashboard for its own tab, with the spool count on it. Choose the slot
  once on the left (every slot, with the spool that is in it), then **Link to Slot N** on a spool's row; a spool already
  in that slot reads **Linked**. Every link still checks the spool in Spoolman and asks first. The spool chooser in each
  slot card stays on the Dashboard.
- **Files** is a file browser: select one file or several (click, the checkboxes, Shift and Ctrl/Cmd, Ctrl/Cmd+A, the
  keyboard), and **Delete** removes the selection in one go after one question that lists the names. Sort by any
  column; the list opens newest first. One selected file shows its picture, details, the slot of each filament and the
  print options, with **Start printing**.
- Time-lapses are a second list in the same browser (**Print files** | **Time-lapses** over the table), with the same
  multi-select and **Delete** (the printer takes one video per message, so they go one after the other). If only
  some could be deleted, it says how many are left, and those stay selected.
- The Kobra X has no folders to file prints in and no way to move or rename a file over the local network, so the Files
  tab shows no folder tree and no **Move to**. A switch over the list changes between the printer's two lists, **Print
  files** and **Time-lapses**. `docs/protocol.md` lists what the printer's file messages allow.
- In a narrow window the details of the selected file sit under the list and scroll in their own share of the height,
  so the list stays on screen.
- A file list that could not be read says so in place of the table, with **Try again**; it is never shown as an empty
  list. The printer is asked for its files when the Files tab is opened, and for the time-lapses when their list is.
- Print setup window: why an option is locked, and what Auto feed does, are behind an (i) in the option's box.
- The camera shows the whole picture, with bars at the sides when it is not 16:9, instead of cropping it.

### Removed
- The per-row **Print** and **Delete** buttons of the Files tab (select the file instead) and its sort menu (use the
  column headers).

### Fixed
- A spool assigned to an ACE slot in Spooler now shows in Kobra Control without reconnecting: the tab re-reads
  Spoolman every 30 s while it is visible (Settings > Spoolman > **Refresh Spoolman every**: 10 to 300 s, or off),
  and at once when Spooler says it changed a link. Hidden, it pauses; after failed reads it waits longer, up to
  5 minutes, and says "Spoolman unreachable, retrying". A link made in Kobra Control shows in Spooler's open tab at
  once.
- A printer renamed in Kobra Control's Settings now links with Spooler both ways: Kobra Control reads the
  printer-model location Spooler writes, and tells Spooler the name it uses.

## [0.8.1] - 2026-11-19

### Fixed
- The print setup window no longer opens blank on Windows when the plate image is large; it opens without the
  picture.

## [0.8.0] - 2026-11-18

### Changed
- Settings is split into pages: a list of pages beside the open one, or in a narrow window the list first and one page
  at a time with a Back button. Settings opens on the page you used last, and a page that needs attention is marked in
  the list. Every "Open Settings" link opens the page it is about (Connection, Camera, Spoolman, Requirements), and the
  print setup's "Plugin settings" opens Print defaults.

### Fixed
- The spool picture shows how much filament is left. An ACE slot without a Spoolman spool is drawn at the percentage
  the ACE reports (before, it was drawn at a made-up level). A loaded slot with no known amount shows a full reel in its
  colour with a small "?" badge, so it no longer looks like an empty slot, which keeps the bare reel. The print setup's
  slot picker also draws each slot as a spool at its level (Spoolman's, else the ACE's) and reads the amount out to
  screen readers.

## [0.7.1] - 2026-11-18

### Added
- **Upload bridge** (opt-in, off by default): OrcaSlicer's OctoPrint host type (Upload, Upload and Print) reaches
  the Kobra X through Kobra Control on 127.0.0.1. Every request needs an API key the plugin makes (Settings, with
  Copy, New key and the OrcaSlicer steps). Upload and Print never starts by itself: the tab shows the waiting print
  with Start and Don't print, and refuses while the printer is busy. Loopback only, rate and size limited.

- **Kobra Control — print setup.** When you press Print in OrcaSlicer's dialog for a Kobra X, a Kobra Control window
  opens before anything is sent. It starts from OrcaSlicer's choice, so it works as a second confirmation step.
  - The window shows:
    - the print task's name, which you can edit and which becomes the file name on the printer;
    - the plate with its time and filament use;
    - one chip per filament, with the slot it prints from;
    - the printer with its state and slot colours, and a button to read the slots again;
    - the print options as checkboxes: auto-leveling, vibration compensation, time-lapse, flow calibration and ACE
      auto feed;
    - "Remember these options for this printer";
    - Cancel and Start print.
  - A filament's chip opens a row of spool discs, one per slot, each showing its colour, material and linked Spoolman
    spool. You can only choose a slot with the same material family. A different kind in the same family (PLA in a
    PLA Silk slot) needs "Use these slots anyway", and a different colour is pointed out. Slots are matched by
    material and colour when OrcaSlicer's choice can't be used.
  - What you leave in the window is exactly what is sent. Cancel sends nothing, and the window gives up after 15
    minutes.
  - A "Plugin settings" link switches the Kobra Control tab to Settings.
- Settings > Print defaults: "Show print setup before sending" (on by default) and "Remember these options for this
  printer".
- The camera in the Kobra Control tab no longer needs `ffmpeg`. The plugin reads the printer's video stream
  (H.264 in FLV) and the page plays it with the webview's own video player, at the printer's full 1280x720 and
  10 fps. Playback was checked with a recording of a real Kobra X stream in Chrome (as in WebView2 on Windows)
  and in WebKit (as on macOS); Linux has not been tried. It reconnects when the stream drops and follows the
  printer when the stream address changes. `ffmpeg` is now optional: it is only used for an RTSP stream or
  when the webview can't play H.264 (possible on Linux without the GStreamer codecs).
- **G-code checks before sending.** OrcaSlicer's Print and Send through kobracontrol read the plate's G-code first
  (only its first 1 MB and last 256 kB, never changing it) and warn when the settings block at its end is missing or
  when it has no PNG preview picture. The Kobra X screen probably reads the filament and print details and the
  picture from those blocks. The warning, an OrcaSlicer notification, names the setting to change (Skip G-code config
  block, G-code thumbnails); the Print dialog's last line points to it. It never stops the print. Check Kobra X
  connection names the same settings when the selected Kobra X printer preset has them, read on OrcaSlicer's main
  thread. New texts in all six languages. See `docs/setup.md`, section 7. Checked with the repository's tests and sample G-code files; not tried on
  a Kobra X.
- **Settings > Requirements** lists what Kobra Control needs and can't install itself: ffmpeg (the tab's camera),
  Anycubic Slicer Next (optional, only for Find certificate), OrcaSlicer's "Use printer agents instead of print
  hosts" (Print, Send and the Device tab) and Spoolman (optional, spool links). Each row says whether it was found,
  what needs it and how to install it on macOS, Windows and Linux, with a Check again button. The check runs once
  on a thread of its own after the tab opens and again only on Check again or a Settings save.
- Polish (pl) translation. Thanks to @xtronets for asking (u1control#20).
- A Spoolman spool (or its filament) can name your own OrcaSlicer filament preset in the extra field `orca_filament_preset`. When it is a standalone user preset compatible with the printer, the Device tab reports its `filament_id`, so OrcaSlicer's sync from AMS loads it for that ACE slot; a preset that inherits from another can't be loaded by sync and keeps the usual preset. A name that isn't one of your compatible presets shows a notice once.

### Changed

- The plugin icon is the new brand tile: the Kobra Control tab in OrcaSlicer shows the purple tile instead of the
  old line drawing.
- With the print setup turned off, OrcaSlicer's choice is used as before. A filament sent to a slot of another
  material is now refused there too.
- Spools are drawn with the photo spool again.
- The page fills the whole tab at every height, also after the window is resized: no more grey under a short page.
- Settings are tabs: one section at a time, and the save bar stays on screen at any window height.
- Notifications appear bottom-left and each one can be closed; warnings and notices on the page can be dismissed.
- Notifications wait while OrcaSlicer is in another tab or app; errors stay until closed. A closed warning comes back when
  its problem clears and later returns, and a closed out-of-date warning stays closed while the status stays out of date.
- The README, its Portuguese version and the Orca Cloud description show what was verified on the printer, with the
  firmware and the date, and what the plugin can access: each OrcaSlicer permission, what is sent where, and that
  there is no telemetry.
- The status card shows a photo of the Kobra X in place of the small printer icon. Its four spools take the colour
  of the Spoolman spool linked to each slot (bands for a multi-colour spool), else the colour the ACE reports, and an
  empty slot shows a bare reel; the wound texture stays. The feeding slot and its tube glow and the toolhead display
  shows its number. Screen readers hear each slot's colour and material. Printer photo: Anycubic product image.
- Without ffmpeg the camera is not started at all (it used to look for ffmpeg every second while on), and if ffmpeg disappears mid-session the camera stops after one report: its button is
  off with the reason. Without an Anycubic Slicer Next install, Find certificate searches only a path typed in.
  Without Spoolman, refreshing and linking spools are off.

### Fixed
- Publishing to Orca Cloud: the wheel carries the 1.1 MB page compressed (zlib + base64), as Spooler does, instead of as readable text in a Python file. Orca Cloud's automated permission review timed out repeatedly on U1 Control 0.12.1, which shipped its page that way. The wheel now holds 1.2 MB of Python instead of 1.8 MB; the page, the icon and everything the plugin does are unchanged.
- OrcaSlicer's "sync from AMS" no longer turns every ACE slot into "Generic PLA". The Device tab sent an empty filament id for every tray, because OrcaSlicer's plugin API doesn't show a preset's `filament_id`, and OrcaSlicer reads an empty id as Generic PLA. A ACE slot linked to a Spoolman spool now reports the id of that spool's Spooler preset (from Spooler's `profiles.json`; Spooler's presets are standalone copies now, which OrcaSlicer's sync can load), so sync loads that preset. Any other loaded ACE slot reports the Generic preset of its real material, also for materials such as "PLA+", "PETG HF". The links are read from Spoolman when the printer connects, so this works without opening the tab.
- The camera stayed on "Starting the camera…" after Turn on when "Turn the camera on when the page opens" was off
  (the default): that option also blocked the camera itself. It now only decides whether the page turns the camera
  on by itself.
- OrcaSlicer could fail to start, or crash, after Kobra Control was installed and a Kobra X printer preset was
  edited: the plugin read the printer preset while OrcaSlicer was still loading its presets. It now reads only its
  own files while loading and asks about the preset's printer address later, once OrcaSlicer is up.
- OrcaSlicer could close by itself at start-up, or while the Device tab was open, if one of the status updates
  Kobra Control hands to it failed. Such a failure is now written to the log and OrcaSlicer keeps running.
- The README and setup guide name the OrcaSlicer preference by its real label, "Use printer agents instead of
  print hosts", and say to restart OrcaSlicer after ticking it.

### Notes

- The safety rules stay:
  - Flow calibration and time-lapse can only be on when their Kobra Control setting is on.
  - Auto-leveling is locked off while its setting is off.
  - While the printer is busy, the window says that settings can't change during a print, and Start print stays off.
  - The plugin checks the slots and the confirmed warnings again before it sends.
- OrcaSlicer has no hook to replace its own Print dialog (SelectMachineDialog), so the user sees two dialogs:
  OrcaSlicer's first, then Kobra Control's.
- The purge and bed-wait add-on is not part of this release.

## [0.7.0] - 2026-11-16

Kobra Control speaks Spanish, German and Simplified Chinese, next to English and Brazilian Portuguese. Checked
against the repository's tests and screenshots of the page in all five languages; the new translations have not
been reviewed by native speakers yet.

### Added

- **Español, Deutsch and 简体中文** for the whole tab: Dashboard, ACE slots and drying, Print Assist, the Printer
  panel, the Files tab and its time-lapses, Settings, confirmations, tooltips, empty states and screen-reader labels.
  Words follow OrcaSlicer's own translations where it has one.
- The texts OrcaSlicer shows for the Kobra X outside the tab are translated too: the Print dialog's progress
  ("Uploading G-code...", "Print started"), the plugin's errors and notices, and the results of the Check connection
  and Find certificate scripts.
- The language follows OrcaSlicer's automatically (Traditional Chinese reads Simplified Chinese; a language the
  plugin doesn't have reads English). Settings > Language can still pick one by hand.
- Numbers, temperatures, sizes, durations, dates, lists and plural counts are written the way each language writes
  them (for example "1.234,5 g" in German, "1 小时 5 分钟" in Chinese).

### Changed

- The README (now also in Portuguese, `README.pt-BR.md`), the Orca Cloud description
  (`docs/orca-cloud-description.md`) and the listing, social and README images were redone. The images carry real
  screenshots of the page and are rebuilt with `scripts/marketing_images.py`. `docs/release.md` describes a release
  and the listing.
- Deleting a time-lapse was confirmed on a Kobra X (firmware 2.0.2.8); it is no longer listed as untried.
- Printer names, file names and firmware texts are shown exactly as the printer gives them, in every language.

### Fixed

- In Brazilian Portuguese, the delete button in the Files list no longer gets cut off by the Print button next to it.
- A decimal typed or pasted into a number field (temperature targets, fan, drying temperature and time) no longer
  loses its decimal sign: "22.5" was read as 225, in every language. Now "22.5" and "22,5" both read as 22.5, and
  temperatures and times are rounded to whole numbers as before.

## [0.6.0] - 2026-11-16

The Files tab shows the printer's time-lapse videos and can delete them. Checked against the repository's test
fakes, page tests and screenshots. Reading the list was checked on a Kobra X (firmware 2.0.2.8); **deleting a video
has not been tried on a Kobra X yet** (see "Not yet tried on the printer" below).

### Added

- A **Time-lapses** section in the Files tab, under the file list: each video with the print it belongs to, when it
  was recorded, its length and its size, newest first. Refresh reads the list again.
- **Delete** on each video. It asks first, naming the print and the date, and the list is read again afterwards.
- A print that was stopped before anything was recorded leaves an empty video on the printer; it is listed as
  "Empty" and can be deleted like the others.
- The section shows for a connected printer, idle or printing: listing and deleting videos does not touch the
  running print.

### Not in this version

- **Downloading a video.** The printer has no known way to hand a video over the local network, so there is no
  Download button; the section says so. The cover picture of each video can't be fetched either, so a video icon
  stands in for it.

### Not yet tried on the printer

- `file/deleteVideo` with `{path: "/", filename}`, as Anycubic Slicer Next names its fields. If the printer refuses
  it, the page shows the printer's answer and the video stays in the list.

## [0.5.1] - 2026-11-16

### Fixed

- When reading the printer's details and Print Assist switches fails (say a print started at that moment), the
  Printer panel asks again the next time the printer is idle. Before, it gave up until the page was reloaded.
- A Print Assist report with an option or value like "--3" is no longer misread; only plain whole numbers count.
- A plugin test that could fail on a heavily loaded machine now waits for the printer's reported state instead of
  depending on timing.

## [0.5.0] - 2026-11-16

Printing from OrcaSlicer gets the options Anycubic Slicer Next offers, and the Dashboard gets a Printer panel with
the printer's details and its Print Assist switches. Checked against the repository's test fakes, page tests and
screenshots. **None of the new printer messages has been tried on a Kobra X yet** (see "Not yet tried on the
printer" below), so the new print options are **opt-in and off by default** in Settings > Print defaults.

### Added

- **Flow calibration** and **Time-lapse** print options, off by default because they are untested on the printer.
  Turn them on in Settings > Print defaults. Once on there, OrcaSlicer's Print dialog choice is used: its Flow
  Dynamics Calibration now shows for the Kobra X, and Timelapse can be ticked when the printer reports it has a
  time-lapse camera. While the setting is off, the plugin sends both as off whatever the dialog says (the dialog
  starts with both ticked for a printer it has not seen before).
- The Files tab's print options add Flow calibration and Time-lapse, shown only when the printer reports them and
  starting from the Print defaults. The confirmation names every option.
- A **Printer** panel on the Dashboard: the printer's name with Rename, its firmware, its network (MAC) address, and its
  total print time, number of prints and filament used. A counter the printer does not report is left out, never
  shown as 0. These are read once per connection, when the printer is idle; nothing new is asked during a print.
- **Print Assist** switches in that panel: filament break alert, filament jam alert, auto feed, remaining filament
  detection, belt detection and lost step recovery. Only the switches the printer reports are shown; auto feed
  changes every ACE at once. Each change asks first and is possible only while the printer is idle; so is Rename
  (up to 32 bytes: fewer letters with accents).

### Changed

- **Vibration (resonance) compensation now applies to prints sent from OrcaSlicer.** OrcaSlicer's Print dialog has no
  such option and always sent it as off; the Settings > Print defaults switch (on by default) is now used for those
  prints as well. This field was already sent by earlier versions from the Files tab.
- **Auto-leveling for OrcaSlicer prints also follows Settings > Print defaults.** It runs when both the Print dialog's
  Bed Leveling and the setting (on by default) are on, so turning the setting off now keeps OrcaSlicer prints from
  levelling too. With the default setting nothing changes.
- Setting the part fan while a print runs still sends the fan command that was checked on the printer, then also
  sets the fan through the print's own settings, as Anycubic Slicer Next does.
- Turning the camera light on uses full brightness (it was 80 %), and off sends brightness 0, as Anycubic Slicer Next
  does.

### Not yet tried on the printer

These come from Anycubic Slicer Next 2.0.0.3 and from Kobralink and KX-Bridge, not from our own Kobra X.

- Print options (opt-in): `flow_calibration` and `timelapse` (`{status, count: 0, type: 64}`) in `print/start`.
  What a printer does with them when they are on is not known yet.
- OrcaSlicer's status push: the flow calibration bit and `support_timelapse`, which make the Print dialog offer them.
- Printer details, read only while idle: `info/net` (network address) and `info/statistic-query` (print time, prints,
  filament used). A firmware that does not answer them shows less in the Printer panel.
- Writes: `info/setPrinterName` (Rename) and `properties/write` of `assistant_settings` (Print Assist), after a
  `properties/read`. If the printer does not answer a write, the page says it was sent and the next status shows the
  printer's value; what an unknown answer does to the printer is not known.
- The second fan message during a print (`print/update` `fan_speed_pct`) and light brightness 100 / 0.

## [0.4.1] - 2026-11-16

### Fixed

- The list of recently checked filament uses shows again whenever there is one; 0.4.0 only showed it inside Review,
  which needs at least one unconfirmed use.
- Choose objects says why it is off when Stop print still works, and the button points screen readers at that reason.
- The page has one main landmark holding the three tabs, instead of one per tab.
- Eleven unused texts were removed from the English and Portuguese messages; a test now fails on any unused text.

## [0.4.0] - 2026-11-15

A new look for the Kobra Control tab, on the interface shared by the Orca plugin family. Checked against the
repository's page tests and screenshots in Chrome; not yet tried in OrcaSlicer's own web view.

### Changed

- The tab has a violet top bar with the plugin's mark, the printer's connection state and its address, and the
  Dashboard, Files and Settings tabs, each with an icon. Panels have coloured headers by subject: heat in orange,
  motion in blue, camera in light blue, filament in magenta, Spoolman and stock in green.
- The print is the page's main block: a drawing of the Kobra X with its four spools in their real colours, the
  file, a large percentage, the progress bar, and elapsed, left and finish time. Pause, Resume, Choose objects and a
  red Stop print sit under it. A printer that stopped answering keeps its last values, in grey, with their age.
- Temperatures, fan, speed mode and light are rows of one "Temperature and air" panel. Each heater shows its
  reading in the colour of what it is doing (heating, at target, cooling), its target and a small chart of the
  last ten minutes.
- Move has a jog pad (X/Y with home in the middle, Z), the step as one segmented control, Home XY, Home Z and
  Motors off.
- The camera is one row while it is off, so it no longer pushes the printer's state down.
- Each filament slot is a card that opens with the filament's colour, then a drawn spool showing how much is left,
  the amount and its bar, the Spoolman spool it books on (the picker that was in the separate Spoolman card), and
  Edit, Feed and Retract. Auto-feed sits by each ACE's name; drying is one strip with its temperature, time left
  and humidity.
- Spoolman and Spooler's stock are one panel: where the spools come from and Refresh, then the stock list with
  search, material filter, "same material as the slot", the slot to link to, drawn spools and level bars.
- Filament use that Spoolman did not confirm is one warning line with Review; the list and "I checked it in
  Spoolman" open from there.
- The first run (no printer found yet, or the certificate missing) is one panel with an illustration, the reason
  and the way out: Open Settings and Search again, the printers to choose from, or Find certificate.
- Files has search and sort in a toolbar and the print details beside the list on wide screens, with what the file
  needs, which slot prints each filament, and the auto-leveling and vibration compensation switches.
- Settings has a section index that follows the page, sections in two columns (Connection, Certificate, Print
  defaults, Camera, Spoolman, Language, About) and one save bar that names what changed, with Discard.
- One reason is said once: when the printer does not answer, is still connecting or is not found, one line under
  the top bar says why and offers the way out; disabled controls point at it instead of repeating it.
- Text is set in Manrope (embedded) and icons come from one shared set; the spool pictures are drawn instead of
  fifteen bitmaps, and the page is about 14 kB smaller.

## [0.3.0] - 2026-11-15

Checked against the repository's test fakes and page tests. How a real Kobra X (firmware 2.0.2.8) answers the
network search was measured on the printer; the plugin itself has not been tried in OrcaSlicer yet.

### Added

- The Kobra Control tab finds the printer by itself. With no address under Settings it tries the address found
  before for the selected printer preset, then the preset's own address if a Kobra X answers there, then searches
  the local network with SSDP (the search Anycubic Slicer Next sends; a Kobra X on firmware 2.0.2.8 answers it
  with an empty datagram, which is what the search looks for). A printer found at an address OrcaSlicer does not
  allow yet brings up OrcaSlicer's dialog once; Allow is the only click. One printer found is used and remembered
  per preset; several are listed once to choose from. A found address that stops answering is searched again, at
  most once a minute. When the preset's address is not a Kobra X (a Kobralink or Moonraker bridge, say), the tab
  says so in one line and uses the printer it found. Settings shows the address in use, how it was found, and
  Search again.
- The tab says once when the selected preset uses another printer agent (Kobralink's `moonraker`, say), and how to
  switch it to `kobracontrol`; the tab works on its own either way.
- With no Spoolman address set in Kobra Control, the one Spooler uses is taken, and Settings says so. An address
  set in Kobra Control always wins.
- `scripts/discover.py`: a read-only network search that prints what printers answer, with secrets masked.
- The printer found for a preset is remembered with its identity (`cn` from `/info`) and its TLS certificate
  fingerprint. It is used again only where both match; any other Kobra X, even the only one answering, is
  offered as "A different Kobra X answered at X. Use it?" and never taken by itself. The first connection to a
  printer found on the network names it (name, model, address).

### Changed

- The certificate is the built-in one, with no setup step: the plugin no longer asks at load for read access to
  Anycubic Slicer Next's folders and never reads them on its own. Settings shows "Certificate: built in"; using
  the copy from your own Anycubic Slicer Next install is an advanced option, and on macOS reads only
  `libcloud_mqtt.dylib`, so OrcaSlicer asks about one file.
- Saving a certificate no longer uses chmod or opens a file descriptor, which OrcaSlicer's audit cannot judge by
  path and blocked ("event=os.chmod reason=audit permission required").

### Fixed

- A change of the printer address in use is a printer switch: new generation, per-printer state reset, and
  commands queued for the old printer refused as stale. No search for the printer elsewhere while it was last
  seen printing or a print is tracked on it. Two presets can no longer be recorded for one printer.
- Closing the plugin while a network search runs no longer leaves a connection running afterwards.
- Changing the printer name or the Spoolman address in Settings no longer restarts the connection.
- The network search keeps only answers from port 1900, at most 4 per search. Kobra Control brings up
  OrcaSlicer's permission dialog by itself at most once per session (one new printer, none remembered); every
  other printer found is listed for you to pick, and an address that is not a Kobra X or was refused is not asked
  about again until Search again. If the dialog does not allow it, the tab says to allow the address and search
  again instead of waiting.
- The certificate fingerprint is kept per printer identity, so it follows the printer to a new address.
- Saving a certificate writes both files before replacing either, and removes its temporary files when a write
  fails; certificate pins are written through a unique temporary file.
- Filament use is not booked in Spooler's Spoolman when Spooler says it books Kobra X prints itself (Spooler 0.26
  never does). The Stock card says when Kobra Control uses Spooler's Spoolman because none is set here.
- Check Kobra X connection takes at most 20 s.
- When the known printer stops answering and another Kobra X answers, the tab keeps offering "Use it?" until you
  choose, instead of only showing the known printer's connection error.
- OrcaSlicer's Print, Send and Device tab check the certificate pin of a printer in the address book under its
  identity too; a different certificate is logged and shown there, not refused (the address is the user's own).
  When the tab then uses that remembered printer, a session that is already open must have presented the pinned
  certificate, or it is closed at once and offered as a different printer.
- An address where something answers but port 18910 refuses at once (a Kobralink bridge, say) is reported as
  "something answers at this address but it is not a Kobra X in LAN mode", with where the address came from and
  what to check, and every attempt follows the growing delay.
- Badge, banner, Status card and camera show one connection state; the banner says when the next automatic try
  is. While the printer is not connected every printer control is off, including the jog step buttons, and the
  camera gives the same reason instead of "Select a printer first".
- Saving Settings tries the connection again at once with a fresh retry delay; a new address stops the old
  address's connection.
- Stock table: the spool pictures are fixed 40 px squares that never set the row height, rows stay compact at any
  width (a narrow page scrolls the table sideways in its own area), and nothing runs onto the note below.
- The Spoolman card says "No Spoolman address" instead of "Spoolman: Spoolman not configured: ...".
- A printer that answers on its address but whose MQTT session cannot be opened no longer sends the tab into a
  loop. Each status the plugin publishes every second made the page say hello again, the hello cut the retry delay
  short, and the page went "Connecting" and back to "unreachable" every 10 s with a new connection attempt each time,
  forever. Now only Retry (and Find certificate or a print job) tries again at once; otherwise the attempts follow
  the growing delay of 2 s up to 60 s, the page shows one steady error, and Retry answers as soon as that attempt
  fails instead of after 10 s.
- The connection error says what failed: no answer on the MQTT port, the TLS/MQTT login timed out, the printer
  closed the connection during the login or right after it opened, the printer refused the login, or a TLS
  certificate problem.
- Find certificate says when OrcaSlicer refused to let the plugin read Anycubic Slicer Next's folder, instead of
  "no slicer files to scan".
- The Device tab's status pushes carry a `sequence_id`, so OrcaSlicer no longer logs
  "command_handle_response, error reponse." for each one.

## [0.2.0] - 2026-11-15

Fixes and features from a code audit. They were checked against the repository's test fakes and page
tests only and have not been tried on a printer yet.

### Added

- Files page: search by name and sort by newest, oldest, name or size.
- Print panel of a printer file: estimated time, layers, filament, layer height, temperatures and
  nozzle from the printer's file details, and the ACE slot that will print each filament. It warns
  when that slot holds another material, when a filament has no loaded slot, or when the file was
  sliced for another printer, and the print confirmation repeats the warning.
- Dashboard: the clock time a running print should finish.
- The printer's TLS certificate fingerprint is remembered per address and shown in Settings; a
  different one later is logged and shown on every tab as a warning. The connection is never refused
  for it (SECURITY.md).

### Fixed

- A multiColorBox report whose box, slot or feed/drying status is not an object no longer stops the
  status updates; a bad slot reads as empty at its own position. Numbers such as `1e999` read as absent.
- The Device tab's status updates no longer stop for the session after one failed update.
- Switching the Device tab to another printer closes the connection to the previous one.
- Printing a file already on the printer from OrcaSlicer passes vibration compensation and reports the
  finished stage.
- A bundled certificate that cannot be loaded (and no saved one) is reported as a missing certificate
  with the Find certificate prompt, not as an unexpected answer from the printer.
- Settings show the certificate source actually in use: a saved copy that does not load is not "saved".
- The Device tab's unload with nothing loaded is refused with a plain reason, not "slot 0 does not exist".
- The camera no longer starts a capture thread on a session that was replaced a moment before.
- Find certificate pairs a certificate with its key whatever line endings the slicer's files use (CR,
  CR CR LF, blank lines inside a block); before, such a block was refused and no pair was found.
- The test suite runs on Windows: the camera tests wait for the fake stream instead of assuming its
  timing and check processes without sending Ctrl+C to the test runner; the certificate, MQTT and
  permission tests no longer assume LF files, POSIX descriptors or a private temp folder.

## [0.1.0] - 2026-11-14

The first release, published to Orca Cloud by hand. The plugin is in development.

### Added

- A printer agent with the id `kobracontrol`, so OrcaSlicer's own Print and Send dialogs and its
  Device tab work with the Anycubic Kobra X: status, temperatures, pause, resume, stop, light, fan,
  speed, ACE slots as filament slots, and the camera.
- Direct LAN connection to the printer: HTTP on port 18910 and MQTT over mutual TLS on port 9883.
  Standard library only.
- A "Kobra Control" tab with Dashboard (status and controls, camera, ACE card, Spoolman, Spooler
  stock), Files and Settings pages.
- ACE card: slots with colour and material, feed, retract, auto-feed and drying.
- The Anycubic Slicer client certificate (a shared identity, the same in every Anycubic Slicer Next
  install) is bundled with the plugin and the wheel, so the plugin connects without a setup step.
  "Find certificate" still finds the copy in the user's own Anycubic Slicer Next install, or a file
  the user picks, and that saved copy overrides the bundled one.
- Plugins > Run scripts "Check Kobra X connection" and "Find Anycubic certificate".
- Spoolman and Spooler integration, shared with the sibling plugin u1control.
- `docs/brand-images-prompt.md`, a prompt for the logo and image set, and a placeholder icon.

### Fixed

Found by running the plugin against a real Kobra X (firmware 2.0.2.8).

- Reply matching: the printer acknowledges a request on `response` and answers on `<type>/report`
  with its own message id, so a request now settles on the matching report. Commands report
  confirmed, refused by the printer, or received without a result.
- Print start: `filepath` is now the folder `/` with `filename` separate. The old `/<name>` made the
  printer end the task with code 10111.
- A task the printer ends itself (`stoped` with a code other than 0 or 200) is shown as an error,
  and print start waits a few seconds to catch it.
- Job phases (heating, levelling, wiping, ACE feeding and others) are read as part of the running
  print; progress and times keep their last values meanwhile. `getSliceParam` reports no longer
  change the print state.
- Homing waits for the printer's answer, which comes when homing has finished.
- ACE drying: the remaining time is read as minutes; the reported duration is not used.
- Camera: the Device tab stream mode follows the URL scheme, so the printer's HTTP-FLV URL works.
- File details are matched to the requested file; file list timestamps are read as milliseconds.
- The printer file name from a job name no longer keeps a `.gcode.3mf` suffix.
