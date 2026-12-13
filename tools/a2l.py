"""Minimal ASAP2 (A2L) and firmware image reader, for checking the analyser
against map definitions on this machine.

Reads only what the checks need: characteristics (name, type, address,
record layout, conversion, axes), conversions and record layouts. Nothing
read from an A2L is stored in the repository.
"""
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|/\*.*?\*/|//[^\n]*|\S+', re.S)
BLOCK = re.compile(r"/begin\s+(CHARACTERISTIC|COMPU_METHOD|RECORD_LAYOUT|AXIS_PTS)\b(.*?)/end\s+\1", re.S)
AXIS = re.compile(r"/begin\s+AXIS_DESCR\b(.*?)/end\s+AXIS_DESCR", re.S)

DATATYPES = {
    "UBYTE": "B", "SBYTE": "b", "UWORD": "H", "SWORD": "h",
    "ULONG": "I", "SLONG": "i", "FLOAT32_IEEE": "f",
}


def tokens(text):
    return [t for t in TOKEN.findall(text) if not t.startswith(("/*", "//"))]


@dataclass
class Conversion:
    name: str
    kind: str
    unit: str
    coeffs: tuple = ()

    def physical(self, raw):
        """Raw integer to physical value (RAT_FUNC with b, c, f only, or linear)."""
        if self.kind == "RAT_FUNC" and len(self.coeffs) == 6:
            a, b, c, d, e, f = self.coeffs
            if a == 0 and d == 0 and e == 0 and b:
                return (raw * f - c) / b
        if self.kind == "LINEAR" and len(self.coeffs) == 2:
            a, b = self.coeffs
            return a * raw + b
        return raw

    @property
    def factor(self):
        """Physical units per raw count, when the conversion is a plain scale."""
        return self.physical(1) - self.physical(0)


@dataclass
class Axis:
    kind: str           # STD_AXIS, COM_AXIS, FIX_AXIS, ...
    quantity: str
    conversion: str
    max_points: int
    ref: str = ""       # AXIS_PTS_REF for COM_AXIS


@dataclass
class Characteristic:
    name: str
    kind: str           # VALUE, CURVE, MAP, VAL_BLK, ...
    address: int
    layout: str
    conversion: str
    axes: list = field(default_factory=list)


@dataclass
class A2L:
    characteristics: dict
    conversions: dict
    layouts: dict       # name -> list of (keyword, position, datatype)
    axis_pts: dict      # name -> (address, layout, conversion, max points)

    def unit(self, conversion_name):
        c = self.conversions.get(conversion_name)
        return c.unit if c else ""


def read_a2l(path):
    text = Path(path).read_text(encoding="latin-1")
    characteristics, conversions, layouts, axis_pts = {}, {}, {}, {}
    for match in BLOCK.finditer(text):
        kind, body = match.group(1), match.group(2)
        if kind == "CHARACTERISTIC":
            head = tokens(AXIS.split(body, 1)[0] if "AXIS_DESCR" in body else body)
            try:
                c = Characteristic(head[0], head[2], int(head[3], 0), head[4], head[6])
            except (IndexError, ValueError):
                continue
            for axis in AXIS.finditer(body):
                t = tokens(axis.group(1))
                ref = ""
                if "AXIS_PTS_REF" in t:
                    ref = t[t.index("AXIS_PTS_REF") + 1]
                try:
                    c.axes.append(Axis(t[0], t[1], t[2], int(t[3], 0), ref))
                except (IndexError, ValueError):
                    pass
            characteristics[c.name] = c
        elif kind == "COMPU_METHOD":
            t = tokens(body)
            coeffs = ()
            for key, n in (("COEFFS", 6), ("COEFFS_LINEAR", 2)):
                if key in t:
                    i = t.index(key)
                    try:
                        coeffs = tuple(float(x) for x in t[i + 1:i + 1 + n])
                    except ValueError:
                        pass
            conversions[t[0]] = Conversion(t[0], t[2], t[4].strip('"') if len(t) > 4 else "", coeffs)
        elif kind == "RECORD_LAYOUT":
            t = tokens(body)
            items = []
            for i, word in enumerate(t[1:], 1):
                if word in ("FNC_VALUES", "AXIS_PTS_X", "AXIS_PTS_Y", "NO_AXIS_PTS_X", "NO_AXIS_PTS_Y"):
                    try:
                        items.append((word, int(t[i + 1]), t[i + 2]))
                    except (IndexError, ValueError):
                        pass
            layouts[t[0]] = sorted(items, key=lambda x: x[1])
        else:  # AXIS_PTS
            t = tokens(body)
            try:
                axis_pts[t[0]] = (int(t[2], 0), t[4], t[6], int(t[8], 0))
            except (IndexError, ValueError):
                pass
    return A2L(characteristics, conversions, layouts, axis_pts)


# ---------- Firmware images ----------

