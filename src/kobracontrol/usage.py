"""Filament use of the prints kobracontrol sent, waiting to be booked in Spoolman. Free of the `orca` module.

A job is identified by printer (normalized address) and file path, plus an id of its own. It is booked once its
printer reports that same file printing and then finished (`kobra.State.view()` states "printing"/"paused",
then "finished"; "cancelled" and "error" book nothing). The service feeds every status sample to
UsageMixin.track(); every decision is taken under one lock, so only one thread books a job. Spoolman's "use"
call adds weight: a call that fails may or may not have been applied, so it is never repeated by itself; it is
listed as unconfirmed instead.

Jobs are kept in a file in the plugin's storage folder (LedgerStore), rewritten whole after every change, so
closing OrcaSlicer no longer forgets them. A slot's use is saved as "sending" before its Spoolman call: one
still "sending" when the file is read again (OrcaSlicer closed or crashed during the call) may have been
applied, so it becomes unconfirmed, never sent again. A job that had been seen printing is only booked after
the restart if kobracontrol sees it printing again; seen finished, or another file, it is unconfirmed (it
can't tell that print from a later one).
"""

import contextlib
import json
import math
import os
import threading
import time
import uuid
import weakref

import ace
import filelock
from filmatch import _replace   # os.replace retried while Windows refuses it to a reader
import settings
import spoolman as sm
from i18n import lazy, tr

JOB_TTL = 3 * 24 * 3600.0       # a job that never finishes is dropped after this long
RETRY_AFTER = 60.0              # slots not yet attempted (Spoolman unreachable before any write) retry after this
MAX_UNCONFIRMED = 20
MAX_ACKNOWLEDGED = 50           # entries the user marked as checked in Spoolman, kept for audit
MAX_JOBS = 200
LEDGER_VERSION = 1
LANDED = 0.05   # g: Spoolman keeps used weight in floats; a booking's grams are sent rounded to 0.01 g
GONE = lazy("That unconfirmed entry is no longer listed; nothing was changed.")
NO_RETRY = lazy("Kobra Control can't tell whether this use reached Spoolman, so it won't send it again. Check the spool "
                "in Spoolman, then mark it as checked.")
NO_ANSWER = lazy("Spoolman did not answer (%s), so Kobra Control can't tell whether it recorded this use and won't send "
                 "it again. Check the spool in Spoolman, then mark it as checked.")
STILL_UNSURE = lazy("Spoolman may not have recorded it: %s. Kobra Control checks Spoolman before it tries again, so "
                    "Try again can't book it twice.")
NOT_SENT = lazy("Nothing was sent: %s")
CHANGED = lazy("The spool's used weight changed in Spoolman since this use was sent, so Kobra Control can't tell whether "
               "it arrived and won't send it again. Check the spool in Spoolman, then mark it as checked.")
BUSY = lazy("Another OrcaSlicer window is working on this filament use; nothing was sent.")
MAX_MOVES = 8      # landing tokens an entry keeps (_shift): more than one save can fail in a row
BOOK_WAIT = 1.0    # s a booking waits for another window's Try again on the spool; then it is retried later
RETRY_WAIT = 30.0   # s another window's Try again may take (a Spoolman read and write)
# s after a call that may have landed before Try again sends it again: Spoolman may still apply a request whose answer
# was lost (a timeout), and with no idempotency key a resend before then could book it twice.
SETTLE = 120.0
TOO_SOON = lazy("Spoolman may still be recording the earlier attempt. Wait two minutes, then try again; nothing was sent.")
ACTIVE = ("printing", "paused")
CLOUD_PREFIX = "cloud:"         # cloud.HOST_PREFIX (not imported: cloud.py pulls in the connection stack)
COMPLETE = "finished"
FAILED = ("cancelled", "error")
ENDED = "ended"   # a cloud print that went free before it was near its end (UsageMixin._cloud_state)
TERMINAL = (COMPLETE, ENDED) + FAILED
CLOUD_DONE = 95   # % a cloud print had reached at its last poll to count as finished


def job_key(filename):
    """Normalized printer path of a job: 'gcodes/Dir/Part.GCode' and 'dir/part.gcode' match; folders count."""
    path = str(filename or "").replace("\\", "/").strip().strip("/").lower()
    return path[len("gcodes/"):] if path.startswith("gcodes/") else path


def printer_ident(host):
    """One spelling per printer address: '192.168.1.5' and 'http://192.168.1.5/' are the same printer."""
    text = str(host or "").strip().lower()
    text = text.split("://", 1)[-1]
    return text.split("/", 1)[0]


class Job:
    def __init__(self, host, path, per_slot, bindings=None, printer_name="", spoolman_url="", report=True,
                 now=None, job_id=None, others=()):
        self.id = job_id or uuid.uuid4().hex
        self.host, self.path = host, job_key(path)
        self.per_slot = dict(per_slot)             # slot -> grams still to book
        self.bindings = dict(bindings) if bindings else None   # slot -> spool id when sent, if known
        self.printer_name, self.spoolman_url, self.report = printer_name, spoolman_url, report
        self.others = list(others)                 # the other saved printers' names: their links never bind here
        self.created = time.time() if now is None else now
        self.armed = False        # seen printing this file after it was registered
        self.saw_other = False    # seen any other state or file after it was registered
        self.retry_at = None      # set when part of the job waits for a new attempt
        self.finished_at = None   # Unix seconds at the first confirmed finish, before any booking attempts
        self.model = ""
        self.restored = False     # read back from disk and not observed since
        self.sending = {}         # slot -> grams whose Spoolman call may be in flight
        self.booking = False      # taken out to be booked (still saved until that ends)
        self.claimed_by = None    # the Ledger (window) booking it, so another window sharing the file skips it

    @property
    def key(self):
        return (self.host, self.path)

    @property
    def finished_at(self):
        return self._finished_at

    @finished_at.setter
    def finished_at(self, value):
        # Spooler's import needs positive Unix seconds and Stats treats times from 32e9 on as unknown.
        self._finished_at = value if type(value) in (int, float) and 0 < value < 32e9 else None

    def to_dict(self):
        return {"id": self.id, "host": self.host, "path": self.path,
                "per_slot": {str(h): g for h, g in self.per_slot.items()},
                "bindings": None if self.bindings is None else {str(h): s for h, s in self.bindings.items()},
                "printer_name": self.printer_name, "others": self.others, "spoolman_url": self.spoolman_url, "report": self.report,
                "created": self.created, "armed": self.armed, "saw_other": self.saw_other, "retry_at": self.retry_at,
                **({"finished_at": self.finished_at} if self.finished_at is not None else {}),
                **({"model": self.model} if self.model else {}),
                "sending": {str(h): g for h, g in self.sending.items()}, "booking": self.booking,
                "claimed_by": self.claimed_by}

    @classmethod
    def from_dict(cls, d):
        """A job read back from disk; raises ValueError/TypeError/KeyError on a malformed entry."""
        slots = lambda m: {int(h): float(g) for h, g in (m or {}).items() if 0 <= int(h) < sm.MAX_SLOTS}  # noqa: E731
        bindings = d.get("bindings")
        job = cls(str(d["host"]), str(d["path"]), slots(d["per_slot"]),
                  {int(h): int(s) for h, s in bindings.items()} if isinstance(bindings, dict) else None,
                  str(d.get("printer_name") or ""), str(d.get("spoolman_url") or ""), bool(d.get("report", True)),
                  float(d["created"]), str(d["id"]), [str(o) for o in d.get("others") or ()])
        job.armed, job.saw_other = bool(d.get("armed")), bool(d.get("saw_other"))
        job.retry_at = float(d["retry_at"]) if d.get("retry_at") is not None else None
        job.finished_at = d.get("finished_at")
        if isinstance(d.get("model"), str):
            job.model = d["model"]
        job.sending = slots(d.get("sending"))
        job.booking = bool(d.get("booking"))
        job.claimed_by = d.get("claimed_by")
        job.restored = True
        return job


