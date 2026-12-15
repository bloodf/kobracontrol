"""Kobra Control's start wizard (ui-foundation wizard.py): the steps as data and the plugin actions they run. Free of
the `orca` module; plugin.py wires it to the host, the service and the settings.

The first choice is how Kobra Control reaches the printer: over the local network (LAN mode) or through Anycubic Cloud.
The steps are the same for both (the wizard has no branches): the sign-in step signs in to the cloud and says it is not
needed over the network, and the printer list shows the printers found on the network and, while signed in, the
account's printers. Every printer picked is a saved printer (Settings > Printers), so the printer select switches
between them alike.

Every text goes through tr(), so the guide is built in the plugin's language when it opens (spec())."""

import ipaddress
import re

import cloud
import locate
import settings
from i18n import lazy, tr

VERSION = 2   # a higher version opens the guide once more for those who finished or skipped this one
LAN, CLOUD = "lan", "cloud"
CLOUD_CHANGED = lazy("The Anycubic account or printer list changed. Refresh the list and choose again.")
BROWSER_FAILED = lazy("The browser didn't open. Copy this address into your browser to sign in. %s")
SIGN_IN = "https://%s%s?" % (cloud.AUTH_HOST, cloud.AUTH_PATH)   # the only destination, as ui CloudSettings.vue checks it


def spec():
    return {"id": "kobracontrol", "version": VERSION, "title": tr("Set up Kobra Control"), "steps": [
        {"id": "welcome", "kind": "info", "title": tr("Welcome"),
         "body": [tr("Kobra Control runs your Anycubic printer from OrcaSlicer: its status, camera, ACE slots and "
                     "files, and Print and Send from OrcaSlicer."),
                  tr("It reaches the printer over your local network (LAN mode), or through Anycubic Cloud for "
                     "printers without LAN mode. This takes a minute.")]},
        {"id": "connect", "kind": "form", "title": tr("Connection"), "load": "connection_values",
         "save": "save_connection",
         "body": tr("LAN mode is faster and works without the internet: turn it on at the printer (Settings > Network "
                    "> LAN mode). Anycubic Cloud goes through Anycubic's servers with your Anycubic account; you can "
                    "use both and switch between the printers later."),
         "fields": [{"key": "how", "kind": "select", "label": tr("Reach the printer"), "value": LAN,
                     "options": [{"value": LAN, "label": tr("Local network (LAN mode)")},
                                 {"value": CLOUD, "label": "Anycubic Cloud"}]}]},
        {"id": "account", "kind": "form", "title": tr("Anycubic account"), "load": "account_values", "save": "sign_in",
         "action": "open_sign_in",
         "body": tr("Anycubic Cloud only: first sign in on Anycubic's page: open it with the button below, or copy its "
                    "link into your browser. When the page after signing in cannot load, copy its full "
                    "https://login/?code= address (not the sign-in link), paste it here and press Next. If that page "
                    "loads, do not paste its address: sign in again. Over the local network, press Next."),
         "fields": [{"key": "token", "kind": "text", "label": tr("Address after signing in"),
                     "placeholder": "https://login/?code=…",
                     "help": tr("The whole address or just its code works, and so does a token (starts with eyJ).")}]},
        {"id": "find", "kind": "scan", "title": tr("Find your printer"),
         "body": tr("The printers in LAN mode on this network and, when signed in, your Anycubic account's printers "
                    "are listed. Pick yours, or type its address."),
         "action": "find_printers", "save": "use_printer",
         "manual": {"label": tr("Printer address"), "placeholder": "192.0.2.10"}},
        {"id": "test", "kind": "check", "title": tr("Check the printer"), "action": "check_printer", "optional": True,
         "body": tr("Kobra Control reaches the printer and reads its status. Nothing on the printer changes.")},
        {"id": "send", "kind": "form", "title": tr("Print and Send"), "load": "bridge_values", "save": "save_bridge",
         "body": tr("OrcaSlicer's Print and Send reach the printer through Kobra Control's upload bridge. When you "
                    "select your Kobra printer preset, Kobra Control fills in its print host; save the preset then."),
         "fields": [{"key": "bridge", "kind": "switch", "label": tr("Accept Print and Send from OrcaSlicer")}]},
        {"id": "spools", "kind": "companions", "title": tr("Spools"), "ids": ["spooler"],
         "body": tr("Spooler shows your Spoolman spools and links them to the slots. To use Spoolman without it, "
                    "set its address in Settings > Spoolman.")},
        {"id": "done", "kind": "done", "title": tr("All set"),
         "body": tr("Open the Kobra Control tab to see your printer. You can change all of this later in Settings, "
                    "and open this guide again there or from Plugins > Run.")}]}


