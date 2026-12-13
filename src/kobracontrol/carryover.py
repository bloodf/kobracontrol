"""Saved settings carried over to a new storage folder. Free of the `orca` module.

OrcaSlicer keys a plugin's storage folder by its install (PluginManager::get_storage_dir): plugin_data/<wheel file
stem> for a file install, so a second download saved as "kobracontrol_any (1).whl" gets a new one, and
plugin_data/_subscribed/<Orca account>/<listing id> for Orca Cloud. A new key starts empty and Kobra Control looked
like a new install: every printer had to be added again. A storage folder with no settings.json takes the files of
the newest earlier Kobra Control folder under the same plugin_data, once, before anything else is written there.
A file install also takes an Orca Cloud install's printers (moving back to a sideloaded wheel), but only its
SHARED_FILES: its folder is not keyed by Orca account, so it never takes an Anycubic sign-in or a bridge key."""

import json
import os
import shutil

MARKERS = ("kobracontrol-icon.png", "kobracontrol.svg", "addresses.json", "tls")   # a folder only Kobra Control writes
FILES = ("settings.json", "addresses.json", "cloud.json", "bridge_key.txt", "wizard.json")
SHARED_FILES = ("settings.json", "addresses.json", "wizard.json")   # no cloud.json (Anycubic sign-in), no bridge_key.txt
SUBSCRIBED = "_subscribed"
PLUGIN_DATA = "plugin_data"


def _plugin_data(folder):
    """The plugin_data folder above a storage folder; "" when it is not under one."""
    parts = os.path.abspath(folder).split(os.sep)
    if PLUGIN_DATA not in parts:
        return ""
    return os.sep.join(parts[:len(parts) - parts[::-1].index(PLUGIN_DATA)])


def _subdirs(path):
    try:
        return [os.path.join(path, n) for n in os.listdir(path) if os.path.isdir(os.path.join(path, n))]
    except OSError:
        return []


def _candidates(base, folder):
    """(storage folder, files it may give) for each folder `folder` may take settings from: file installs
    (plugin_data/<key>) give FILES. An Orca Cloud folder (_subscribed/<account>/<key>) takes that same account's folders
    with FILES; another Orca account's folder is never read, it holds that account's Anycubic sign-in. A file install
    takes Orca Cloud folders' SHARED_FILES only when one Orca account has Kobra Control there: OrcaSlicer doesn't tell
    a plugin who is signed in, so with two accounts it doesn't guess."""
    rel = os.path.relpath(os.path.abspath(folder), base).split(os.sep)
    for path in _subdirs(base):
        if os.path.basename(path) != SUBSCRIBED:
            yield path, FILES
        elif len(rel) == 3 and rel[0] == SUBSCRIBED:
            yield from ((p, FILES) for p in _subdirs(os.path.join(path, rel[1])))
        elif len(rel) == 1:
            accounts = [[p for p in _subdirs(a) if _saved(p) is not None] for a in _subdirs(path)]
            accounts = [found for found in accounts if found]
            if len(accounts) == 1:
                yield from ((p, SHARED_FILES) for p in accounts[0])


def _saved(folder):
    """mtime of a Kobra Control settings.json that holds a printer, else None."""
    if not any(os.path.exists(os.path.join(folder, m)) for m in MARKERS):
        return None
    path = os.path.join(folder, "settings.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        stamp = os.path.getmtime(path)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not (data.get("printers") or data.get("host") or data.get("cloud_printer")):
        return None
    return stamp


def recover(folder, log=print):
    """Copy the newest earlier Kobra Control folder's files into `folder` when it has no settings.json yet. Returns
    the folder copied from, "" when nothing was."""
    base = _plugin_data(folder) if folder else ""
    if not base or os.path.exists(os.path.join(folder, "settings.json")):
        return ""
    own = os.path.normcase(os.path.abspath(folder))
    found = [(stamp, path, files) for path, files in _candidates(base, folder)
             if os.path.normcase(os.path.abspath(path)) != own for stamp in [_saved(path)] if stamp is not None]
    if not found:
        return ""
    found.sort(key=lambda f: (f[0], f[1]), reverse=True)
    _, source, given = found[0]
    # an Orca Cloud folder gives a file install only SHARED_FILES: the sign-in and the key it keeps back come from
    # the newest earlier file install instead (wheel, Orca Cloud, wheel again), never from another account
    rest = next((path for _, path, files in found if files is FILES), "")
    os.makedirs(folder, exist_ok=True)
    for name in FILES:   # settings.json first: the printers are what a copy cut short must not lose
        path = source if name in given else rest
        if path and os.path.isfile(os.path.join(path, name)) and not os.path.exists(os.path.join(folder, name)):
            shutil.copy2(os.path.join(path, name), os.path.join(folder, name))
    log("kobracontrol: settings carried over from an earlier install (%s)" % os.path.basename(source))
    return source
