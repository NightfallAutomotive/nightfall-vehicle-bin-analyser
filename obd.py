"""Standard OBD fault codes in Bosch EDC17 files, and the emission systems
they belong to.

Bosch keeps one entry per fault check in several tables, all in the same
order: the disable masks and fault classes that tunes change, and a table of
the standard OBD code each check reports (two bytes per code, SAE J2012
encoding: the top two bits are the letter P, C, B or U, then the digits).

The code table's place differs per software, but for every check the code
sits at the same distance from its disable mask (or from its fault class,
two bytes per class byte). So the switched-off checks themselves show where
it is: at the right distance they all land on codes, and so does every
check in between.

Code groups below follow SAE J2012 and were checked against the fault check
names in Bosch EDC17 A2L files (EGR, DPF and SCR checks).
"""
from __future__ import annotations

from collections import Counter
from itertools import accumulate

# How far after the switched-off entries the code table can start. In the
# A2Ls checked it was 13-200 KB after the disable masks and 23-370 KB after
# the fault classes.
SEARCH_BYTES = 0x80000
MIN_ENTRIES = 10
# Switched-off entries more than this many checks from the rest are left out
MAX_GAP = 400
# A run of at least MIN_SOLID entries with this share of them changed
MIN_SOLID = 16
MAX_SOLID = 0.9
# Switched-off checks tried at every distance before checking all of them
SAMPLE = 16
# Share of switched-off checks that must land on a code or a zero
MIN_VALID = 0.9
# The stretch of the code table from the first switched-off check to the
# last: nearly all codes or zeros (real tables: 95-100%), mostly real codes,
# and some of them P2xxx, P3xxx or U codes, which tables of small numbers
# that also read as P0xxx don't have
MIN_REGION = 0.9
MIN_NONZERO = 0.4
MIN_HIGH = 0.1
# Switched-off checks that must land on an EGR / DPF / AdBlue / swirl code,
# less the checks left on in between that report the same codes
MIN_HITS = 3
HIT_SHARE = 0.4
# Share of switched-off checks whose code is one more than the one before:
# numbered tables count up like that, real code tables repeat and jump
MAX_COUNTING = 0.3
# Share of switched-off checks whose codes rise one after another
MAX_RISING = 0.8
# Words either side of the switched-off checks that must look like codes too
PAD = 64
# Different code families (first two characters after the letter, e.g.
# P04, P24, U3E) in that stretch
MIN_FAMILIES = 8
# A system is named when at least this many switched-off checks report it,
# and they are at least this share of the checks with emission codes
MIN_SYSTEM_CHECKS = 3
MIN_SYSTEM_SHARE = 0.2
# ...with at least this many different codes
MIN_SYSTEM_CODES = 3

# (system, plain words, code ranges): "P0400" to "P040F" is ("P0400", "P040F")
SYSTEMS = [
    ("egr", "EGR", [
        ("P0400", "P040F"), ("P041C", "P041F"), ("P042E", "P042F"),
        ("P046C", "P046F"), ("P0486", "P0490"), ("P049D", "P049D"),
        ("P2413", "P2413"), ("P2425", "P2427"), ("P2457", "P2457"),
    ]),
    ("dpf", "DPF", [
        ("P2002", "P2003"), ("P200C", "P200D"), ("P242F", "P242F"), ("P244A", "P244D"),
        ("P2452", "P2459"), ("P2463", "P2463"),
    ]),
    ("scr", "AdBlue / SCR", [
        ("P203F", "P20FF"), ("P2200", "P2215"), ("P229E", "P22A1"), ("P2BA0", "P2BAF"),
        ("U010E", "U010E"), ("U029D", "U029E"),
    ]),
    # P200C-P200F are DPF and catalyst over-temperature, not flaps
    ("swirl", "Swirl / intake flaps", [("P2004", "P200B"), ("P2010", "P2019")]),
]


def obd_code(word):
    """Two-byte SAE code to text, e.g. 0x0401 -> "P0401"."""
    return "PCBU"[word >> 14] + f"{(word >> 12) & 3}{word & 0xFFF:03X}"


def _code_word(text):
    return ("PCBU".index(text[0]) << 14) | (int(text[1]) << 12) | int(text[2:], 16)


_RANGES = [(key, label, _code_word(a), _code_word(b))
           for key, label, ranges in SYSTEMS for a, b in ranges]


def system_of(word):
    for key, label, lo, hi in _RANGES:
        if lo <= word <= hi:
            return key, label
    return None


# Per two-byte value: a P or U code (real tables use hex digits freely, e.g.
# P06DA, P2BA0, U3E00) or zero; a P2xxx/P3xxx/U code; an emission code
_OKAY = bytes(1 if w >> 14 in (0, 3) else 0 for w in range(65536))
_HIGH = bytes(1 if w >= 0x2000 and _OKAY[w] else 0 for w in range(65536))
_SYSTEM = bytes(1 if system_of(w) else 0 for w in range(65536))


def _sums(words, table):
    return list(accumulate((table[w] for w in words), initial=0))


def main_block(entries, width):
    """The switched-off entries that sit together in one table: a tune also
    changes other bytes that read like a cleared class or a disable mask,
    and one stray far away would stretch the search over other data."""
    groups = [[entries[0]]] if entries else []
    for e in entries[1:]:
        if (e - groups[-1][-1]) // width > MAX_GAP:
            groups.append([e])
        else:
            groups[-1].append(e)
    return max(groups, key=len, default=[])