def _ok(text="", **data):
    return {"ok": True, "text": text, "data": data}


def _fail(text, **data):
    return {"ok": False, "text": text, "data": data}


def _values(args):
    return args.get("values") if isinstance(args.get("values"), dict) else {}


def chosen_host(args):
    """The address use_printer saves: the picked item's, else the typed one; "" when it is not four numbers (a cloud
    printer's item has no address)."""
    item = args.get("item") if isinstance(args.get("item"), dict) else {}
    host = str(item.get("id") or args.get("typed") or "").strip()
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        return ""
    return host


def use_saved(store, host="", cloud_id="", name=""):
    """Make this printer the one in use. A saved one (same address or cloud printer) is picked; another joins Settings >
    Printers. With nothing saved, a LAN address is the one printer's address, as before Settings > Printers."""
    cfg = store.effective()
    printers = list(cfg["printers"])
    same = next((p for p in printers if (cloud_id and p["cloud"] == cloud_id)
                 or (host and not cloud_id and settings.host_key(p["host"]) == settings.host_key(host))), None)
    if same is not None:
        store.update({"active_printer": same["id"]}, select=True)
    elif printers or cloud_id:
        entry = {"id": settings.new_id(printers), "name": settings.printer_label(name), "host": host, "cloud": cloud_id}
        store.update({"printers": printers + [entry], "active_printer": entry["id"]},
                     guard=settings.printer_guard(cfg, full=True))
    else:
        store.update({"host": host}, guard=settings.printer_guard(cfg))


