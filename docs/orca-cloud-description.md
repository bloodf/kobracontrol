# Orca Cloud description

The listing text for <https://cloud.orcaslicer.com/p/59c786285255>, in English only: paste the block into the listing's description. It stays under 4000 characters and links to the README for everything else. The four pictures are read from `main` on `raw.githubusercontent.com`, so they show once the commit that adds them is merged. Which image goes in which listing slot is in [release.md](release.md). Keep the plugin list in step with the README's "More plugins by bloodf".

```markdown
Print from OrcaSlicer, monitor an Anycubic printer and match filaments to ACE slots.

[Guide](https://github.com/bloodf/kobracontrol)

## Check your model

- Kobra X was tested on firmware 2.0.2.8. With an external ACE Pro over Anycubic Cloud it shows 7 slots (untested).
- Kobra 3, 3 V2, 3 Max, 3 Max V2, S1, S1 Max and 4 have experimental LAN support. The 3 and S1 families may need other LAN clients disconnected first.
- Kobra 2 Pro, Plus and Max use experimental Anycubic Cloud on stock firmware.
- Unknown model codes connect read-only.

## Anycubic Cloud

With LAN mode off, open **Settings > Anycubic Cloud > Sign in at Anycubic**. Sign in via browser, paste the final address privately into Kobra Control and select your printer.

## LAN

1. In OrcaSlicer 2.5.0 or newer, subscribe and activate Kobra Control under Plugins. Turn on LAN mode on the printer.
2. Open the Kobra Control tab and select your printer. Use **Check again** in **Settings > General** for connection or permission problems.
3. Leave **Use printer agents** off under Preferences > Developer. Select the Kobra preset, save the printer and process presets, then slice.

![LAN printing](https://raw.githubusercontent.com/bloodf/kobracontrol/main/assets/orca-cloud/kobracontrol-feature-01-lan-en.png)

**Print and Send.** Check the destination and slots before sending from OrcaSlicer. Paste each printer's key from **Settings > Upload bridge** into its OrcaSlicer preset to always print there.

![Dashboard](https://raw.githubusercontent.com/bloodf/kobracontrol/main/assets/orca-cloud/kobracontrol-feature-02-status-en.png)

**Dashboard.** Rearrange status, camera and controls. Actions depend on firmware and connection. On LAN, **Skip objects** skips single items during a print.

Camera up to 30 fps. HTTP MJPEG, RTSP and H.264 play directly. Other streams need ffmpeg (some Linux builds lack FLV). Set a stream in **Settings > Printing**.

![ACE slots](https://raw.githubusercontent.com/bloodf/kobracontrol/main/assets/orca-cloud/kobracontrol-feature-03-ace-en.png)

**ACE.** Check presets, feed or retract filament and link spools to Spoolman. Spoolman with HTTP Basic Auth works. Cloud and Rinkhals leave heating and ACE drying off. Rinkhals needs LAN mode to start a print.

![Files](https://raw.githubusercontent.com/bloodf/kobracontrol/main/assets/orca-cloud/kobracontrol-feature-04-files-en.png)

**Files.** Review file and material warnings before starting. Rinkhals picks its own slots. On cloud, check the selected storage.

## Connections and privacy

Use a trusted network. LAN mode needs no Anycubic account. Spoolman and external cameras are optional. **Web access** is off by default and uses a token. It uses plain HTTP and listens only on this computer unless you pick another address. For remote access use a VPN.

**Anycubic Cloud** is off by default and uses an unofficial interface. Signing in stores tokens locally until sign-out. Cloud printing uploads the sliced file to Anycubic storage. The experimental cloud camera uses Agora. It needs WebRTC in OrcaSlicer's web view, which most Linux builds lack, and Web Crypto, which the Kobra Control tab on Windows lacks (there, try LAN mode, or OrcaSlicer's Device tab with printer agents off and the printer preset on the upload bridge; untested on Windows with a real camera), and does not work with Amazon Kinesis cameras. Read the risks in the README first.

No telemetry. Independent project, not made or supported by Anycubic. English, Português, Español, Deutsch, 简体中文, Polski, Русский.

## More plugins by bloodf

[Organizer](https://cloud.orcaslicer.com/p/5bf381fd42d4) · [Embedder](https://cloud.orcaslicer.com/p/58222d4f9e52) · [Print Calculator](https://cloud.orcaslicer.com/p/521c07cf6de2) · [Spooler](https://cloud.orcaslicer.com/p/50c35dcbd6f3) · [U1 Control](https://cloud.orcaslicer.com/p/55b8c347d443)

Source only · [Flashforge Control](https://github.com/bloodf/flashforgecontrol) · [Creality Control](https://github.com/bloodf/crealitycontrol)

[Source code](https://github.com/bloodf/kobracontrol) · GPL-3.0-only
```