class LedgerStore:
    """The ledger file: {"version": 1, "jobs": [...], "unconfirmed": [...], "acknowledged": [...]}, replaced whole
    on every save. "acknowledged" (optional, older files have none) keeps unconfirmed entries the user marked as
    checked in Spoolman, with the time they did so: a local note only, nothing is sent to Spoolman for it."""

    def __init__(self, path, log=print):
        self.path, self.log = path, log

    def owner_path(self, owner):
        """The file a window holds while it lives (filelock.hold), so its booking claims are known to be live."""
        safe = "".join(c for c in str(owner) if c.isalnum())[:64] or "unknown"
        return os.path.join(os.path.dirname(self.path) or ".", "usage_owners", safe + ".lock")

    def prune_owners(self):
        """Remove the files of windows that are gone (nobody holds them)."""
        folder = os.path.dirname(self.owner_path("x"))
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for name in names:
            path = os.path.join(folder, name)
            if name.endswith(".lock") and not filelock.alive(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

    def load(self):
        """(jobs, unconfirmed, notice, acknowledged). A file that can't be read is set aside, never overwritten."""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return [], [], "", []
        except (OSError, ValueError) as e:
            return [], [], self._set_aside(tr("unreadable (%s)") % e), []
        if not isinstance(data, dict) or data.get("version") != LEDGER_VERSION:
            return [], [], self._set_aside(tr("of an unknown format")), []
        jobs, bad = [], 0
        for entry in data.get("jobs") if isinstance(data.get("jobs"), list) else []:
            try:
                jobs.append(Job.from_dict(entry))
            except (KeyError, TypeError, ValueError, AttributeError):
                bad += 1
        raw = data.get("unconfirmed") if isinstance(data.get("unconfirmed"), list) else []
        unconfirmed = [u for u in raw if isinstance(u, dict)]
        bad_entries = len(raw) - len(unconfirmed)
        acked = data.get("acknowledged") if isinstance(data.get("acknowledged"), list) else []
        acknowledged = [u for u in acked if isinstance(u, dict)][-MAX_ACKNOWLEDGED:]
        notes = []
        if bad:
            notes.append(tr("%d unreadable job(s) in %s were skipped") % (bad, self.path))
        if bad_entries:
            notes.append((tr("%d unreadable unconfirmed entry in %s was skipped; check Spoolman for prints that finished "
                             "meanwhile") if bad_entries == 1 else
                          tr("%d unreadable unconfirmed entries in %s were skipped; check Spoolman for prints that finished "
                             "meanwhile")) % (bad_entries, self.path))
        return jobs, unconfirmed[-MAX_UNCONFIRMED:], "; ".join(notes), acknowledged

    def read(self):
        """(jobs, unconfirmed, acknowledged) as the file holds them now, for merging a save with what another window
        wrote; nothing when there is no file. ValueError (why) when there is one that can't be read (save sets it
        aside)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return [], [], []
        except (OSError, ValueError) as e:
            raise ValueError(tr("unreadable (%s)") % e) from e
        if not isinstance(data, dict) or data.get("version") != LEDGER_VERSION:
            raise ValueError(tr("of an unknown format"))
        jobs = []
        for entry in data.get("jobs") if isinstance(data.get("jobs"), list) else []:
            try:
                jobs.append(Job.from_dict(entry))
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        entries = lambda k: [_with_id(u) for u in data.get(k) or () if isinstance(u, dict)] \
            if isinstance(data.get(k), list) else []  # noqa: E731
        return jobs, entries("unconfirmed"), entries("acknowledged")

    def _set_aside(self, why):
        aside = "%s.bad-%d" % (self.path, int(time.time()))
        try:
            _replace(self.path, aside)
        except OSError as e:
            return tr("the print ledger %s is %s and could not be moved aside (%s); it was not used") % (self.path, why, e)
        return tr("the print ledger was %s; it was kept as %s and not used. Check Spoolman for prints that "
                  "finished meanwhile.") % (why, aside)

    def save(self, jobs, unconfirmed, acknowledged=(), merge=None):
        """Raises OSError when the file can't be written. merge(jobs, unconfirmed, acknowledged) of the file as it is
        now returns what to write instead, read and written under the file lock other windows take too. Returns ""
        or, when that file couldn't be read, a notice: it was set aside and the given entries written unmerged."""
        folder = os.path.dirname(self.path) or "."
        os.makedirs(folder, exist_ok=True)
        tmp = filelock.tmp_name(self.path)
        notice = ""
        with filelock.locked(self.path) if merge is not None else contextlib.nullcontext():   # a merge reads too
            if merge is not None:
                try:
                    disk = self.read()
                except ValueError as e:   # never merged as "everything was removed" (KBR-012)
                    notice = self._set_aside(str(e))
                else:
                    jobs, unconfirmed, acknowledged = merge(*disk)
            doc = {"version": LEDGER_VERSION, "jobs": [j.to_dict() for j in jobs], "unconfirmed": unconfirmed,
                   "acknowledged": list(acknowledged)}
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(doc, f, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())
                _replace(tmp, self.path)
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
        return notice


class Ledger:
    def __init__(self, store=None):
        self.lock = threading.Lock()
        self.store = store
        self.jobs = {}
        self.unconfirmed = []     # [{"id", "at", "spool", "grams", "slot", "file", "error", "job", "printer", "spoolman"}]
        self.acknowledged = []    # the same entries plus "acknowledged_at", once the user checked them in Spoolman
        self.seen = {}            # host -> time.monotonic() of the last observation
        self._landings = []       # [(booking, used weight before it, token)] landed in Spoolman, not saved yet (_shift)
        self.save_error = ""
        self.restore_notice = ""
        self._lost = set()
        # Other windows share the file: a save merges with it. `_base` is what the file held at this Ledger's last
        # read or write (entry ids and each job's claim, retry time and remaining slots after completion).
        # `_held` tracks the ids this Ledger manages, so an entry it dropped stays dropped and a peer's is kept.
        self.owner = uuid.uuid4().hex
        self._close_owner = None
        self._base = {"jobs": {}, "unconfirmed": set(), "acknowledged": set()}
        self._held = {"jobs": set(), "unconfirmed": set(), "acknowledged": set()}
        self._recovering = {}   # provisional review id -> job until the interrupted slots are saved
        if store is not None:
            # Held while this window lives: another window sees its claims as live, never as left by a crash.
            store.prune_owners()
            self._owner_lock = filelock.hold(store.owner_path(self.owner))
            if self._owner_lock is not None:
                # Also release a standalone ledger or a partially constructed service that had no tracker.
                self._close_owner = weakref.finalize(self, self._owner_lock.close)
            jobs, self.unconfirmed, self.restore_notice, self.acknowledged = store.load()
            self._base = self._ids(jobs, map(_with_id, self.unconfirmed), self.acknowledged)
            self._held = {k: set(v) for k, v in self._base.items()}
            live = [j for j in jobs if j.claimed_by and filelock.alive(store.owner_path(j.claimed_by))]
            self._held["jobs"] -= {j.id for j in live}   # another live window is booking these: left to it, kept on disk
            for job in (j for j in jobs if j not in live):
                self._recover(job, job.sending)
                job.sending = {}
                job.claimed_by = None
                # Older bookings without a finish time still need their completion marker on the next restart.
                job.booking = job.booking and job.finished_at is None
                if job.per_slot:
                    self.jobs[job.id if self._finished(job) else job.key] = job
            self.unconfirmed = [_with_id(u) for u in self.unconfirmed[-MAX_UNCONFIRMED:]]
            self._save()

    @staticmethod
    def _finished(job):
        return job.finished_at is not None or job.booking or job.retry_at is not None

    def _recover(self, job, slots):
        """Move interrupted slots into review in the same save that removes them from the job."""
        for slot, grams in sorted(slots.items()):
            grams = job.per_slot.pop(slot, grams)
            if any(u.get("job") == job.id and u.get("slot") == slot for u in self.unconfirmed + self.acknowledged):
                continue   # older ledgers could retain the claim after review
            if len(self.unconfirmed) >= MAX_UNCONFIRMED:
                job.per_slot[slot] = grams
                continue
            entry = _unconfirmed(job, slot, grams, tr("OrcaSlicer closed while this was being recorded"))
            self._recovering[entry["id"]] = job
            self.unconfirmed.append(entry)

    def close(self):
        """Release this window's claim lock once its last booking has settled. Safe to repeat."""
        if self._close_owner is not None:
            self._close_owner()

    def _save(self, landed=None):   # caller holds self.lock (or is __init__)
        """Write the ledger, merged with what other windows saved meanwhile; False when it couldn't be (the change
        stays in memory, and is reported). Jobs another window removed or is booking are dropped here too, their
        ids left in self._lost. landed: (booking, used weight before it), a booking that is in Spoolman now: in the
        same write, the marks of other entries for its spool move up (_shift): this Ledger's at once, so they stay
        moved when the write fails (the booking is in Spoolman), and another window's ones in the merge, with their rev
        raised there (_stamped). A landing is applied again on every save until one is written."""
        self._lost = set()
        if landed is not None:   # kept until a save writes it (review r6): a failed one is applied again next time
            self._landings = self._landings + [(*landed, uuid.uuid4().hex)]
        self.unconfirmed = self._shift(self.unconfirmed)   # this Ledger's at once; the merge moves the file's copies
        if self.store is None:
            self._landings = []
            return True
        self._written = self._base
        try:
            notice = self.store.save(list(self.jobs.values()), self.unconfirmed, self.acknowledged, merge=self._merge)
        except OSError as e:
            self.save_error = tr("can't save the print ledger (%s); pending prints won't survive a restart") % e
            return False
        if notice:   # written unmerged: what this Ledger holds is what the file holds now
            self._written = self._ids(self.jobs.values(), self.unconfirmed, self.acknowledged)
        self._landings = []
        self._base = self._written
        self._recovering.clear()
        self.save_error = notice
        return True

    def _ids(self, jobs, unconfirmed, acknowledged):
        return {"jobs": {j.id: (j.claimed_by, j.retry_at, frozenset(j.per_slot) if self._finished(j) else None)
                         for j in jobs},
                "unconfirmed": {u.get("id") for u in unconfirmed},
                "acknowledged": {u.get("id") for u in acknowledged}}

    def _merge(self, disk_jobs, disk_unconfirmed, disk_acknowledged):   # caller holds self.lock and the file lock
        """What to write: this Ledger's entries, less those another window removed since this one last read the
        file (and jobs another window claimed for booking), plus the entries only another window has."""
        old = self._base
        self._base = self._ids(disk_jobs, disk_unconfirmed, disk_acknowledged)   # if the write fails
        theirs, base = self._base["jobs"], old["jobs"]
        # A peer may have claimed a job and put it back for retry or recovered it since our last read.
        taken = {i for i, (owner, _, remaining) in theirs.items()
                 if (owner not in (None, self.owner) or remaining is not None)
                 and (i not in self._held["jobs"] or theirs[i] != base.get(i))}
        self._lost = (base.keys() - theirs.keys()) | taken
        self.jobs = {k: j for k, j in self.jobs.items() if j.id not in self._lost}
        # Leave those jobs to the peer. A dead claim recovered at startup is still ours to remove.
        self._held["jobs"] -= taken
        self._held["jobs"] |= {j.id for j in self.jobs.values()}
        foreign = sorted((j for j in disk_jobs if j.id not in self._held["jobs"]), key=lambda j: j.created)
        # Only unfinished sends compete for a printer and path. Each finished print keeps its own booking or retry.
        newest = {}
        for j in foreign + list(self.jobs.values()):
            key = j.id if self._finished(j) else j.key
            if key not in newest or j.created > newest[key].created:
                newest[key] = j
        keep = {id(j) for j in newest.values()}
        dropped = {j.id for j in self.jobs.values() if id(j) not in keep}
        self._lost |= dropped
        self.jobs = {k: j for k, j in self.jobs.items() if j.id not in dropped}
        foreign = [j for j in foreign if id(j) in keep]
        if self._recovering:
            # Another window may have recovered (and even acknowledged) this slot between load and the file lock.
            pending = {(j.id, slot) for j in disk_jobs if j.id not in taken
                       for slot in j.sending.keys() | j.per_slot.keys()}
            occupied = set(self._base["unconfirmed"])
            occupied.update(u["id"] for u in self.unconfirmed if u["id"] not in self._recovering)
            reviews = []
            for u in self.unconfirmed:
                job = self._recovering.get(u["id"])
                if job is None:
                    reviews.append(u)
                elif (u["job"], u["slot"]) not in pending:
                    reviews.extend(v for v in disk_unconfirmed
                                   if v.get("job") == u["job"] and v.get("slot") == u["slot"])
                elif len(occupied) < MAX_UNCONFIRMED:
                    reviews.append(u)
                    occupied.add(u["id"])
                else:   # leave it pending until there is room, never evict another interrupted call
                    job.per_slot[u["slot"]] = u["grams"]
                    self.jobs[job.id] = job
            self.unconfirmed = reviews
        mine = list(self.jobs.values())
        jobs = foreign[max(0, len(foreign) + len(mine) - MAX_JOBS):] + mine
        self.unconfirmed, unconfirmed = (self._stamped(e, disk_unconfirmed) for e in self._merged(
            old, "unconfirmed", self.unconfirmed, disk_unconfirmed, MAX_UNCONFIRMED))
        self.acknowledged, acknowledged = self._merged(old, "acknowledged", self.acknowledged, disk_acknowledged,
                                                       MAX_ACKNOWLEDGED)
        self._written = self._ids(jobs, unconfirmed, acknowledged)
        return jobs, unconfirmed, acknowledged

    def _shift(self, entries):
        """`entries` with the marks moved for the bookings that landed and are not saved yet (review r4 C3, r5, r6):
        another entry for the same spool marked at the weight a booking started from would read its rise as its own
        landing, so its mark moves up by the booking's grams. Each entry once per landing, whichever copy (this
        Ledger's or the file's): the landing's token is kept in the entry ("moves")."""
        for booking, before, token in self._landings:
            def same(u):
                return (token not in (u.get("moves") or ()) and u.get("id") != booking["id"]
                        and u.get("spool") == booking["spool"] and u.get("spoolman") == booking["spoolman"]
                        and u.get("used_before") is not None and abs(u["used_before"] - before) <= LANDED)
            entries = [{**u, "used_before": round(u["used_before"] + float(booking["grams"]), 2),
                        "moves": ((u.get("moves") or [])[-(MAX_MOVES - 1):]) + [token]} if same(u) else u
                       for u in entries]
        return entries

    def _stamped(self, entries, disk):
        """`entries` moved (_shift), and those a landing not saved yet moved with a rev above the file's copy: another
        window's older copy then never overwrites the move, and a newer one there (a Try again's mark) was taken and
        moved instead of tied with (review r6)."""
        tokens, revs = {t for *_, t in self._landings}, {u["id"]: u.get("rev", 0) for u in disk}
        return [{**u, "rev": max(u.get("rev", 0), revs.get(u.get("id"), 0)) + 1}
                if tokens.intersection(u.get("moves") or ()) else u for u in self._shift(entries)]

    def _merged(self, old, kind, mine, disk, cap):
        """(this Ledger's entries still valid, entries to write) for the unconfirmed or acknowledged list."""
        on_disk, base = {u["id"]: u for u in disk}, old[kind]
        # an entry another window changed since (a Try again's new mark: its "rev") is taken from the file
        mine = [on_disk[u["id"]] if u.get("id") in on_disk and on_disk[u["id"]].get("rev", 0) > u.get("rev", 0) else u
                for u in mine if u.get("id") in on_disk or u.get("id") not in base]
        self._held[kind] |= {u.get("id") for u in mine}
        foreign = [u for u in disk if u["id"] not in self._held[kind]]
        return mine, (foreign + mine)[-cap:]

    def add(self, job):
        with self.lock:
            replaced = self.jobs.pop(job.key, None)
            self.jobs[job.key] = job
            if len(self.jobs) > MAX_JOBS:   # oldest first
                oldest = min(self.jobs, key=lambda k: self.jobs[k].created)
                self.jobs.pop(oldest)
            self._save()
            return replaced if replaced and replaced.id not in self._lost else None

    def pending(self):
        with self.lock:
            return list(self.jobs.values())

    def observe(self, host, state, filename, now=None):
        """Feed one print_stats sample of `host`. Returns [(job, outcome)] taken out of the ledger:
        "book" (printed and finished), "ambiguous" (finished but never seen printing, or seen printing before
        a restart and not since), "failed" (cancelled or error), "expired"."""
        now = time.time() if now is None else now
        path, out = job_key(filename), []
        with self.lock:
            self.seen[host] = time.monotonic()
            changed = bool(self._recovering)
            taken = []
            for key, job in list(self.jobs.items()):
                if job.host != host or job.retry_at is not None or job.claimed_by:
                    continue
                if job.restored and self._finished(job):
                    # A later print's status cannot describe this one. Save the remaining reviews with its removal.
                    if len(self.unconfirmed) < MAX_UNCONFIRMED:
                        self._recover(job, job.per_slot)
                        if not job.per_slot:
                            del self.jobs[key]
                        changed = True
                    continue
                before = (job.armed, job.saw_other, job.restored)
                # A local finish survives a failed claim save even if the printer has since moved on.
                outcome = "book" if job.finished_at is not None else _step(job, state, path, now)
                changed = changed or outcome is not None or before != (job.armed, job.saw_other, job.restored)
                if outcome:
                    del self.jobs[key]
                    if outcome == "book":   # stays saved until booked: a restart now leaves it unconfirmed
                        job.booking, job.claimed_by = True, self.owner
                        self.jobs[("booking", job.id)] = job
                    taken.append(key)
                    out.append((job, outcome))
            # a status sample every few seconds rewrites the file only when something changed; the save claims the
            # jobs to book (one another window removed or claimed first is skipped)
            if changed and not self._save():   # not saved: nothing is handed out; the next sample tries again
                for key, (job, outcome) in zip(taken, out):
                    self.jobs.pop(("booking", job.id), None)
                    job.booking, job.claimed_by = False, None
                    if job.id not in self._lost:   # the merge saw a peer's change before the write failed
                        self.jobs[job.id if outcome == "book" else key] = job
                return []
            if changed:
                out = [(job, outcome) for job, outcome in out if job.id not in self._lost]
        return out

    def due(self, now=None):
        """Jobs whose remaining slots may be tried again (nothing was written for them)."""
        now = time.time() if now is None else now
        with self.lock:
            ready = [(k, j, j.retry_at) for k, j in self.jobs.items() if j.retry_at is not None and j.retry_at <= now]
            for key, job, _ in ready:
                del self.jobs[key]
                job.retry_at = None
                job.booking, job.claimed_by = True, self.owner
                self.jobs[("booking", job.id)] = job
            if not self._save():   # the claim isn't saved: nothing is handed out; tried again next time
                for key, job, at in ready:
                    self.jobs.pop(("booking", job.id), None)
                    job.retry_at, job.booking, job.claimed_by = at, False, None
                    if job.id not in self._lost:
                        self.jobs[key] = job
                return []
            return [j for _, j, _ in ready if j.id not in self._lost]

    def retry_later(self, job, now=None):
        job.retry_at = (time.time() if now is None else now) + RETRY_AFTER
        with self.lock:
            self.jobs.pop(("booking", job.id), None)
            job.booking, job.claimed_by = False, None
            self.jobs[("retry", job.id)] = job   # never replaces a newer send of the same file
            self._save()

    def begin_use(self, job, slot, grams):
        """Save that `grams` of `slot` are about to be sent and take it off the job. False (send nothing, the slot
        stays) when that can't be saved. job.unsaved is the save error, or "" if the merge found that another
        window had already removed or taken the job, even if the subsequent write failed."""
        with self.lock:
            job.sending[slot] = grams
            # saved, and still this window's in the file (the merge didn't drop it: another window removed or took it)
            saved = self._save()
            if saved and job.id not in self._lost:
                job.per_slot.pop(slot, None)   # under the lock: a save from another thread may be reading it
                return True
            job.sending.pop(slot, None)
            job.unsaved = "" if job.id in self._lost else self.save_error
            return False

    def end_use(self, job, slot, applied, error="", used_before=None, maybe_applied=True, unanswered=False):
        """After the Spoolman call: applied, or listed as unconfirmed (it may have been). used_before: the spool's used
        weight read just before the call (None: not read); with it, Try again can tell whether the call landed."""
        with self.lock:
            grams = job.sending.pop(slot, 0)
            if not applied:
                entry = {**_unconfirmed(job, slot, grams, error), "attempt": True, "used_before": used_before,
                         "maybe_applied": bool(maybe_applied), "tried_at": time.time(),
                         **({"no_answer": True} if unanswered else {})}
                self.unconfirmed = (self.unconfirmed + [entry])[-MAX_UNCONFIRMED:]
            # booked: an earlier failed entry for the spool must not read this rise as its own (review r5)
            booking = {**_unconfirmed(job, slot, grams, ""), "id": ""}
            self._save(landed=(booking, used_before) if applied and used_before is not None else None)

    def end_booking(self, job):
        """Booking finished or stopped: forget it, unless it waits for a retry (retry_later keeps it)."""
        with self.lock:
            if self.jobs.get(("booking", job.id)) is job:
                del self.jobs[("booking", job.id)]
            job.booking, job.claimed_by = False, None
            self._save()

    def unbooked(self, job, error):
        """An unexpected error stopped the booking: the job's grams not booked yet are listed as unconfirmed, never
        dropped (KBR-019). A job waiting for a retry keeps them."""
        with self.lock:
            if job.retry_at is not None:
                return
            left = sorted(job.sending.items()) + sorted(job.per_slot.items())
            job.sending, job.per_slot = {}, {}
            if left:
                self.unconfirmed = (self.unconfirmed + [_unconfirmed(job, slot, grams, error)
                                                        for slot, grams in left])[-MAX_UNCONFIRMED:]
                self._save()

    def unconfirmed_use(self, entry):
        with self.lock:
            self.unconfirmed = (self.unconfirmed + [entry])[-MAX_UNCONFIRMED:]
            self._save()


    def acknowledge(self, entry_id, now=None):
        """The user checked this unconfirmed use in Spoolman themselves: move it to the acknowledged list with the
        time. Only a local note; nothing is sent to Spoolman. Raises ValueError for an unknown id."""
        with self.lock:
            entry = next((u for u in self.unconfirmed if u.get("id") == entry_id), None)
            if entry is None:
                raise ValueError(tr(GONE))
            done = {**entry, "acknowledged_at": time.time() if now is None else now}
            self.unconfirmed = [u for u in self.unconfirmed if u is not entry]
            self.acknowledged = (self.acknowledged + [done])[-MAX_ACKNOWLEDGED:]
            if not self._save():
                self.unconfirmed = self.unconfirmed + [entry]
                self.acknowledged = [u for u in self.acknowledged if u is not done]
                raise ValueError(self.save_error)
            return done


    def replace(self, entry_id, **changes):
        """Save changes to one unconfirmed entry; ValueError (nothing changed) when it is gone or can't be saved."""
        with self.lock:
            old = next((u for u in self.unconfirmed if u.get("id") == entry_id), None)
            if old is None:
                raise ValueError(tr(GONE))
            new = {**old, **changes, "rev": old.get("rev", 0) + 1}
            self.unconfirmed = [new if u is old else u for u in self.unconfirmed]
            if not self._save():
                self.unconfirmed = [old if u is new else u for u in self.unconfirmed]
                raise ValueError(self.save_error)
            if not any(u.get("id") == entry_id for u in self.unconfirmed):   # another window settled it meanwhile
                raise ValueError(tr(GONE))
            return new

    def sync(self):
        """Read what other windows saved (a save merges with the file); False when the file can't be written."""
        with self.lock:
            return self._save()

    def settle(self, entry_id, landed_on, **note):
        """A retried entry is in Spoolman now, on top of used weight `landed_on`: moved to the acknowledged list with
        `note`, and the marks of other entries for its spool moved (_shift) in the same save. Saved, or ValueError."""
        with self.lock:
            entry = next((u for u in self.unconfirmed if u.get("id") == entry_id), None)
            if entry is None:
                raise ValueError(tr(GONE))
            done = {**entry, "acknowledged_at": time.time(), **note}
            self.unconfirmed = [u for u in self.unconfirmed if u is not entry]
            self.acknowledged = (self.acknowledged + [done])[-MAX_ACKNOWLEDGED:]
            if not self._save(landed=(entry, landed_on)):
                self.unconfirmed = self.unconfirmed + [entry]   # the others' marks stay moved: the booking landed
                self.acknowledged = [u for u in self.acknowledged if u is not done]
                raise ValueError(self.save_error)
            return done


def no_answer(error):
    """The send got no answer (timed out, connection dropped after sending): Spoolman may still record it and nothing
    can tell, so it is never sent again; only "I checked it in Spoolman" (owner decision, 2026-12-10). A refusal, an
    error answer or Spoolman unreachable before sending keep Try again."""
    if isinstance(error, sm.SpoolmanError):
        return error.kind == "unreachable" and bool(error.maybe_applied)
    return isinstance(error, OSError)


def retryable(entry):
    """Try again is offered for a Spoolman call that failed (not a print whose end wasn't seen) with a spool and an
    address, when the spool's used weight before it is known: without that mark a use added by hand since can't be
    seen (cmd_usage_retry). Spoolman down before anything was sent is retried by itself (retry_later), not here."""
    return bool(entry.get("attempt") and entry.get("spool") and entry.get("spoolman")
                and entry.get("used_before") is not None and not entry.get("no_answer"))


def _used(client, sid):
    """The spool's used weight before a use is sent, or None when Spoolman doesn't say (no Try again then)."""
    try:
        return client.used_weight(sid)
    except (sm.SpoolmanError, OSError, ValueError, AttributeError):
        return None


def _with_id(entry):
    """Entries from older files have no id: give them a stable one (job + slot), and no time (unknown)."""
    if entry.get("id"):
        return entry
    return {**entry, "id": "%s:%s" % (entry.get("job") or "legacy", entry.get("slot")), "at": entry.get("at")}


def _print_details(job):
    """A retry after restart still describes the same completed print."""
    return {"job": job.id, "file": job.path, "printer_name": job.printer_name, "spoolman": job.spoolman_url,
            "model": job.model, "finished_at": job.finished_at}


def _unconfirmed(job, slot, grams, error):
    return {**_print_details(job), "id": uuid.uuid4().hex, "at": time.time(), "printer": job.host,
            "spool": (job.bindings or {}).get(slot), "slot": slot, "grams": grams, "error": error}


def _step(job, state, path, now):
    """One status sample of the job's printer. Our printer view clears the file name once a print has ended, so
    a terminal state with no name belongs to the job that was seen printing (the printer runs one at a time)."""
    if now - job.created > JOB_TTL:
        return "expired"
    here = path == job.path or (job.armed and not path and state in TERMINAL)
    if job.restored:
        job.restored = False
        if job.armed and here and state in FAILED:
            return "failed"
        if job.armed and not (path == job.path and state in ACTIVE):
            return "restart"   # printing before the restart; how it ended wasn't seen
    if not here:
        job.saw_other = True
        return None
    if state in ACTIVE:
        job.armed = True
        return None
    if state == COMPLETE:
        if job.armed:
            if job.finished_at is None:
                job.finished_at = time.time()   # now may be a relative scheduling clock
            return "book"
        return "ambiguous" if job.saw_other else None   # else: the previous print of this file, still shown
    if state in FAILED and job.armed:
        return "failed"
    if state == ENDED and job.armed:
        return "ended"
    job.saw_other = True
    return None


class UsageMixin:
    """Job tracking for service.Service: needs ledger (a Ledger), lock, target (.ident, .name, .spoolman_url,
    .spoolman_report_usage; None without a printer), bindings ({slot: spool id}), spoolman_factory(url) -> an
    object with connect(), spools() and use_weight(), log(text) and _notice(text); _view() when remember_job gets
    an ams_box_mapping list instead of a {filament index: slot} dict."""

    def remember_job(self, filename, mapping, filaments, host=None, options=None):
        """Called when a print is sent, before the printer starts it: per-slot grams to book once this printer
        reports the file printed. mapping: {project filament index: slot (`ace` global_index)}; filaments:
        [{"index", "weight" (grams)}]; host: the printer it goes to (default: the selected one); options:
        {"printer_name", "others", "spoolman_url", "spoolman_report_usage"} (default: job_options(host))."""
        if not isinstance(mapping, dict):   # an ams_box_mapping list: ams_index back to the slot's global_index
            mapping = self._slots_of(mapping)
        per_slot = {}
        for f in filaments:
            slot = mapping.get(f["index"])
            weight = f.get("weight")
            if slot is not None and isinstance(weight, (int, float)) and math.isfinite(weight) and weight > 0:
                per_slot[slot] = per_slot.get(slot, 0) + weight   # never NaN, inf or negative (KBR-022)
        with self.lock:
            target, bindings = self.target, dict(self.bindings)
        ident = printer_ident(host) if host else (target.ident if target else "")
        if not ident or not per_slot:
            return None
        same = target is not None and target.ident == ident
        opts = {**self.job_options(ident), **(options or {})}
        name, url, report = opts["printer_name"], opts["spoolman_url"], opts["spoolman_report_usage"]
        if not report and getattr(target, "own_report_usage", False):   # on here, off because Spooler books it
            self.log("kobracontrol: filament use for %s is not booked here: Spooler books it in the same Spoolman"
                     % filename)
        if not report:
            return None   # nothing to book: usage reporting is off
        job = Job(ident, filename, per_slot, bindings if same and bindings else None, name, url, report,
                  others=opts["others"])
        if self.ledger.add(job):
            self.log("kobracontrol: %s was sent again before the earlier copy finished; only the new one is tracked"
                     % job.path)
        if self.ledger.save_error:
            self.log("kobracontrol: " + self.ledger.save_error)
            self._notice("Kobra Control " + self.ledger.save_error + ".")
        return job

    def job_options(self, host):
        """{"printer_name", "others", "spoolman_url", "spoolman_report_usage"} of a print to `host`, as they are now:
        the saved printer at that address names it, else the selected printer when it is that one, else the default
        name; "others" are the other saved printers' names."""
        with self.lock:
            target = self.target
        ident = printer_ident(host)
        saved = list(getattr(target, "saved", ()) or ())
        mine = next((p for p in saved if (p["host"] and settings.host_key(p["host"]) == settings.host_key(host))
                     or (p["cloud"] and printer_ident(CLOUD_PREFIX + p["cloud"]) == ident)), None)
        name = mine["name"] if mine else target.name if target is not None and target.ident == ident \
            else settings.DEFAULT_PRINTER_NAME
        return {"printer_name": name, "others": [p["name"] for p in saved if p is not mine],
                "spoolman_url": target.spoolman_url if target else "",
                "spoolman_report_usage": target.spoolman_report_usage if target else True}

    def _slots_of(self, entries):
        """{paint_index: global_index} from `ace` ams_box_mapping entries, using the current slots and mode."""
        view = self._view()
        by_ams = {ace.slot_to_print_ams_index(sl, view["mode"]): sl["global_index"] for sl in view["slots"]}
        return {e["paint_index"]: by_ams[e["ams_index"]] for e in entries if e.get("ams_index") in by_ams}

    def _usage_observe(self, view):
        """track() for the selected printer, for a service that calls it on every state change."""
        target = self.target
        if target is not None:
            self.track(target.ident, view)

    def track(self, host, view):
        """One status sample of printer `host` (a `State.view()`): follow its jobs, book the finished ones.
        Call it on every status update, whether the page is open or not."""
        before = self.ledger.save_error
        settled = self.ledger.observe(printer_ident(host), self._cloud_state(host, view), view.get("filename"))
        if self.ledger.save_error and self.ledger.save_error != before:   # said once, not on every sample
            self.log("kobracontrol: " + self.ledger.save_error)
            self._notice("Kobra Control " + self.ledger.save_error + ".")
        for job, outcome in settled:
            job.model = str(view.get("model") or "")   # for Spooler's print history (_share_print)
            self._settle(job, outcome)

    def _cloud_state(self, host, view):
        """The state to follow jobs by. Anycubic Cloud says only busy or free, never "finished": a print seen active
        that goes free after CLOUD_DONE % is finished; one that goes free earlier ENDED (cancelled or failed, or a
        finish between two polls): listed for the user to check, never booked blind."""
        state = view.get("state")
        if view.get("transport") != "cloud":
            return state
        last = getattr(self, "_cloud_last", None)
        if last is None:
            last = self._cloud_last = {}
        before = last.get(host)
        progress = view.get("progress")
        if state in ACTIVE:
            last[host] = progress if isinstance(progress, (int, float)) and not isinstance(progress, bool) else 0
            return state
        last.pop(host, None)
        if state == "idle" and before is not None:
            return COMPLETE if before >= CLOUD_DONE else ENDED
        return state

    def retry_due(self):
        """Jobs whose Spoolman call waits for a new attempt (Spoolman was unreachable before anything was sent)."""
        for job in self.ledger.due():
            self._settle(job, "book")
        link = getattr(self, "peers", None)
        if hasattr(link, "retry_prints"):
            link.retry_prints()

    def _job_notice(self, job, text):
        """A notice about a job, naming its printer when several are saved."""
        self._notice("%s: %s" % (job.printer_name or settings.DEFAULT_PRINTER_NAME, text) if job.others else text)

    def _settle(self, job, outcome):
        if outcome == "book":
            try:
                self._book(job)
            except Exception as e:  # keep the caller alive; the job was taken out, so say so
                self.log("kobracontrol: booking %s failed: %r" % (job.path, e))
                self._job_notice(job, tr("Spoolman usage for %s not recorded: %s") % (job.path, e))
                self.ledger.unbooked(job, str(e))
            finally:
                self.ledger.end_booking(job)
        elif outcome in ("ambiguous", "restart", "ended"):
            why = (tr("printing before OrcaSlicer closed; how it ended wasn't seen") if outcome == "restart"
                   else tr("ended over Anycubic Cloud before it was near its end") if outcome == "ended"
                   else tr("finished without being seen printing"))
            for slot, grams in sorted(job.per_slot.items()):
                self.ledger.unconfirmed_use(_unconfirmed(job, slot, grams, why))
            if outcome == "ended":
                self._job_notice(job, tr("%s ended before it was near its end, and Anycubic Cloud doesn't say whether it "
                                         "finished, so its filament use was not recorded. Check Spoolman.") % job.path)
            elif outcome == "restart":
                self._job_notice(job, tr("%s was printing before OrcaSlicer closed and kobracontrol didn't see how it ended, so "
                             "its filament use was not recorded. Check Spoolman.") % job.path)
            else:
                self._job_notice(job, tr("%s finished, but kobracontrol never saw it printing, so its filament use was not "
                             "recorded. Check Spoolman.") % job.path)
        elif outcome == "failed":
            self._job_notice(job, tr("%s was cancelled or failed; its filament use was not recorded.") % job.path)
        elif outcome == "expired":
            self._job_notice(job, tr("kobracontrol stopped waiting for %s to finish; its filament use was not recorded.") % job.path)

    def _book(self, job):
        """Book one finished job, one Spoolman call per slot, each saved as "sending" first. A failed call may
        have been applied, so it is listed as unconfirmed and never repeated; slots not tried yet wait for
        another attempt. With no Spoolman address, neither saved with the job nor set now (in Kobra Control or
        Spooler), there is nothing to book: the job is dropped quietly instead of retried forever."""
        with self.lock:
            target = self.target
        job.spoolman_url = job.spoolman_url or (getattr(target, "spoolman_url", "") if target is not None else "")
        if not job.spoolman_url:
            self.log("kobracontrol: no Spoolman address for %s: its filament use is not booked" % job.path)
            return
        try:
            client = self.spoolman_factory(job.spoolman_url)
            client.connect()
            bindings = job.bindings
            if bindings is None:
                bindings = sm.bindings_from_locations([sm.spool_view(s) for s in client.spools()], job.printer_name,
                                                      job.others)
        except (sm.SpoolmanError, OSError, ValueError) as e:
            self.ledger.retry_later(job)
            self.log("kobracontrol: Spoolman not reachable for %s: %r" % (job.path, e))
            if not getattr(job, "retry_noted", False):   # once per job and session, not on every retry
                job.retry_noted = True
                self._job_notice(job, tr("Spoolman usage for %s waits for a retry: %s") % (job.path, sm.user_reason(e)))
            return
        job.bindings = bindings
        if job.finished_at is None:   # older ledgers have no finish time
            job.finished_at = time.time()
        # An unlinked slot is informational. Never publish a linked one before its own response.
        shared = {slot: g for slot, g in job.per_slot.items() if not bindings.get(slot) and round(g, 2) > 0}
        sharing = True
        booked, unlinked = [], []
        for slot in sorted(job.per_slot):
            grams, sid = job.per_slot[slot], bindings.get(slot)
            if not sid:
                with self.ledger.lock:
                    job.per_slot.pop(slot)
                unlinked.append("S%d" % (slot + 1))
                continue
            # review r6: a Try again never reads the spool's weight between this read, send and save (else it takes this
            # booking's rise for its own landing)
            held = contextlib.ExitStack()
            try:   # short: this is the status thread; a booking that can't have it now is simply retried later
                held.enter_context(self._spool_lock(BOOK_WAIT))
            except filelock.Busy as e:   # another window's Try again kept it (or no lock file): nothing sent
                self.log("kobracontrol: booking %s waits: %s" % (job.path, e))
                self.ledger.retry_later(job)
                if not getattr(job, "retry_noted", False):
                    job.retry_noted = True
                    self._job_notice(job, tr("Spoolman usage for %s waits for a retry: %s") % (job.path, tr(BUSY)))
                break
            with held:
                step = self._book_slot(job, client, slot, grams, sid)
            if step == "stop":
                return
            if step == "rest":
                break
            booked.append(slot)
            if sharing and round(grams, 2) > 0:
                shared[slot] = grams
                sharing = self._share_print(job, shared)
        if booked:
            self._job_notice(job, tr("Spoolman updated with this print's filament use"))
        if unlinked:
            self._job_notice(job, tr("No Spoolman spool was linked to %s; that filament use was not recorded.") % ", ".join(unlinked))

    def _book_slot(self, job, client, slot, grams, sid):
        """One slot of _book, under _spool_lock: None booked, "rest" another window books the rest, "stop" stopped."""
        if not self.ledger.begin_use(job, slot, grams):
            if not job.unsaved:   # saved, but another window removed or took the job: it books the rest
                self.log("kobracontrol: %s is booked by another OrcaSlicer window" % job.path)
                return "rest"
            self.ledger.retry_later(job)   # nothing sent for this slot; try again once the file can be saved
            self._job_notice(job, tr("Spoolman usage for %s waits: %s.") % (job.path, job.unsaved))
            return "stop"
        before = _used(client, sid)   # the mark a Try again compares with (cmd_usage_retry)
        try:
            client.use_weight(sid, grams)
        except (sm.SpoolmanError, OSError, ValueError) as e:
            self.log("kobracontrol: Spoolman use of spool %d for %s failed: %r" % (sid, job.path, e))
            why = sm.user_reason(e)
            silent = no_answer(e)
            self.ledger.end_use(job, slot, False, why, before, getattr(e, "maybe_applied", True), silent)
            if silent:
                self._job_notice(job, tr("Spoolman did not answer about %s g from S%d: %s. Kobra Control can't tell "
                                         "whether it was recorded and won't send it again: check the spool in Spoolman, "
                                         "then mark it as checked under Filament use.") % (round(grams, 2), slot + 1, why))
            else:
                self._job_notice(job, tr("Spoolman may not have recorded %s g from S%d: %s. Kobra Control won't send it again "
                             "by itself: use Try again under Filament use, which checks Spoolman first, or check the "
                             "spool in Spoolman.") % (round(grams, 2), slot + 1, why))
            if job.per_slot:
                self.ledger.retry_later(job)
            return "stop"
        self.ledger.end_use(job, slot, True, used_before=before)
        return None

    def _share_print(self, job, amounts):
        """Record this pass's confirmed slots. The shared file retains earlier confirmations."""
        return self._publish_print(_print_details(job), job.bindings, amounts)

    def _publish_print(self, details, bindings, amounts):
        link = getattr(self, "peers", None)
        if not amounts or link is None or not hasattr(link, "note_print"):
            return False
        return link.note_print({
            "id": details.get("job"), "finished_at": details.get("finished_at") or time.time(),
            "file": details.get("file", ""), "printer": details.get("printer_name", ""),
            "model": details.get("model", ""), "spoolman": details.get("spoolman"), "confirmed_slots": True,
            "slots": [{"slot": slot, "grams": round(grams, 2), "spool": bindings.get(slot)}
                      for slot, grams in sorted(amounts.items())]})

    def cmd_usage(self):
        """What the page shows about filament use: unconfirmed entries (with identity), the last acknowledged
        ones, and notices about the ledger file (set aside, unreadable entries, can't be saved)."""
        return {"pending": [{"file": j.path, "printer": j.host, "grams": j.per_slot} for j in self.ledger.pending()],
                "unconfirmed": [{**u, "retry": retryable(u)} for u in self.ledger.unconfirmed],
                "acknowledged": list(self.ledger.acknowledged[-5:]),
                "acknowledged_total": len(self.ledger.acknowledged),
                "save_error": self.ledger.save_error, "restore_notice": self.ledger.restore_notice}

    def cmd_usage_retry(self, id):
        """Try again for one failed booking. Never twice in Spoolman: one Try again at a time across OrcaSlicer windows
        (a lock file), on the entry as the ledger file holds it now, and the spool's used weight is read first. With a
        mark (the used weight read before the earlier call), a rise of the booking's grams since means that call
        landed: nothing is sent; no rise, it is sent; any other change (another use, a weigh-in) is left to the user.
        The new mark is saved before the new call, so a lost answer is checked the same way next time; a call that may
        have landed is sent again only SETTLE s after it was made (Spoolman may still apply it). ValueError
        says why nothing was booked."""
        with self._one_at_a_time():
            return self._retry(str(id))

    def _spool_lock(self, wait=None):
        """Try again, "I checked it" and each booked slot: one at a time across OrcaSlicer windows. Raises filelock.Busy.
        ponytail: one lock for every spool; per server/spool lock files if bookings ever queue behind it."""
        store = self.ledger.store
        return filelock.locked(store.path + ".retry", wait=RETRY_WAIT if wait is None else wait) if store \
            else contextlib.nullcontext()

    @contextlib.contextmanager
    def _one_at_a_time(self):
        try:
            with self._spool_lock():
                yield
        except filelock.Busy:
            raise ValueError(tr(BUSY)) from None

    def _retry(self, entry_id):
        if not self.ledger.sync():
            raise ValueError(self.ledger.save_error)
        entry = next((u for u in self.ledger.unconfirmed if u.get("id") == entry_id), None)
        if entry is None:
            raise ValueError(tr(GONE))
        if not retryable(entry):
            raise ValueError(tr(NO_RETRY))
        sid, grams = int(entry["spool"]), round(float(entry["grams"]), 2)
        try:
            client = self.spoolman_factory(entry["spoolman"])
            now = client.used_weight(sid)
        except (sm.SpoolmanError, OSError, ValueError) as e:
            raise ValueError(tr(NOT_SENT) % sm.user_reason(e)) from None
        rise = now - entry["used_before"]
        if rise > 0 and abs(rise - grams) <= LANDED:   # a booking of LANDED g or less: nothing risen is not "landed"
            return self._settled(entry, entry["used_before"], found=True)
        if abs(rise) > LANDED:
            raise ValueError(tr(CHANGED))
        last = entry.get("tried_at") or entry.get("at") or 0
        if entry.get("maybe_applied", True) and 0 <= time.time() - last < SETTLE:   # the earlier call may still land
            raise ValueError(tr(TOO_SOON))
        self.ledger.replace(entry_id, used_before=now, maybe_applied=True, tried_at=time.time())   # the mark, then the call
        try:
            client.use_weight(sid, grams)
        except (sm.SpoolmanError, OSError, ValueError) as e:
            maybe, silent = getattr(e, "maybe_applied", True), no_answer(e)
            self.ledger.replace(entry_id, error=sm.user_reason(e), maybe_applied=maybe, **({"no_answer": True} if silent else {}))
            raise ValueError(tr(NO_ANSWER if silent else STILL_UNSURE if maybe else NOT_SENT) % sm.user_reason(e)) from None
        return self._settled(entry, now, retried_at=time.time())

    def _settled(self, entry, before, **note):
        self.ledger.settle(entry["id"], before, **note)
        # Only a verified landing or a successful retry reaches this point. Mark checked is separate.
        if entry.get("finished_at") and entry.get("job") and type(entry.get("slot")) is int:
            slot = entry["slot"]
            self._publish_print(entry, {slot: entry["spool"]}, {slot: float(entry["grams"])})
        return self.cmd_usage()

    def cmd_usage_ack(self, id):
        """Mark one unconfirmed use as checked by the user. Local and audited; never a Spoolman call. Not while another
        window's Try again of it runs (it might send what the user just checked)."""
        with self._one_at_a_time():
            self.ledger.sync()
            self.ledger.acknowledge(str(id))
        return self.cmd_usage()
