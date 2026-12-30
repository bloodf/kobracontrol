"""OrcaSlicer's model_id for an Anycubic printer model. The Device tab finds the printer's model by an exact match of
the preset's model_id (DeviceManager: printer_type == model.model_id) with what the agent announces. OrcaSlicer 2.5.x
profiles use the model's name ("Anycubic Kobra X"); OrcaSlicer main (2.6) renamed every one after vendor and model
("anycubic-anycubic-kobra-x", OrcaSlicer#18146). The same order of sources as U1 Control (u1control#196):

  1. the machine profile OrcaSlicer loaded (<data>/system/Anycubic/machine/<name>.json), then the bundled one
     (<resources>/profiles/Anycubic/machine/<name>.json)
  2. by OrcaSlicer's version: 2.6 or later, the renamed id
  3. the 2.5 id, the name itself

Only models OrcaSlicer has a machine profile for are renamed by version; any other name (the Kobra 4 has no profile)
is returned as it is, as before."""

import json
import os
import re

VENDOR = "Anycubic"
# The Anycubic models with a machine profile in OrcaSlicer 2.5.3 and on main (resources/profiles/Anycubic/machine).
WITH_PROFILE = ("Anycubic Kobra X", "Anycubic Kobra 3", "Anycubic Kobra 3 V2", "Anycubic Kobra 3 Max",
                "Anycubic Kobra 3 Max V2", "Anycubic Kobra S1", "Anycubic Kobra S1 Max", "Anycubic Kobra 2 Pro",
                "Anycubic Kobra 2 Plus", "Anycubic Kobra 2 Max")
_MODEL_ID = re.compile(r"[A-Za-z0-9_. -]{1,128}")
MAX_PROFILE = 256 * 1024


def profile_path(name):
    return os.path.join(VENDOR, "machine", name + ".json")


def profile_model_id(path):
    """The model_id in a machine profile file; "" when it can't be read or holds no usable id."""
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_PROFILE + 1)
        data = json.loads(raw) if len(raw) <= MAX_PROFILE else None
    except (OSError, ValueError):
        return ""
    value = data.get("model_id") if isinstance(data, dict) else None
    value = value.strip() if isinstance(value, str) else ""
    return value if _MODEL_ID.fullmatch(value) else ""


def renamed(name):
    """The 2.6 id: vendor and model name, lower case, runs of other characters as one "-"."""
    return "-".join(re.sub(r"[^a-z0-9]+", "-", part.lower()).strip("-") for part in (VENDOR, name))


def version_model_id(name, version):
    """By OrcaSlicer's version ("2.6.0-dev" and later: renamed); "" when the version can't be read or the model has
    no OrcaSlicer profile."""
    m = re.match(r"\s*(\d+)\.(\d+)", str(version or ""))
    if not m or name not in WITH_PROFILE:
        return ""
    return renamed(name) if (int(m[1]), int(m[2])) >= (2, 6) else name


def from_profiles(name, profile_dirs):
    if name not in WITH_PROFILE:   # a printer-reported name is never joined into a path
        return ""
    for folder in profile_dirs:
        found = profile_model_id(os.path.join(folder, profile_path(name))) if folder and name else ""
        if found:
            return found
    return ""


def model_id(name, profile_dirs=(), version=""):
    """The model_id OrcaSlicer uses for model `name` (see the module docstring)."""
    return from_profiles(name, profile_dirs) or version_model_id(name, version) or name
