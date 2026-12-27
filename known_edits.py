"""Known edits: what earlier, labelled tunes changed in a stock original.

``tools/build_edit_db.py`` records, for every labelled tune in a WinOLS job
folder ("Stage 1", "EGR off", "DPF off", ...), the exact bytes it changed in
its original. The database is keyed by the original's SHA-1, so it is only
used when that same original is the reference: the one uploaded with the
file, or the one the library found for it.

A file is then checked against every known tune of its original: how many of
the bytes that tune changed hold the same new values here. Whole tunes are
matched, so a match says "this file carries the changes of a tune labelled
Stage 1 + EGR off", not more. Only labels and byte positions are stored, no
file or customer names.

The file lives in the library folder (``known_edits.json.gz``), which is kept
off the public repository.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import threading
from pathlib import Path

from analyzer import changed_offsets

KNOWN_EDITS_FILE = "known_edits.json.gz"
# Version 2 stores each original's tunes as one JSON string, unpacked only when that
# original is used: a large database then costs about its unzipped size in memory,
# not ten times that. Version 1 files (plain lists) are still read.
DB_VERSION = 2
READABLE_VERSIONS = (1, 2)
UNPACKED_KEPT = 64
# Share of a known tune's changed bytes that must hold its values here
MATCH_FULL = 0.95
MATCH_PARTIAL = 0.6
# Tunes this small say little (a checksum or one switch); they need a full match
MIN_BYTES_PARTIAL = 64
MAX_LISTED = 5


def sha1(data):
    return hashlib.sha1(data).hexdigest()


def edit_runs(ori, mod):
    """Runs of changed bytes, as [offset, new bytes as hex]."""
    runs = []
    start = prev = None
    for off in changed_offsets(ori, mod):
        if prev is not None and off == prev + 1:
            prev = off
            continue
        if start is not None:
            runs.append([start, mod[start:prev + 1].hex()])
        start = prev = off
    if start is not None:
        runs.append([start, mod[start:prev + 1].hex()])
    return runs


def label_text(labels):
    return " + ".join(labels) if labels else "unlabelled tune"


class KnownEdits:
    """Lazily loaded known-edit database; reloaded when the file changes."""

    def __init__(self, folder=None):
        from changes import DEFAULT_LIBRARY
        folder = Path(folder or os.environ.get("NIGHTFALL_ORI_LIBRARY") or DEFAULT_LIBRARY)
        self.path = folder / KNOWN_EDITS_FILE
        self._data = None
        self._mtime = None
        self._unpacked = {}
        self._lock = threading.Lock()

    def _load(self):
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            self._data, self._mtime = {}, None
            return
        if self._data is not None and mtime == self._mtime:
            return
        with gzip.open(self.path, "rt", encoding="utf-8") as fh:
            db = json.load(fh)
        self._data = db.get("originals", {}) if db.get("version") in READABLE_VERSIONS else {}
        self._unpacked = {}
        self._mtime = mtime

    def tunes_for(self, ori_hash):
        with self._lock:
            self._load()
            tunes = self._data.get(ori_hash, [])
            if isinstance(tunes, str):
                if ori_hash not in self._unpacked:
                    if len(self._unpacked) >= UNPACKED_KEPT:
                        self._unpacked.pop(next(iter(self._unpacked)))
                    self._unpacked[ori_hash] = json.loads(tunes)
                tunes = self._unpacked[ori_hash]
            return tunes


    def match(self, ori, mod):
        """Compare ``mod`` with every known tune of ``ori``.

        Returns None when nothing is known about this original, else
        {"known_tunes": n, "matches": [...], "summary": [lines]}.
        """
        tunes = self.tunes_for(sha1(ori))
        if not tunes:
            return None
        if len(mod) != len(ori):
            return {"known_tunes": len(tunes), "matches": [], "summary": []}
        mod_changed = None
        best, counts = {}, {}
        for tune in tunes:
            total = same = 0
            for off, hexbytes in tune["runs"]:
                new = bytes.fromhex(hexbytes)
                here = mod[off:off + len(new)]
                total += len(new)
                same += sum(1 for a, b in zip(here, new) if a == b)
            if not total:
                continue
            share = same / total
            if share < MATCH_PARTIAL or (share < MATCH_FULL and total < MIN_BYTES_PARTIAL):
                continue
            identical = False
            if share == 1.0:
                if mod_changed is None:
                    mod_changed = sum(1 for _ in changed_offsets(ori, mod))
                identical = mod_changed == total
            key = tuple(tune["labels"])
            counts[key] = counts.get(key, 0) + 1
            old = best.get(key)
            if old is None or (identical, share) > (old["identical"], old["share"]):
                best[key] = {"labels": list(key), "share": round(share, 3), "changed_bytes": total,
                             "identical": identical}
        for key, entry in best.items():
            entry["tunes"] = counts[key]
        matches = sorted(best.values(), key=lambda e: (-e["identical"], -e["share"], -e["changed_bytes"]))
        return {"known_tunes": len(tunes), "matches": matches[:MAX_LISTED],
                "summary": [describe_match(m) for m in matches[:MAX_LISTED]]}


def pack(tunes):
    return json.dumps(tunes, separators=(",", ":"))


def unpack(value):
    return json.loads(value) if isinstance(value, str) else (value or [])


def describe_match(m):
    name = label_text(m["labels"])
    seen = f" (seen in {m['tunes']} tunes)" if m["tunes"] > 1 else ""
    if m["identical"]:
        return f"Identical to a known tune for this software: {name}{seen}"
    pct = round(m["share"] * 100)
    if m["share"] >= MATCH_FULL:
        return f"Contains the changes of a known tune: {name}, {pct}% of its changes present{seen}"
    return f"Shares most changes with a known tune: {name}, {pct}% of its changes present{seen}"