def _looks_like_codes(got, region):
    """Codes, not other data that reads as codes: a real code table mixes
    many code families (P04.., P06.., P24.., U3E..) and jumps up and down.
    Numbered or sorted tables rise; smooth calibration values (around
    8,000 reads as P1Fxx-P20xx) stay in a few families."""
    nonzero = [w for w in got if w]
    pairs = list(zip(nonzero, nonzero[1:]))
    if pairs:
        if sum(1 for x, y in pairs if y == x + 1) > MAX_COUNTING * len(got):
            return False
        if len(pairs) >= 4 and sum(1 for x, y in pairs if y > x) > MAX_RISING * len(pairs):
            return False
    return len({w >> 8 for w in region if w}) >= MIN_FAMILIES


def find_codes(data, entries, width):
    """The OBD codes of switched-off checks, or None if the code table
    can't be found with confidence.

    entries are the offsets of the changed disable masks (width 2) or fault
    classes (width 1), all in one table.
    """
    entries = main_block(sorted(set(entries)), width)
    if len(entries) < MIN_ENTRIES:
        return None
    # Every entry in a solid run changed: a map area the tune wiped, not
    # fault checks picked one by one
    if len(entries) >= MIN_SOLID and len(entries) >= MAX_SOLID * ((entries[-1] - entries[0]) // width + 1):
        return None
    step = 2 // width
    first = entries[0]
    rel = [step * (e - first) // 2 for e in entries]      # in words
    span = rel[-1]
    count = len(data) // 2
    lo = (first + 2) // 2                                  # first word tried
    hi = min(count - span - 1, lo + SEARCH_BYTES // 2)
    if hi <= lo or span < MIN_ENTRIES:
        return None
    # EDC17 is little-endian; PAD more words at the end for the margin
    words = memoryview(data[:2 * count]).cast("H")[lo:min(count, hi + span + 1 + PAD)]

    # One byte per word as a little-endian int, so shifting right by 8 * r
    # moves word i + r to word i: keep only places where sampled switched-off
    # checks all land on a code or a zero
    okay = int.from_bytes(bytes(_OKAY[w] for w in words), "little")
    pick = max(1, len(rel) // SAMPLE)
    alive = (1 << 8 * (hi - lo)) - 1
    for r in rel[::pick][:SAMPLE]:
        alive &= okay >> (8 * r)
    alive = alive.to_bytes(hi - lo + 1, "little")
    if not any(alive):
        return None

    ok_sum = _sums(words, _OKAY)
    zero_sum = list(accumulate((w == 0 for w in words), initial=0))
    high_sum = _sums(words, _HIGH)
    length = span + 1
    need = max(MIN_HITS, HIT_SHARE * len(rel))
    candidates = []
    at = alive.find(1)
    while at >= 0:
        # The stretch of the table under the switched-off checks, plus a
        # margin: the code table goes on past them
        start, end = max(0, at - PAD), min(len(words), at + length + PAD)
        size = end - start
        ok = ok_sum[end] - ok_sum[start]
        nonzero = size - (zero_sum[end] - zero_sum[start])
        if (ok >= MIN_REGION * size and nonzero >= MIN_NONZERO * size
                and high_sum[end] - high_sum[start] >= MIN_HIGH * nonzero):
            got = [words[at + r] for r in rel]
            hits = sum(_SYSTEM[w] for w in got)
            if (hits >= need and sum(_OKAY[w] for w in got) >= MIN_VALID * len(got)
                    and _looks_like_codes(got, words[start:end])):
                candidates.append((hits, at, got))
        at = alive.find(1, at + 1)

    # Tunes switch off every check that reports the codes they remove. At
    # the right distance those codes hardly appear on checks left on in
    # between; shifted by a few checks, or in another table, they do.
    off = set(rel)
    best = None
    for hits, at, got in sorted(candidates, key=lambda c: -c[0]):
        if best is not None and hits <= best[0]:
            break
        codes = {w for w in got if _SYSTEM[w]}
        leaks = sum(1 for i, w in enumerate(words[at:at + length]) if w in codes and i not in off)
        score = hits - leaks
        if score >= need and (best is None or score > best[0]):
            best = (score, 2 * (lo + at), got)
    if best is None:
        return None
    score, base, got = best
    found = summarise(w for w in got if w)
    if not found["systems"]:
        return None
    # base is where the first switched-off check's code is; score is how
    # many switched-off checks back the find up
    return found | {"first_code_offset": base, "score": score}


def summarise(words):
    """Group code words by emission system. A system needs a few checks
    of its own: one or two stray codes don't name it."""
    counts = Counter(obd_code(w) for w in words)
    systems = {}
    for code, n in counts.items():
        found = system_of(_code_word(code))
        if found:
            key, label = found
            group = systems.setdefault(key, {"key": key, "label": label, "codes": [], "checks": 0})
            group["codes"].append(code)
            group["checks"] += n
    order = [key for key, _, _ in SYSTEMS]
    total = sum(g["checks"] for g in systems.values())
    named = [g for g in systems.values()
             if g["checks"] >= max(MIN_SYSTEM_CHECKS, MIN_SYSTEM_SHARE * total)
             and len(g["codes"]) >= MIN_SYSTEM_CODES]
    for group in named:
        group["codes"].sort()
    return {
        "codes": [{"code": c, "checks": n} for c, n in sorted(counts.items())],
        "systems": sorted(named, key=lambda g: order.index(g["key"])),
    }
