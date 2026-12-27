"""Build the known-edit database ("modded database") from labelled tunes.

    python tools/build_edit_db.py "<jobs folder>" [--library <library>] [--out <file>] [--all]

The jobs folder has one folder per make, then one per job, each holding the
original and its labelled versions:

    <make>/<job>/1 ORI - <name>
                 2 VER1 [Stage 1 + EGR off] - <name>
                 2 VER2 [DPF-FAP off] - <name>

For every version the exact bytes it changed in the original are stored,
under the original's SHA-1, with its labels. Unless --all is given, only
originals that are in the library are used (the reads you checked are
stock), so the database never refers to an original the analyser can't use.

The output (default <library>/known_edits.json.gz) holds labels, byte
positions and values only: no job, file, registration or customer names.
Existing entries are kept; running again adds new tunes.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from changes import DEFAULT_LIBRARY  # noqa: E402
from known_edits import DB_VERSION, KNOWN_EDITS_FILE, READABLE_VERSIONS, edit_runs, pack, unpack  # noqa: E402

LABEL_RE = re.compile(r"^2 VER\d+ \[(.+?)\] - ")
TIDY = {"DPF-FAP off": "DPF/FAP off", "AdBlue-SCR off": "AdBlue/SCR off", "Lambda-O2-Cat off": "Lambda/O2/cat off"}
MIN_SIZE = 64 * 1024
# A "tune" changing more than this share of the file is a different software, not a tune
MAX_CHANGED_SHARE = 0.25


def labels_of(name):
    m = LABEL_RE.match(name)
    if not m:
        return None
    return [TIDY.get(x.strip(), x.strip()) for x in m.group(1).split(" + ") if x.strip()]


def sha1(data):
    return hashlib.sha1(data).hexdigest()


def library_hashes(folder):
    out = set()
    for path in Path(folder).rglob("*"):
        if path.is_file() and path.suffix not in (".gz", ".part") and path.stat().st_size >= MIN_SIZE:
            out.add(sha1(path.read_bytes()))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jobs", help="folder of <make>/<job>/ with '1 ORI - ' and '2 VERn [labels] - ' files")
    ap.add_argument("--library", default=os.environ.get("NIGHTFALL_ORI_LIBRARY") or str(DEFAULT_LIBRARY))
    ap.add_argument("--out", help=f"output file (default <library>/{KNOWN_EDITS_FILE})")
    ap.add_argument("--all", action="store_true", help="use every original, not only those in the library")
    args = ap.parse_args()

    out = Path(args.out) if args.out else Path(args.library) / KNOWN_EDITS_FILE
    db = {"version": DB_VERSION, "originals": {}}
    if out.exists():
        with gzip.open(out, "rt", encoding="utf-8") as fh:
            old = json.load(fh)
        if old.get("version") in READABLE_VERSIONS:
            db = {"version": DB_VERSION, "originals": old.get("originals", {})}
    allowed = None if args.all else library_hashes(args.library)
    if allowed is not None and not allowed:
        sys.exit(f"No originals in the library {args.library}: fill it first, or use --all.")

    jobs = used = added = skipped = 0
    for job in sorted(p for p in Path(args.jobs).glob("*/*") if p.is_dir()):
        files = sorted(f for f in job.iterdir() if f.is_file())
        oris = [f for f in files if f.name.startswith("1 ORI - ")]
        if len(oris) != 1:
            continue
        jobs += 1
        ori = oris[0].read_bytes()
        h = sha1(ori)
        if allowed is not None and h not in allowed:
            continue
        used += 1
        tunes = unpack(db["originals"].get(h))
        known = {t["hash"] for t in tunes}
        for f in files:
            labels = labels_of(f.name)
            if labels is None:
                continue
            mod = f.read_bytes()
            mh = sha1(mod)
            if len(mod) != len(ori) or mod == ori or mh in known:
                skipped += 1
                continue
            runs = edit_runs(ori, mod)
            changed = sum(len(r[1]) // 2 for r in runs)
            if changed > len(ori) * MAX_CHANGED_SHARE:
                skipped += 1
                continue
            tunes.append({"hash": mh, "labels": labels, "changed_bytes": changed, "runs": runs})
            known.add(mh)
            added += 1
        if tunes:
            db["originals"][h] = pack(tunes)
        else:
            db["originals"].pop(h, None)

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".part")
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        json.dump(db, fh, separators=(",", ":"))
    tmp.replace(out)
    total = sum(len(unpack(t)) for t in db["originals"].values())
    print(f"{jobs} jobs, {used} with an original in the library; {added} tunes added, {skipped} skipped "
          f"(same as the original, other size, duplicate or not a tune).")
    print(f"{out}: {len(db['originals'])} originals, {total} known tunes, {out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