def actions(store, search=None, check=None, on_saved=None, account=None, current=None, on_cloud=None):
    """{name: function(args) -> {"ok", "text", "data"}} for spec(). store: settings.Store; search() -> [(ip, headers)]
    (locate.search); check(host) -> [(label, ok, detail)]; on_saved(): the printer in use changed. account: the
    service's cloud commands (cmd_cloud_state, cmd_cloud_sign_in, cmd_cloud_printers); current() -> the
    address or "cloud:<id>" in use; on_cloud(): the cloud was just turned on (plugin.sync_cloud)."""
    search = search or locate.search
    current = current or (lambda: store.effective().get("host") or "")
    chosen = {}   # the connection step's "how": LAN skips the sign-in although the cloud is on from before (KBR-010)

    def saved():
        if on_saved:
            on_saved()
        return _ok()

    def on_the_cloud():
        return bool(store.effective()["cloud_enabled"]) and account is not None

    def connection_values(args):
        return _ok(values={"how": CLOUD if store.effective()["cloud_enabled"] else LAN})

    def save_connection(args):
        """Anycubic Cloud turns the cloud on; LAN mode leaves it as it is (printers of both kinds can be saved)."""
        chosen["how"] = _values(args).get("how")
        if chosen["how"] == CLOUD:
            store.update({"cloud_enabled": True})
            if on_cloud:
                on_cloud()
        return _ok()

    def sign_in_link():
        """The account step's link: Anycubic's sign-in page for the cloud when the account must sign in, else None. Read
        fresh each time (the state changes after a sign-in); never stored, logged or taken from the page."""
        if not on_the_cloud() or chosen.get("how") == LAN:
            return None
        try:
            state = account.cmd_cloud_state()
        except Exception:
            return None
        url = state.get("login_url")
        if state.get("signed_in") or not isinstance(url, str) or not url.startswith(SIGN_IN) \
                or not re.fullmatch(r"[!-~]+", url):
            return None
        return {"url": url, "open": tr("Open Anycubic sign-in"), "copy": tr("Copy link"), "copied": tr("Link copied"),
                "manual": tr("The link is selected. Copy it with Ctrl+C (Windows) or Cmd+C (Mac).")}

    def account_values(args):
        link = sign_in_link()
        return _ok(values={"token": ""}, **({"link": link} if link else {}))

    def open_sign_in(args):
        """The Open button. plugin.guide_before opened the page for this click on the UI thread (or not: denied); only
        its answer is read here, never an address or page from the guide's page. Saves and checks nothing."""
        page, link = args.get("sign_in_page"), sign_in_link()
        if link is None or not isinstance(page, dict):
            return _fail(tr("Anycubic's sign-in page is not available now."), link=link)
        if page.get("opened") is True:
            return _ok(tr("Anycubic's sign-in page opened in your browser."), link=link)
        return _fail((tr(BROWSER_FAILED) % "").strip(), link=link)

    def sign_in(args):
        """Use the browser when the field is empty. Only the explicit Settings import may read Slicer Next."""
        if not on_the_cloud() or chosen.get("how") == LAN:
            return _ok()
        token = str(_values(args).get("token") or "").strip()
        try:
            if token:
                account.cmd_cloud_sign_in(token)
                return _ok()
            state = account.cmd_cloud_state()
            if state["signed_in"]:
                return _ok()
        except Exception as e:   # the service's own words: what to do next
            return _fail(str(e))
        url = state.get("login_url", "")
        opener = getattr(account, "cmd_cloud_open_sign_in", None)
        page = args.get("sign_in_page") if isinstance(args, dict) else None
        # The UI thread (plugin.guide_before) already tried the browser. Never repeat a denied launch.
        if not isinstance(page, dict) and opener:
            try:
                page = opener()
            except Exception:   # the address below still works by hand
                pass
        page = page if isinstance(page, dict) else {}
        launch = tr("Anycubic's sign-in page opened in your browser. You can also open %s") if page.get("opened") is True \
            else tr(BROWSER_FAILED)
        return _fail(launch % (page.get("url") or url) + "\n" +
                     tr("After signing in, copy the full https://login/?code= address only if the page cannot load. "
                        "Paste it here and press Next. If the page loads, do not paste the address. Sign in again."))

    def cloud_owner():
        return getattr(getattr(account, "cloud", None), "identity", None)

    def cloud_items():
        if not on_the_cloud() or not account.cmd_cloud_state()["signed_in"]:
            return []
        return [{"id": cloud.HOST_PREFIX + p["id"], "label": p["name"] or p["model"] or tr("Anycubic printer"),
                 "detail": " · ".join(x for x in (p["model"], "Anycubic Cloud") if x)}   # a name: not translated
                for p in account.cmd_cloud_printers()]

    def find_printers(args):
        chosen.pop("owner", None)
        try:
            items = [{"id": ip, "label": headers.get("SERVER") or tr("Anycubic printer"), "detail": ip}
                     for ip, headers in search()]
            lan_error = ""
        except OSError as e:   # no multicast here (firewall, VPN): the account's cloud printers still show
            items, lan_error = [], str(e)
        try:
            owner = cloud_owner() if on_the_cloud() else None
            rows = cloud_items()
            if rows:
                if owner is not cloud_owner():
                    return _fail(tr(CLOUD_CHANGED), items=items)
                chosen["owner"] = owner
                items += rows
        except Exception as e:   # the network's printers still show
            return _fail(str(e), items=items)
        if not items and on_the_cloud() and chosen.get("how") != LAN:
            # The foundation shows scan advice only with a failed result. Manual entry and Search again stay available.
            return _fail(tr("Check that you signed in to the right Anycubic account, registered the printer there "
                            "and turned off LAN mode. Then search again."), items=[])
        return _ok("" if items else lan_error or tr("No printer answered. Check that LAN mode is on, or type its address."),
                   items=items)

    def use_printer(args):
        item = args.get("item") if isinstance(args.get("item"), dict) else {}
        cloud_id = cloud.printer_id(str(item.get("id") or ""))
        if cloud_id:
            if account is not None:
                try:
                    if "owner" not in chosen or chosen["owner"] is not cloud_owner():
                        return _fail(tr(CLOUD_CHANGED))
                    row = next((p for p in cloud_items() if p["id"] == item["id"]), None)
                    if not row or chosen["owner"] is not cloud_owner():
                        return _fail(tr(CLOUD_CHANGED))
                    item = row
                except Exception as e:
                    return _fail(str(e))
            use_saved(store, cloud_id=cloud_id, name=item.get("label") or "")
            return saved()
        host = chosen_host(args)
        if not host:
            return _fail(tr("Type the printer's address as four numbers, like 192.168.1.50."))
        use_saved(store, host=host, name=item.get("label") or "")
        return saved()

    def check_printer(args):
        host = current()
        if not host:
            return _fail(tr("No printer chosen yet."), rows=[{"label": tr("Printer"), "ok": False,
                                                                 "detail": tr("No printer chosen yet.")}])
        rows = [{"label": label, "ok": bool(ok), "detail": detail} for label, ok, detail in check(host)]
        return {"ok": all(r["ok"] for r in rows), "text": "", "data": {"rows": rows}}

    def bridge_values(args):
        return _ok(values={"bridge": bool(store.effective()["bridge_enabled"])})

    def save_bridge(args):
        store.update({"bridge_enabled": _values(args).get("bridge") is True})
        return _ok()

    return {"connection_values": connection_values, "save_connection": save_connection,
            "account_values": account_values, "sign_in": sign_in, "open_sign_in": open_sign_in, "find_printers": find_printers,
            "use_printer": use_printer, "check_printer": check_printer, "bridge_values": bridge_values,
            "save_bridge": save_bridge}
