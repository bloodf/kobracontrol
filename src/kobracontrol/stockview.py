"""Spooler's stock in the Kobra Control tab: the list Spooler publishes, and linking one of its spools to a
slot. Every printer command still goes through kobracontrol's own service for the printer the page shows;
Spooler only supplies the list. Free of the `orca` module."""

import peers
from i18n import lazy, tr

STOCK_CHANGED = lazy("Spooler's stock list changed since this one was shown; nothing was written. Pick the spool again.")
OWN_KEY = "spoolman:"   # the key of Kobra Control's own Spoolman list (own_stock), followed by its Spoolman address


def _int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _assign_args(slot, spool_id, key):
    if not _int(slot) or slot < 0:
        raise ValueError(tr("no slot chosen"))
    if not _int(spool_id) or spool_id <= 0:
        raise ValueError(tr("no spool chosen"))
    if not isinstance(key, str) or not key:
        raise ValueError(tr(STOCK_CHANGED))
    return slot, spool_id, key


class StockMixin:
    """For service.Service: needs lock, bindings, spools, _snapshot() and _ctx() (both return a tuple whose last
    item is the target: .spoolman_url, .spoolman_report_usage; None without a printer), cmd_spools() (fills
    self.spools with spoolman.spool_view dicts from a fresh read) and cmd_bind_spool(slot, spool_id).
    `peers` is a peers.SpoolerLink, set by the plugin (None outside OrcaSlicer: no Spooler to find)."""

    peers = None

    def links_changed(self):
        if self.peers is not None:
            self.peers.links_changed()

    def tell_printer(self, target):
        """Publish the shown printer's address and link name, so Spooler links its slots by that name."""
        if self.peers is not None and target is not None:
            self.peers.set_printer(target.host, target.name)

    def want_stock(self, refresh=False):
        if self.peers is not None:
            self.peers.want_stock(refresh)

    @staticmethod
    def _usage_owner(target):
        """Who records this printer's filament use in Spoolman, for the stock view's note: "kobracontrol", "off"
        (the setting), "spooler" (Spooler books it in the same Spoolman, so Kobra Control does not)."""
        if target is None:
            return "unknown"
        if target.spoolman_report_usage:
            return "kobracontrol"
        return "spooler" if getattr(target, "own_report_usage", False) else "off"

    @staticmethod
    def _origin_check(target, spooler_origin):
        """True: the Spoolman set here is Spooler's; False: a different one; None: can't tell; "fallback": none is
        set here, so Spooler's is used (the same one by construction, which is not a comparison)."""
        own = getattr(target, "own_spoolman_url", getattr(target, "spoolman_url", "")) if target is not None else ""
        if target is not None and not own and spooler_origin and target.spoolman_url:
            return "fallback"
        mine = peers.normalize_origin(own) if target else ""
        if not mine or not spooler_origin:
            return None
        return mine == spooler_origin

    def cmd_stock(self, refresh=False):
        """Spooler's state and stock list, with what this printer needs to use it."""
        if self.peers is None:
            spooler = {"state": "absent", "text": tr(peers.STATE_TEXT["absent"]), "detail": "", "version": "",
                       "session": "", "origin": ""}
            return {"spooler": spooler, "stock": {**peers.parse_stock(None, None), "state": "unavailable",
                                                  "text": spooler["text"]},
                    "same_spoolman": None, "usage": "unknown", "bindings": {}}
        self.want_stock(bool(refresh))
        target = self._snapshot()[-1]
        spooler, stock = self.peers.stock()
        with self.lock:
            bindings = {str(k): v for k, v in self.bindings.items()}
        stock = self._with_bound(stock)
        return {"spooler": {k: v for k, v in spooler.items() if k != "session"}, "stock": stock,
                "same_spoolman": self._origin_check(target, spooler["origin"]) if spooler["state"] == "active" else None,
                "usage": self._usage_owner(target), "bindings": bindings}

    def _with_bound(self, stock):
        with self.lock:
            by_spool = {v: k for k, v in sorted(self.bindings.items(), reverse=True)}   # lowest slot wins a tie
        return {**stock, "rows": [{**r, "bound_slot": by_spool.get(r["id"])} for r in stock["rows"]]}

    def own_stock(self, target, refresh=False):
        """Kobra Control's own Spoolman spools as a stock list (source "spoolman"), for when Spooler shares none: not
        installed, stopped, or a version that publishes its list only for u1control. None without a Spoolman address
        or when Spoolman can't be read. refresh (the Stock tab's Refresh): Spoolman is read again, the list held kept
        when that fails."""
        if target is None or not target.spoolman_url:
            return None
        with self.lock:
            spools = list(self.spools)
        if refresh or not spools:
            # ponytail: an empty Spoolman is read again on every stock poll (5 s); a "read once" flag if that matters
            try:
                self.cmd_spools()
            except Exception:
                if not spools:
                    return None
            else:
                with self.lock:
                    spools = list(self.spools)
        origin = peers.normalize_origin(target.spoolman_url)
        rows = [{"id": sp["id"], "filament_id": sp.get("filament_id"), "name": sp.get("name") or "",
                 "vendor": sp.get("vendor") or "Generic", "material": sp.get("material") or "",
                 "location": sp.get("location") or "", "colour": sp.get("colour"), "colours": sp.get("colours") or [],
                 "remaining": sp.get("remaining"), "initial": sp.get("initial"), "low": False, "use_first": False}
                for sp in spools if not sp.get("archived")]
        return self._with_bound({**peers.parse_stock(None, None), "state": "ok", "code": "own", "text": "",
                                 "rows": rows, "key": OWN_KEY + origin, "origin": origin, "source": "spoolman"})

    def _current_row(self, key, spool_id):
        if self.peers is None:
            raise ValueError(tr(peers.STATE_TEXT["absent"]))
        spooler, stock = self.peers.stock()
        if spooler["state"] != "active":
            raise ValueError(tr(spooler["text"]))
        if stock["key"] != key:
            raise ValueError(tr(STOCK_CHANGED))
        row = next((r for r in stock["rows"] if r["id"] == spool_id), None)
        if row is None:
            raise ValueError(tr("The spool is no longer in Spooler's stock list; nothing was written."))
        return spooler, row

    def cmd_stock_assign(self, slot, spool_id, key):
        """Link a spool picked from Spooler's list to a slot of the printer this request was made for.
        Checked first: Spooler still runs with the list the page showed, both plugins use the same Spoolman,
        and kobracontrol's own Spoolman read finds that spool with the same filament. Then the normal bind."""
        slot, spool_id, key = _assign_args(slot, spool_id, key)
        target = self._ctx()[-1]
        if key.startswith(OWN_KEY):   # from own_stock: Kobra Control's own Spoolman, nothing of Spooler's to check
            if target is None or key != OWN_KEY + peers.normalize_origin(target.spoolman_url):
                raise ValueError(tr(STOCK_CHANGED))
            return self.cmd_bind_spool(slot, spool_id)
        spooler, row = self._current_row(key, spool_id)
        if self._origin_check(target, spooler["origin"]) is False:
            raise ValueError(tr("Kobra Control's Spoolman (%s) isn't the one Spooler uses (%s); nothing was written. "
                             "Set the same Spoolman address in both.") % (peers.normalize_origin(target.spoolman_url),
                                                                         spooler["origin"]))
        self.cmd_spools()   # kobracontrol's own, fresh read of the spool it will write
        with self.lock:
            mine = next((s for s in self.spools if s["id"] == spool_id), None)
        if mine is None:
            raise ValueError(tr("The spool isn't in the Spoolman Kobra Control reaches; nothing was written. "
                             "Do both plugins use the same Spoolman?"))
        if row["filament_id"] is not None and mine.get("filament_id") != row["filament_id"]:
            raise ValueError(tr("The spool holds another filament in the Spoolman Kobra Control reaches than in "
                             "Spooler's list; nothing was written. Do both plugins use the same Spoolman?"))
        self._current_row(key, spool_id)   # Spooler didn't restart or change source during the read
        return self.cmd_bind_spool(slot, spool_id)
