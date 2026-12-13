"""Check the torque limiter search against A2L map definitions.

    python tools/check_damos.py "D:/Nightfall WinOLS Database/92 - Damos Files"

For every diesel A2L with a firmware file (.hex, .s19 or .bin) beside it,
this finds where the A2L says the engine-protection torque limiters are,
runs the single-file search on the firmware, and reports whether what the
analyser shows first is one of them. Library builds whose limiters are flat
placeholders are skipped.

Nothing read here is written anywhere: A2L files are the manufacturer's,
so keep them out of the repository.
"""
import bisect
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]

from a2l import fit_base, load_image, read_a2l  # noqa: E402
from analyzer import find_bosch_limiters  # noqa: E402

DIESEL = ("EDC16", "EDC17", "DDE", "TDI")
FIRMWARE = (".hex", ".s19", ".bin")


def pairs(root):
    seen = set()
    for a2l in sorted(Path(root).rglob("*")):
        if a2l.suffix.lower() != ".a2l" or "patch" in a2l.name.lower():
            continue
        if not any(k in str(a2l).upper() for k in DIESEL):
            continue
        firmware = [p for p in list(a2l.parent.glob("*")) + list(a2l.parent.glob("*/*"))
                    if p.is_file() and p.suffix.lower() in FIRMWARE and p.stat().st_size > 400_000]
        key = str(a2l).lower()
        if firmware and key not in seen:
            seen.add(key)
            yield a2l, max(firmware, key=lambda p: p.stat().st_size)


def check(a2l_path, firmware_path):
    a2l = read_a2l(a2l_path)
    image = load_image(firmware_path)
    if image is None or fit_base(a2l, image) is None:
        return "no image", ""
    if image.match < 0.9:
        return "other software", f"only {image.match:.0%} of the A2L's maps line up with this file"
    # Engine-protection torque limits: Nm maps and curves over engine speed
    limits = {}
    for c in a2l.characteristics.values():
        if (c.kind in ("MAP", "CURVE") and c.name.startswith("EngPrt_trqLim")
                and a2l.unit(c.conversion) == "Nm"):
            offset = image.offset(c.address)
            if offset is not None:
                limits[offset] = c.name
    if not limits:
        return "no limiter in A2L", ""

    found = [lim for lim in find_bosch_limiters(image.data) if lim["kind"] != "curve"]
    if not found:
        return "MISSED", ""
    starts = sorted(limits)
    i = bisect.bisect_right(starts, found[0]["offset"]) - 1
    # The values sit at most a few hundred bytes after the map's first word
    if i >= 0 and found[0]["offset"] - starts[i] < 400:
        return "ok", f"{limits[starts[i]]}, {found[0]['peak_nm']:g} Nm"
    return "WRONG MAP", f"0x{found[0]['offset']:X}"


def main(root):
    results = []
    for a2l_path, firmware_path in pairs(root):
        if "_LIB" in str(a2l_path).upper():
            continue  # library builds: flat placeholder limits
        status, detail = check(a2l_path, firmware_path)
        results.append(status)
        print(f"{status:18} {a2l_path.parent.name[:60]:60} {detail}")
    judged = [r for r in results if r in ("ok", "MISSED", "WRONG MAP")]
    print(f"\n{judged.count('ok')} of {len(judged)} found the right limiter "
          "(files from other software, or whose A2L names no limiter, left out)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
