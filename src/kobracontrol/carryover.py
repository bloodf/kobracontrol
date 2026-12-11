"""Saved settings carried over to a new storage folder. Free of the `orca` module.

OrcaSlicer keys a plugin's storage folder by its install (PluginManager::get_storage_dir): plugin_data/<wheel file
stem> for a file install, so a second download saved as "kobracontrol_any (1).whl" gets a new one, and
plugin_data/_subscribed/<Orca account>/<listing id> for Orca Cloud. A new key starts empty and Kobra Control looked
like a new install: every printer had to be added again. A storage folder with no settings.json takes the files of
the newest earlier Kobra Control folder under the same plugin_data, once, before anything else is written there."""

import json
import os
import shutil

MARKERS = ("kobracontrol-icon.png", "kobracontrol.svg", "addresses.json", "tls")   # a folder only Kobra Control writes
FILES = ("settings.json", "addresses.json", "cloud.json", "bridge_key.txt", "wizard.json")
SUBSCRIBED = "_subscribed"
PLUGIN_DATA = "plugin_data"


def _plugin_data(folder):
    """The plugin_data folder above a storage folder; "" when it is not under one."""
    parts = os.path.abspath(folder).split(os.sep)
    if PLUGIN_DATA not in parts:
        return ""
    return os.sep.join(parts[:len(parts) - parts[::-1].index(PLUGIN_DATA)])


def _candidates(base):
    """Every storage folder under plugin_data: <key> and _subscribed/<account>/<key>."""
    def subdirs(path):
        try:
            return [os.path.join(path, n) for n in os.listdir(path) if os.path.isdir(os.path.join(path, n))]
        except OSError:
            return []
    for path in subdirs(base):
        if os.path.basename(path) == SUBSCRIBED:
            for account in subdirs(path):
                yield from subdirs(account)
        else:
            yield path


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
    found = [(stamp, path) for path in _candidates(base) if os.path.normcase(os.path.abspath(path)) != own
             for stamp in [_saved(path)] if stamp is not None]
    if not found:
        return ""
    source = max(found)[1]
    os.makedirs(folder, exist_ok=True)
    for name in FILES:   # settings.json last: a copy cut short leaves the folder fresh, to be tried again
        if name != "settings.json" and os.path.isfile(os.path.join(source, name)):
            shutil.copy2(os.path.join(source, name), os.path.join(folder, name))
    shutil.copy2(os.path.join(source, "settings.json"), os.path.join(folder, "settings.json"))
    log("kobracontrol: settings carried over from an earlier install (%s)" % os.path.basename(source))
    return source
