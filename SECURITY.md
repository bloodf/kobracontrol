# Security

kobracontrol connects to the printer address you give it and, if you set one up, to your Spoolman
server. It has no cloud service of its own. Only if you turn on **Anycubic Cloud** in Settings (off by
default) does it also talk to Anycubic's servers; see [Anycubic Cloud](#anycubic-cloud-opt-in) below.

## What it protects and what it does not

Use kobracontrol only on a network you trust. The Kobra X's LAN protocol gives little protection,
and kobracontrol cannot add any:

- **The MQTT credentials are public to the network.** The printer hands them out over plain HTTP
  (port 18910), scrambled with a key that travels in the same exchange. Anyone on the network who
  watches that exchange, or simply asks the printer, gets them.
- **The printer is not verified.** MQTT (port 9883) runs over TLS, but the printer's certificate is
  self-signed and is not checked. TLS stops someone from passively reading the MQTT traffic. It does
  not stop a device that answers in the printer's place.
- **A changed printer certificate is reported, not refused.** kobracontrol remembers the SHA-256
  fingerprint of the certificate each printer address presents (`printers.json` in the plugin's
  `tls` storage folder) and shows the current one in Settings. When a later connection presents a
  different one, the log and every tab of Kobra Control say so, and the new fingerprint is remembered.
  The connection is kept: whether a firmware update or a factory reset gives the printer a new
  certificate is not known, and refusing would stop a working printer with no way to recover from the
  plugin. The first connection to an address is trusted as it is, and an impostor that answers before
  the real printer was ever seen is not detected. Treat the warning as a reason to check the printer
  before you send it a print.

## What it touches

- **Printer:** HTTP on port 18910 and MQTT over mutual TLS on port 9883, at the address you set or, when
  you set none, at the one the plugin found. Addresses the printer reports about itself are ignored
  (also `ctrlInfoUrl` in `/info`: `/ctrl` is always asked of the same address), redirects are refused,
  and a camera address supplied by the printer must point back to that printer. The optional stream you
  explicitly configure and the opt-in cloud camera are described below.
- **Finding the printer:** with no address set, the plugin tries the address it found before and the
  printer preset's address, then sends SSDP searches to the local multicast group 239.255.255.250 (port
  1900). Replies are untrusted: only the address a reply came from is used, never an address or URL
  inside it; it must be a private, link-local or loopback IPv4 address and the reply must come from
  port 1900; at most 64 replies of at most 2048 bytes are read per search and at most 4 senders kept;
  and an address counts as a printer only when its own `/info` answers with a LAN token. Kobra Control
  brings up OrcaSlicer's permission dialog by itself at most once per session, and only when one new
  printer was found and none is remembered for the preset; in every other case the printers found are
  listed and you pick. An address that is not a Kobra X, or that you refused, is not asked about again until you press
  Search again. A search the plugin starts by itself, when a found printer stops answering, runs at
  most once a minute.
