"""Check EGR / DPF / AdBlue detection against A2L fault check names.

    python tools/check_fault_systems.py "<folder of A2L + firmware files>"

For every Bosch EDC17 A2L with a matching firmware file, this switches off
the fault checks for EGR, DPF or SCR the way a tune does (the disable mask
set to 0xFFFF and the fault class to 0), picked two ways: by A2L name, and
(as tunes do) every check whose OBD code belongs to the system. It then runs
the analyser's comparison and reports whether the systems it names match
what the firmware's own code table says.

Nothing read here is written anywhere: keep A2L data out of the repository.
"""
import re
import struct
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]

from a2l import fit_base, load_image, read_a2l  # noqa: E402
from check_damos import pairs  # noqa: E402
from changes import fault_changes  # noqa: E402
from obd import find_codes, summarise, system_of  # noqa: E402

# A2L fault check names -> system, for the expected answer
NAME_SYSTEMS = {"egr": r"EGR", "dpf": r"PFlt", "scr": r"SCR|UDos"}


def tables(a2l, image):
    found = defaultdict(dict)
    for c in a2l.characteristics.values():
        m = re.match(r"(DFC_DisblMsk2?|DFES_Cls|DFES_DTCO)\.(DFC_\w+)$", c.name)
        if m:
            offset = image.offset(c.address)
            if offset is not None:
                found[m.group(1).rstrip("2")][m.group(2)] = offset
    return found


def simulate(ori, t, names, masks=True, classes=True):
    mod = bytearray(ori)
    for n in names:
        if masks and n in t["DFC_DisblMsk"]:
            struct.pack_into("<H", mod, t["DFC_DisblMsk"][n], 0xFFFF)
        if classes and n in t["DFES_Cls"]:
            mod[t["DFES_Cls"][n]] = 0
    return bytes(mod)


def main(root, only=None):
    for a2l_path, fw in pairs(root):
        if only and only.lower() not in str(a2l_path).lower():
            continue
        a2l = read_a2l(a2l_path)
        image = load_image(fw)
        if image is None or fit_base(a2l, image) is None or image.match < 0.9:
            continue
        t = tables(a2l, image)
        if not t.get("DFC_DisblMsk") or not t.get("DFES_Cls"):
            continue
        ori = image.data
        print(f"\n## {a2l_path.parent.name[:60]}  ({len(t['DFES_Cls'])} checks)")
        dtco = t.get("DFES_DTCO", {})
        code_of = {n: struct.unpack_from("<H", ori, o)[0] for n, o in dtco.items()}
        for system, pattern in NAME_SYSTEMS.items():
            # Checks named for the system, and (as tunes do it) every check
            # whose code belongs to the system
            for how in ("by name", "by code"):
                if how == "by name":
                    names = [n for n in t["DFES_Cls"] if re.search(pattern, n)]
                else:
                    names = [n for n, w in code_of.items() if (system_of(w) or ("",))[0] == system]
                names = [n for n in names if n in t["DFC_DisblMsk"] and n in t["DFES_Cls"]]
                if len(names) < 6:
                    continue
                coded = sum(1 for n in names if n in t.get("DFES_DTCO", {})
                            and struct.unpack_from("<H", ori, t["DFES_DTCO"][n])[0])
                for label, kw in (("masks+classes", {}), ("classes only", {"masks": False})):
                    mod = simulate(ori, t, names, **kw)
                    start = time.time()
                    f = fault_changes(ori, mod)
                    said = [s["key"] for s in f["systems"]]
                    # Did the search find the real code table?
                    entries = (sorted(t["DFC_DisblMsk"][n] for n in names) if kw.get("masks", True)
                               else sorted(t["DFES_Cls"][n] for n in names))
                    first = min(names, key=lambda n: (t["DFC_DisblMsk"] if kw.get("masks", True) else t["DFES_Cls"])[n])
                    found = find_codes(ori, entries, 2 if kw.get("masks", True) else 1)
                    table = ("right table" if found and found["first_code_offset"] == t.get("DFES_DTCO", {}).get(first)
                             else "WRONG table" if found else "no table")
                    # What the real code table says about these checks
                    true_codes = [struct.unpack_from("<H", ori, t["DFES_DTCO"][n])[0]
                                  for n in names if n in t.get("DFES_DTCO", {})]
                    truth = [g["key"] for g in summarise(w for w in true_codes if w)["systems"]]
                    status = ("right" if said == truth else "WRONG")
                    print(f"  {system:4} {how:7} {label:14} {len(names):3} checks ({coded} with OBD codes): "
                          f"{status}: said {','.join(said) or '-'}, codes say {','.join(truth) or '-'}; "
                          f"{table} score {found and found['score']}/{len(entries)}  [{len(f['obd_codes'])} codes, {time.time() - start:.1f}s]")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".", sys.argv[2] if len(sys.argv) > 2 else None)