def read_intel_hex(path):
    """Intel HEX to {address: bytes} runs."""
    runs, base = {}, 0
    current_start, current = None, bytearray()
    for line in Path(path).read_text(encoding="latin-1").splitlines():
        line = line.strip()
        if not line.startswith(":"):
            continue
        raw = bytes.fromhex(line[1:])
        count, addr, rtype = raw[0], (raw[1] << 8) | raw[2], raw[3]
        data = raw[4:4 + count]
        if rtype == 0:
            a = base + addr
            if current_start is not None and a == current_start + len(current):
                current += data
            else:
                if current_start is not None:
                    runs[current_start] = bytes(current)
                current_start, current = a, bytearray(data)
        elif rtype == 2:
            base = int.from_bytes(data, "big") << 4
        elif rtype == 4:
            base = int.from_bytes(data, "big") << 16
        elif rtype == 1:
            break
    if current_start is not None:
        runs[current_start] = bytes(current)
    return runs


def read_srec(path):
    runs = {}
    current_start, current = None, bytearray()
    for line in Path(path).read_text(encoding="latin-1").splitlines():
        line = line.strip()
        if len(line) < 4 or line[0] != "S" or line[1] not in "123":
            continue
        width = {"1": 2, "2": 3, "3": 4}[line[1]]
        raw = bytes.fromhex(line[2:])
        count = raw[0]
        a = int.from_bytes(raw[1:1 + width], "big")
        data = raw[1 + width:count]   # count includes address and checksum
        if current_start is not None and a == current_start + len(current):
            current += data
        else:
            if current_start is not None:
                runs[current_start] = bytes(current)
            current_start, current = a, bytearray(data)
    if current_start is not None:
        runs[current_start] = bytes(current)
    return runs


@dataclass
class Image:
    """A flat file as the analyser would get it (a full flash read), with the
    ECU address of its first byte."""
    data: bytes
    base: int
    match: float = 0.0

    def offset(self, address):
        # TriCore: 0xA... is the uncached mirror of 0x8...
        for a in (address, address ^ 0x20000000):
            o = a - self.base
            if 0 <= o < len(self.data):
                return o
        return None


FLASH_BASES = (0x80000000, 0xA0000000, 0x00000000, 0x00800000, 0x09000000)


def load_image(path):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".hex", ".h32", ".ihex"):
        runs = read_intel_hex(path)
    elif suffix in (".s19", ".s28", ".s37", ".mot", ".srec"):
        runs = read_srec(path)
    else:
        return Image(path.read_bytes(), None)
    if not runs:
        return None
    # Fold the TriCore uncached mirror (0xA...) onto 0x8...
    folded = {}
    for a, d in runs.items():
        if 0xA0000000 <= a < 0xA8000000:
            a -= 0x20000000
        folded[a] = d
    # Keep the biggest cluster of runs (program flash), not far-off data flash
    clusters = []
    for a in sorted(folded):
        end = a + len(folded[a])
        if clusters and a - clusters[-1][1] < 0x100000:
            clusters[-1][1] = max(clusters[-1][1], end)
            clusters[-1][2] += len(folded[a])
        else:
            clusters.append([a, end, len(folded[a])])
    lo, hi, _ = max(clusters, key=lambda c: c[2])
    flat = bytearray(b"\xff" * (hi - lo))
    for a, d in folded.items():
        if lo <= a < hi:
            flat[a - lo:a - lo + len(d)] = d
    return Image(bytes(flat), lo)


def fit_base(a2l, image, candidates=None):
    """For a plain .bin, find the ECU address of byte 0: the base at which the
    most inline map and curve size words agree with the A2L."""
    tried = [image.base] if image.base is not None else (candidates or FLASH_BASES)
    best, best_hits, considered = None, -1, 0
    sample = [c for c in a2l.characteristics.values()
              if c.kind in ("CURVE", "MAP") and c.axes and c.axes[0].kind == "STD_AXIS"][:3000]
    for base in tried:
        hits = considered = 0
        for c in sample:
            layout = a2l.layouts.get(c.layout, [])
            first = layout[0] if layout else None
            if not first or first[0] != "NO_AXIS_PTS_X":
                continue
            o = c.address - base
            if not 0 <= o < len(image.data) - 2:
                o = (c.address ^ 0x20000000) - base
            if not 0 <= o < len(image.data) - 2:
                continue
            considered += 1
            fmt = DATATYPES.get(first[2], "H")
            size = struct.calcsize(fmt)
            for e in "<>":
                n = struct.unpack_from(e + fmt, image.data, o)[0]
                if 1 <= n <= c.axes[0].max_points:
                    hits += 1
                    break
        if hits > best_hits:
            best, best_hits, best_considered = base, hits, considered
    image.base = best
    # Share of inline maps whose size words agree: low means the file is a
    # different software version from the A2L
    image.match = best_hits / best_considered if best_considered else 0.0
    return best
