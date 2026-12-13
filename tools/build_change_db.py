"""Build a database of what tunes change, from a WinOLS job folder.

    python tools/build_change_db.py "<WinOLS job folder>" [--again]

The folder holds one folder per make, then one per job:

    <make>/<job>/00 - ORI             the original
                 01 - MOD             the tune that went on the car
                 02 - OTHER VERSIONS  other tunes for the same car
                 99 - BACKUP          the read from the ECU (zips too)
                 INFO.txt             job notes ("STAGE:", "MODIFICATIONS:")

Every mod is compared with the starting file of the same size that differs
least (from 00 - ORI, 99 - BACKUP or a zip in it) using the same analysis as
the website, and the results go into <root>/00 - INDEX/CHANGES.sqlite and
CHANGES.csv. Runs again pick up where they left off: pairs already done by
this analyser version are skipped, unless --again is given (after changing
how changes are recognised).

The results hold customer car details from the job names: keep them in the
private folder, never in this repository.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
import sys
import time
import traceback
import zipfile
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer import ANALYSER_VERSION, analyse as analyse_bin  # noqa: E402
from changes import describe_changes, software_ids  # noqa: E402

# Folders at the top that aren't makes
NOT_MAKES = re.compile(r"^(00|9\d|100) - ")
# Files that are never an ECU read
NOT_READS = {".txt", ".zip", ".mmf", ".pdf", ".png", ".jpg", ".ols", ".olsx", ".ini",
             ".rar", ".7z", ".csv", ".bdc", ".slave", ".mdf", ".pss", ".dir", ".bak"}
MIN_SIZE, MAX_SIZE = 16 * 1024, 16 * 1024 * 1024
# A mod differing from its start in more than this share of bytes is
# another read, not a tune of it
MAX_DIFF_SHARE = 0.25
WORKERS = 8

# Words in file names that say what a tune does
TAGS = {
    "egr": r"egr",
    "dpf": r"dpf|fap|gpf|opf|\bpf\b",
    "adblue": r"adblue|ad blue|\bscr\b|urea|nox",
    "dtc": r"dtc|\bp[0-3][0-9a-f]{3}\b",
    "swirl": r"swirl|flaps?\b",
    "lambda": r"lambda|o2\b",
    "vmax": r"vmax|v-max|speed ?lim",
    "stage1": r"stage ?1|st1\b",
    "stage2": r"stage ?2|st2\b",
    "stage3": r"stage ?3",
    "pops": r"pops?\b|crackle|burble|bang",
    "start_stop": r"start.?stop",
    "immo": r"immo",
    "launch": r"launch|hard ?cut|alc\b",
    "cat": r"\bcat\b|decat",
    "tva": r"\btva\b|throttle",
    "evap": r"evap|\bsap\b|air pump",
    "maf": r"\bmaf\b",
}


def tags_of(text):
    text = text.lower()
    return sorted(k for k, pattern in TAGS.items() if re.search(pattern, text))


def is_read(path):
    return path.suffix.lower() not in NOT_READS and MIN_SIZE <= path.stat().st_size <= MAX_SIZE


def info_fields(job):
    path = job / "INFO.txt"
    fields = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            m = re.match(r"^([A-Z][A-Z ]+):\s*(.*)$", line.strip())
            if m and m.group(2):
                fields[m.group(1).strip().lower()] = m.group(2).strip()
    return fields


def top(job, path):
    """"00", "01", "02" or "99": the job folder a file is in."""
    return path.relative_to(job).parts[0][:2]


def starts(job):
    """Starting files: (label, bytes) from 00 - ORI, 99 - BACKUP and zips there."""
    found = []
    for folder in sorted(job.glob("00 - *")) + sorted(job.glob("99 - *")):
        for f in sorted(folder.rglob("*")):
            if not f.is_file():
                continue
            if f.suffix.lower() == ".zip":
                try:
                    with zipfile.ZipFile(f) as z:
                        for info in z.infolist():
                            member = Path(info.filename)
                            if (not info.is_dir() and member.suffix.lower() not in NOT_READS
                                    and MIN_SIZE <= info.file_size <= MAX_SIZE):
                                found.append((f"{f.relative_to(job)}!{info.filename}", top(job, f), z.read(info)))
                except (zipfile.BadZipFile, OSError, NotImplementedError):
                    pass
            elif is_read(f):
                found.append((str(f.relative_to(job)), top(job, f), f.read_bytes()))
    return found


def mods(job):
    out = []
    for folder in sorted(job.glob("01 - *")) + sorted(job.glob("02 - *")):
        for f in sorted(folder.rglob("*")):
            if f.is_file() and is_read(f):
                out.append(f)
    return out


def differing(a, b):
    x = int.from_bytes(a, "little") ^ int.from_bytes(b, "little")
    return len(a) - x.to_bytes(len(a), "little").count(0)


def sha1(data):
    return hashlib.sha1(data).hexdigest()


def plan(root):
    """Every (job, start, mod) to compare, and a status per job."""
    tasks, jobs = [], []
    for make in sorted(p for p in root.iterdir() if p.is_dir() and not NOT_MAKES.match(p.name)):
        for job in sorted(p for p in make.iterdir() if p.is_dir()):
            info = info_fields(job)
            start_files = starts(job)
            mod_files = mods(job)
            status = ("no mod" if not mod_files else "no start file" if not start_files else "paired")
            paired = 0
            for m in mod_files:
                data = m.read_bytes()
                same = [(differing(d, data), label, src, d) for label, src, d in start_files if len(d) == len(data)]
                same = [s for s in same if s[0] > 0]
                if not same:
                    continue
                diff, label, src, d = min(same, key=lambda s: s[0])
                if diff > MAX_DIFF_SHARE * len(data):
                    continue
                paired += 1
                tasks.append({
                    "make": make.name, "job": job.name, "start": label, "start_from": src,
                    "mod": str(m.relative_to(job)), "mod_folder": top(job, m),
                    "start_sha1": sha1(d), "mod_sha1": sha1(data), "size": len(data),
                    "info_stage": info.get("stage", ""), "info_mods": info.get("modifications", ""),
                    "path": str(job),
                })
            if status == "paired" and not paired:
                status = "no matching start file"
            jobs.append({"make": make.name, "job": job.name, "status": status,
                         "starts": len(start_files), "mods": len(mod_files), "pairs": paired,
                         **{f"info_{k}": v for k, v in info.items() if k in
                            ("make", "model", "year", "engine", "ecu", "stage", "modifications", "sw")}})
    return tasks, jobs


def load_start(task):
    job = Path(task["path"])
    if "!" in task["start"]:
        zip_path, member = task["start"].split("!", 1)
        with zipfile.ZipFile(job / zip_path) as z:
            return z.read(member)
    return (job / task["start"]).read_bytes()


def run(task):
    """Compare one pair; returns the row to store."""
    started = time.time()
    row = {k: v for k, v in task.items() if k != "path"}
    try:
        ori = load_start(task)
        mod = (Path(task["path"]) / task["mod"]).read_bytes()
        result = analyse_bin(ori, mod, Path(task["start"]).name, Path(task["mod"]).name)
        changes = describe_changes(ori, mod)
        faults, summary = changes["faults"], result.get("summary") or {}
        speeds = changes["speed_limits"]
        row.update({
            "software": ",".join(software_ids(ori)[:2]),
            "changed_bytes": changes["changed_bytes"],
            "change_areas": changes["changed_regions"],
            "map_type": result.get("map_type"),
            "confidence": result.get("confidence"),
            "peak_start": summary.get("peak_ori"),
            "peak_mod": summary.get("peak_stage1"),
            "unit": summary.get("unit"),
            "fault_checks_off": faults["fault_checks_off"],
            "faults_verified": int(bool(faults["verified"])),
            "bmw_codes": " ".join(c["code"] for c in faults["codes"]),
            "obd_codes": " ".join(c["code"] for c in faults["obd_codes"]),
            "systems_off": " ".join(s["key"] for s in faults["systems"]),
            "speed_limits": sum(s["count"] for s in speeds),
            "speed_to_kmh": max((s["new_kmh"] for s in speeds), default=None),
            "switches": len(changes["switches"]),
            "summary": " | ".join(changes["summary"]),
            "name_tags": " ".join(tags_of(f"{task['mod']} {task['job']}")),
            "start_tags": " ".join(tags_of(task["start"])),
            "info_tags": " ".join(tags_of(f"{task['info_stage']} {task['info_mods']}")),
            "details": json.dumps({"regions": changes["regions"], "switches": changes["switches"],
                                   "speed_limits": speeds, "faults": faults}),
            "error": "",
        })
    except Exception as exc:     # one bad file mustn't stop the run
        row["error"] = f"{type(exc).__name__}: {exc}"
        row["details"] = traceback.format_exc()[-2000:]
    row["seconds"] = round(time.time() - started, 1)
    row["analyser_version"] = ANALYSER_VERSION
    row["analysed_at"] = datetime.now().isoformat(timespec="seconds")
    return row


COLUMNS = ["make", "job", "start", "start_from", "mod", "mod_folder", "size", "software",
           "changed_bytes", "change_areas", "map_type", "confidence", "peak_start", "peak_mod",
           "unit", "fault_checks_off", "faults_verified", "systems_off", "obd_codes", "bmw_codes",
           "speed_limits", "speed_to_kmh", "switches", "name_tags", "start_tags", "info_tags",
           "info_stage", "info_mods", "start_suspect", "summary", "error", "seconds",
           "analyser_version", "analysed_at", "start_sha1", "mod_sha1", "details"]


def open_db(path):
    db = sqlite3.connect(path)
    db.execute(f"CREATE TABLE IF NOT EXISTS pairs ({', '.join(COLUMNS)}, "
               "PRIMARY KEY (start_sha1, mod_sha1))")
    have = {r[1] for r in db.execute("PRAGMA table_info(pairs)")}
    for c in COLUMNS:
        if c not in have:
            db.execute(f"ALTER TABLE pairs ADD COLUMN {c}")
    return db


def mark_suspect_starts(db):
    """A start file that differs from another start file with the same
    software number may itself be tuned (or the other one is)."""
    groups = defaultdict(set)
    for software, start in db.execute("SELECT software, start_sha1 FROM pairs WHERE software != ''"):
        groups[software.split(",")[0]].add(start)
    db.execute("UPDATE pairs SET start_suspect = ''")
    for software, starts_ in groups.items():
        if len(starts_) > 1:
            db.execute("UPDATE pairs SET start_suspect = ? WHERE software LIKE ?",
                       (f"{len(starts_)} different start files for software {software}", software + "%"))
    db.execute("UPDATE pairs SET start_suspect = trim(start_suspect || ' tune words in its name') "
               "WHERE start_tags != ''")


def main(root, again=False):
    root = Path(root)
    out = root / "00 - INDEX"
    db = open_db(out / "CHANGES.sqlite")
    print("Finding pairs...", flush=True)
    tasks, jobs = plan(root)
    done = set() if again else {(a, b) for a, b in db.execute(
        "SELECT start_sha1, mod_sha1 FROM pairs WHERE analyser_version = ?", (ANALYSER_VERSION,))}
    # The same pair can sit in two make folders (VAG and Audi): do it once
    todo, seen = [], set(done)
    for t in tasks:
        key = (t["start_sha1"], t["mod_sha1"])
        if key not in seen:
            seen.add(key)
            todo.append(t)
    print(f"{len(jobs)} jobs, {len(tasks)} pairs, {len(todo)} to analyse", flush=True)

    with ProcessPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(run, t) for t in todo]
        for n, future in enumerate(as_completed(futures), 1):
            row = future.result()
            db.execute(f"INSERT OR REPLACE INTO pairs ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                       list(row.values()))
            db.commit()
            print(f"[{n}/{len(todo)}] {row['seconds']:5.1f}s {row['job'][:40]:40} "
                  f"{row.get('summary', '') or row['error']}"[:200], flush=True)

    mark_suspect_starts(db)
    db.execute("DROP TABLE IF EXISTS jobs")
    keys = sorted({k for j in jobs for k in j})
    db.execute(f"CREATE TABLE jobs ({', '.join(keys)})")
    db.executemany(f"INSERT INTO jobs VALUES ({', '.join('?' * len(keys))})",
                   [[j.get(k, "") for k in keys] for j in jobs])
    db.commit()

    columns = [c for c in COLUMNS if c != "details"]
    with open(out / "CHANGES.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(columns)
        w.writerows(db.execute(f"SELECT {', '.join(columns)} FROM pairs ORDER BY make, job, mod"))
    with open(out / "CHANGES_JOBS.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(keys)
        w.writerows([[j.get(k, "") for k in keys] for j in jobs])
    print(f"Saved {out / 'CHANGES.sqlite'}, CHANGES.csv and CHANGES_JOBS.csv")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--again"]
    main(args[0] if args else ".", again="--again" in sys.argv)