- **Which printer is used:** the printer found for a preset is remembered in the plugin's storage folder
  (`addresses.json`) with its identity (`cn` from `/info`, its serial) and the fingerprint of the TLS
  certificate it presented at the first connection; the fingerprint is also kept per identity, so it
  follows the printer to a new address. Later it is used only at an address whose `/info`
  gives that identity, and the session must present that certificate; otherwise it is not used, the
  remembered printer stays, and the tab asks "A different Kobra X answered at X. Use it?". A different
  printer is never taken by itself, even when it is the only one answering, and the plugin never looks
  for the printer elsewhere while it was printing. Any change of the address in use is handled as a
  printer switch: pending commands for the old one are refused. The certificate pin is enforced as soon as the
  plugin uses a remembered printer, also on a session that was already open (for example opened first by
  OrcaSlicer's Print or Device tab): a session that presented another certificate is closed at once.
- **An address you typed** (Settings > Printer address, or the printer preset's address used by OrcaSlicer's
  Print, Send and Device tab) is pinned per address and only warned about: a different certificate later is
  logged and shown on every tab, and the connection is kept. The first connection to a printer found
  on the network says which printer it is (name, model, address).

- **Client certificate:** the printer accepts only the certificate (`CN=AnycubicSlicer`) that
  Anycubic Slicer Next carries. This is a shared client identity, identical in every copy of Anycubic
  Slicer Next, not a per-user secret; kobracontrol **bundles it** (in the package and the wheel) so
  the plugin connects without a setup step. Anyone who has the wheel has this certificate and its
  key. The plugin never reads Anycubic Slicer Next on its own. You can override the bundled copy with
  the one from your own install: **Find certificate** (an advanced option in Settings) reads that
  install, after OrcaSlicer asks you, and saves the copy in the plugin's storage folder. On macOS and
  Linux a saved copy is readable only by you (mode 0600); on Windows it is protected only by the
  permissions of your user profile. While searching, candidate keys are written to a private
  temporary folder and removed afterwards. Neither the bundled key nor a saved key is ever sent to
  the page or written to logs.
- **MQTT credentials:** recovered from the printer each time it connects and kept in memory only.
  They are never written to disk, sent to the page or written to logs.
- **Spoolman:** the `http://` or `https://` address you enter, wherever it points. Binding a spool
  writes that spool's location in Spoolman; finished prints book filament use there when the option
  is on.
- **Local camera.** The built-in player can display a supported HTTP-FLV stream with H.264 video. A custom
  stream in Settings can use a different address. If the player cannot handle the stream, the plugin asks
  OrcaSlicer to run `ffmpeg` for that address. It stops when the page is idle. The permission prompt can
  include the stream URL. Requirements checks for the executable without starting a decoder. The camera
  diagnoses missing FLV input support from a requested playback session and stays inside the sandbox.
- **Files:** the plugin keeps its settings and its print ledger in its own storage folder. It
  uploads the G-code you print to the printer. It downloads nothing. A camera stream URL you set may carry a user
  name and password (`rtsp://user:password@host/...`); it is stored as typed in `settings.json` and its backup
  `settings.json.bak` in that folder, and hidden in the page, in errors and in Save diagnostics.
- **Upload bridge keys:** the bridge listens on `127.0.0.1` only and takes its own API key, kept in `bridge_key.txt`
  in the storage folder (0600), or the key of a saved printer. A printer's key is worked out from the bridge's
  (HMAC-SHA256 over the printer's id), so it is never stored, does not reveal the bridge's key, stops working when the
  printer is removed, and changes with **New key**. It says which printer an upload goes to; it is not a lesser
  permission, since the page in OrcaSlicer's Device tab opens with it too. All keys are compared in constant time and
  a wrong one counts towards the lockout. They are shown only in the Kobra Control tab: never in the Device tab, web
  access, the settings file, the log or Save diagnostics.
- **Spooler:** it reads Spooler's files. The only one it writes is Spooler's `matches.json`, the preset picked for a
  slot, shared with Spooler and written only while Spooler is installed. For Spooler it also writes
  `<data>/kobracontrol/presence.json` and `prints.json` in OrcaSlicer's shared plugin data folder.

### Someone on your network answering the search

The printer's certificate is self-signed, so the first contact with a printer is trust on first use:
on a network where another device answers the search before the real printer, and you allow that
address in OrcaSlicer's dialog, Kobra Control connects to that device. What it could then obtain:

- the print files you send and the commands you give (start, pause, temperatures, moves), and the
  status the tab would show;
- not the client certificate in any meaningful sense: it is Anycubic's shared one, public by design and
  in the wheel;
- not your printer's MQTT credentials: they come from the printer itself, never from Kobra Control;
- not your Spoolman credentials or files on your computer.

Once the real printer is remembered, its identity and certificate pin, together with the explicit
choice above, stop a device that answers later from taking its place unnoticed. A device that copies
the printer's `/info` identity is still refused if it cannot present the printer's certificate.

## Anycubic Cloud (opt-in)

Off by default. It exists for printers without a LAN mode (the Kobra 2 series) and for printers kept on
Anycubic's cloud. Turning it on changes what leaves your computer:

- **Cloud service.** The plugin uses `cloud-universe.anycubic.com` over HTTPS for your sign-in token,
  printer list, jobs and orders. It receives status reports via MQTT over TLS at
  `mqtt-universe.anycubic.com:8883`. Anycubic supplies a one-time Amazon S3 address for G-code uploads.
  Upload and Print uses a temporary file. Upload only can store a file for later use.
- **Orders.** The plugin sends print, pause, resume, stop, ACE loading, unloading, slot material and colour,
  and auto-feed requests. The experimental light controls send on and off orders. The cloud does not
  report the light's current state. Files can list, print and delete files in the account, on the printer
  and on its USB drive. Deleting from the printer or USB drive requires an idle printer.
  Cloud movement and homing are unavailable. A separately configured local Rinkhals connection can handle
  movement. Cloud nozzle and bed temperature changes, fan and speed changes and starting ACE drying
  remain disabled pending hardware validation.
- **Optional cloud camera.** For supported cameras, Anycubic issues a viewing ticket and the page uses the
  bundled Agora SDK to join the printer's channel over WebRTC. The page can contact Agora gateways under
  `*.agora.io`, `*.sd-rtn.com`, `*.rtesvc.com`, `*.rtnsvc.com`, `*.realtimemesh.com` and `*.sdrtnsvc.com` over HTTPS and secure WebSockets. It subscribes
  to the camera without publishing local audio or video. This experimental viewer needs WebRTC, a secure context
  and `crypto.subtle` in OrcaSlicer's web view, which most Linux builds lack, and does not support Amazon Kinesis
  Video Streams. On Windows, OrcaSlicer loads the Kobra Control tab with WebView2's `NavigateToString`, which is not a
  secure context, so the page has no `crypto.subtle`; the tab says the browser features the encrypted camera needs are
  unavailable and asks for no ticket (the same for a secure context without `crypto.subtle`). The gate stays: the SDK's
  encrypted join needs `crypto.subtle`. The Device tab page comes from the loopback bridge (`http://127.0.0.1`), which
  is a secure context, when printer agents are off, **Accept uploads from OrcaSlicer** is on and the printer preset's
  Connection points to the bridge (Host Type OctoPrint, the bridge's address and API key, Device UI empty); that route
  is untested on Windows with a real camera. A configured local stream or Rinkhals camera uses the local path instead.
- **Save diagnostics** (Settings > General) writes a text file into the plugin's own storage folder and sends it
  nowhere. Tokens, keys, passwords (also quoted ones with spaces), e-mail and MAC addresses, serial numbers and other
  long ids, UUIDs, cloud printer ids, IPv4 and IPv6 addresses, host names in links and in `host=`/`Host:` values,
  and the user name in folder paths are replaced before it is written. File names and printer names stay.
- **Your sign-in:** the plugin never asks for your password. **Sign in at Anycubic** opens Anycubic's own
  sign-in page (`uc.makeronline.com`) in your system browser (`open`, `xdg-open` or the Windows shell, only for
  that exact host; OrcaSlicer may ask you to allow it), with a random `state`. Anycubic then sends the browser to
  `https://login?code=...`, a page that can't load: no public certificate exists for that name, so the browser
  stops before sending anything. (A work network whose own certificate authority signs a host named `login`
  could receive the code; if that page actually loads, don't paste it, and sign in again.) You paste that address;
  the plugin refuses an address whose `state` isn't the one it issued (the code alone, with no `state`, is taken
  too), and sends only the code (letters, digits, `-`, `_`) to Anycubic Cloud, which answers with the sign-in.
  The code works once, for 5 minutes, and is never kept or logged. Or **Use my Anycubic Slicer Next sign-in** reads
  Anycubic Slicer Next's own folders (read only, after OrcaSlicer asks you; at most 4000 files of up to 64 MB,
  8 levels deep, 15 seconds, pictures and models skipped) for the newest sign-in token it left there; or you paste
  a token. The token is exchanged once for a session token. Both are kept in
  `cloud.json` in the plugin's storage folder, readable only by you on macOS and Linux (mode 0600; on Windows
  protected by your user profile's permissions), and are never sent to the page or written to logs.
  **Sign out** deletes the file. Windows sharing this storage check for a changed session before signed requests
  and when waiting for a new sign-in. A late renewal cannot write back an account that another window removed.
  An upload, order or retry stays tied to the original sign-in. An interrupted cloud upload can leave a temporary
  object on the old account if authentication ends before cleanup. Kobra Control never sends its cleanup request
  under another account.
- **TLS:** HTTPS to Anycubic Cloud and its Amazon S3 storage is always verified, certificate and host name, against
  your system's root certificates plus the three public roots those servers use, bundled because a system can lack
  them: Certum Trusted Network CA, Amazon Root CA 1 and Starfield Services Root Certificate Authority - G2.
  The MQTT broker's certificate is verified only against Anycubic's root CA ("AC Root CA", bundled) and the
  broker's name; the plugin lowers OpenSSL's security level only so the broker's SHA-1-signed certificate is
  accepted.
- **Which printer:** only the printer you chose in Settings is ever used; a missing or offline printer is an
  error, never a reason to pick another one. Before every print order the plugin reads the printer again and
  refuses when it is offline or already printing; before pause, resume and stop it reads the active job
  again and refuses when there is none or it is already in that state. In the tab, pause and resume ask
  first over the cloud, as stop always does.
- **The risk:** this uses Anycubic's unofficial app interface the way Anycubic Slicer Next does, with the
  request-signing values and the broker key every copy of Anycubic Slicer Next carries. Anycubic can change
  or block it at any time, and using it may break Anycubic's terms of service: your account could be
  limited. Signing in here may also end the session Anycubic Slicer Next has open on the same account. A
  printer in LAN mode is not on the cloud, so use the LAN connection for those.

## Web access (opt-in)

**Settings > Web access** serves the Kobra Control page over HTTP to browsers, while OrcaSlicer runs
(`webaccess.py`). It is off by default.

- **Where it listens.** `127.0.0.1` by default, so only this computer reaches it. All networks
  (`0.0.0.0`) or one IPv4 address of this computer is a choice made in Settings, with a warning. OrcaSlicer
  asks about the address it binds to (its audit sees `socket.bind`).
- **Who gets in.** A browser signs in with the access token: 32 random bytes made when you press
  **Create access token**, shown once in the Kobra Control tab, and kept only as a SHA-256 digest
  (`web_access.json`, readable by you only). The comparison takes constant time. After 5 wrong tokens in a
  minute every sign-in is refused for the rest of that minute. **New token** signs every browser out. The
  token is never in a URL, the config sent to pages, the log or Save diagnostics.
- **The session.** A random id in a cookie marked `HttpOnly` and `SameSite=Strict`, kept in memory for
  at most 7 days (at most 16 at once); all sessions end when web access stops or OrcaSlicer quits.
  **Sign out** in the page ends it.
- **Other web sites.** A request whose `Host` is not an IP address this server answers on, `localhost`
  or a name you listed under **Host names** is refused before anything else (DNS rebinding). Every POST
  needs an `Origin` (or `Sec-Fetch-Site: same-origin`) of the same host, and messages are JSON, which a
  plain form can't send. There are no CORS headers; the page runs under the same strict CSP with a fresh
  script nonce as in the Device tab, and can't be framed.
- **What a signed-in browser can do.** Monitoring, the camera, and the printer controls the page
  offers, with the same confirmations and the same refusals by the printer's state; the Printers tab's
  pause, resume and stop reach every saved printer, as in the tab. It can't change Settings or the
  printer in use, read or change the certificate, the bridge's keys or Anycubic Cloud's sign-in, save
  diagnostics, use the G-code console, rename the printer or change its Print Assist switches, search the
  network, or answer OrcaSlicer's permission prompts. The configuration it is sent has no credentials,
  keys, Spoolman or camera URLs, certificate paths or printer addresses; the printer's status and the
  Printers tab still show printer addresses, as in the tab. Heating, print settings during a print and
  drying over Anycubic Cloud stay off as everywhere else.
- **Limits.** A request that is not signed in must arrive whole within 10 seconds, and each address
  may hold at most 3 such connections at once, so two devices that only open connections still leave a
  slot free (8 in all). A signed-in request no longer counts towards its address, so a browser with
  several tabs is not cut off. Wrong tokens are counted per address, so one device can't lock others
  out. Behind a local proxy or tunnel (`tailscale serve`, `ssh -L`) every browser comes from 127.0.0.1
  and shares those limits; `X-Forwarded-For` and similar headers are never trusted.
- **HTTPS proxy.** Through a TLS proxy (`tailscale serve`, Caddy, nginx) the browser sends
  `Origin: https://<name>`. That is accepted only for a name listed under **Host names**, never for an
  address, whatever `Host` the proxy forwards; everything else is still refused.
- **What it does not protect.** The page itself is plain HTTP. On a network you share, anyone who can read
  it can read the token at sign-in and the session cookie afterwards. Reach the page through Tailscale,
  WireGuard or another VPN (they encrypt), an HTTPS proxy such as `tailscale serve`, or an SSH tunnel to `127.0.0.1`, and never forward the port
  on your router. Browsers send a cookie to every port of a host, so another web service on this
  computer's address or name also receives the session cookie. A signed-in browser can stop a print or
  start one: treat the token like a password.

## What asks first

In the Kobra Control tab, stopping a print, heating, homing, turning the motors off, skipping
objects, feeding or retracting filament, starting a drying cycle, printing a stored file and
deleting files all ask first. Jog moves do not ask: they are limited to 50 mm per press and are
available only while the printer is idle or paused.

A browser signed in through Web access gets the same confirmations as the tab.

Commands from OrcaSlicer's own Device tab and Print dialog go through OrcaSlicer's interface, with
whatever confirmations OrcaSlicer shows.

Whatever the page or OrcaSlicer sends, the plugin refuses a command the printer's state does not
allow. On its own it sends the printer only status queries and the "feed finished" acknowledgement
the printer waits for after a filament load or unload.

## Reporting a vulnerability

Please don't open a public issue. Use GitHub's private
[security advisory](https://github.com/bloodf/kobracontrol/security/advisories/new) form and include
the version, what an attacker can do, and how to reproduce it. You'll get an answer within a week.
