"""Naming the emission systems behind switched-off fault checks. The files
are built here byte by byte in the Bosch EDC17 layout (parallel tables of
fault classes, disable masks and OBD codes), so no calibration data is kept
in the repository."""
import random
import struct

from changes import describe_changes
from obd import find_codes, obd_code, summarise

CHECKS = 400
CLASSES_AT = 0x0800     # u8 per check
MASKS_AT = 0x2000       # u16 per check
CODES_AT = 0x9000       # u16 per check
EGR = range(150, 214, 2)   # the checks a tune switches off, among others
EGR_CODES = [0x0403, 0x0401, 0x0404, 0x0400, 0, 0x046C, 0x2413, 0x0405]


def other_codes(rng):
    """Codes of the checks that stay on: sensors, CAN, injectors, no
    emission ones, as a real table mixes them."""
    pools = [range(0x0100, 0x0130), range(0x0200, 0x0210), range(0x0300, 0x0310),
             range(0x0560, 0x0570), range(0x0600, 0x0610), range(0x1100, 0x1110),
             range(0x2100, 0x2110), range(0x2600, 0x2610), range(0xD000, 0xD030),
             range(0xFE00, 0xFE10)]
    return [0 if rng.random() < 0.2 else rng.choice(rng.choice(pools)) for _ in range(CHECKS)]


def ecu(codes):
    data = bytearray(0x20000)
    for i in range(CHECKS):
        data[CLASSES_AT + i] = 3
        struct.pack_into("<H", data, CODES_AT + 2 * i, codes[i])
    return data


def egr_off(data):
    mod = bytearray(data)
    for i in EGR:
        struct.pack_into("<H", mod, MASKS_AT + 2 * i, 0xFFFF)
        mod[CLASSES_AT + i] = 0
    return bytes(mod)


def table_with_egr():
    codes = other_codes(random.Random(1))
    for k, i in enumerate(EGR):
        codes[i] = EGR_CODES[k % len(EGR_CODES)]
    return codes


def test_codes_are_shown_as_text():
    assert obd_code(0x0401) == "P0401"
    assert obd_code(0x2BA9) == "P2BA9"
    assert obd_code(0xD025) == "U1025"


def test_a_few_stray_codes_do_not_name_a_system():
    # two DPF codes among EGR ones are too few to say the DPF is off
    words = [0x0400, 0x0401, 0x0403] * 4 + [0x2002, 0x2453, 0x2453]
    assert [g["key"] for g in summarise(words)["systems"]] == ["egr"]


def test_switched_off_egr_is_named_from_its_codes():
    ori = bytes(ecu(table_with_egr()))
    changes = describe_changes(ori, egr_off(ori))
    faults = changes["faults"]
    assert faults["verified"]
    (system,) = faults["systems"]
    assert system["key"] == "egr"
    assert system["codes"] == ["P0400", "P0401", "P0403", "P0404", "P0405", "P046C", "P2413"]
    assert ("EGR fault codes switched off: P0400, P0401, P0403, P0404, P0405, P046C "
            "and 1 more") in changes["summary"]


def test_search_finds_the_code_table_from_masks_or_classes():
    ori = bytes(ecu(table_with_egr()))
    masks = [MASKS_AT + 2 * i for i in EGR]
    classes = [CLASSES_AT + i for i in EGR]
    assert find_codes(ori, masks, 2)["first_code_offset"] == CODES_AT + 2 * EGR[0]
    assert find_codes(ori, classes, 1)["first_code_offset"] == CODES_AT + 2 * EGR[0]


def test_nothing_is_named_without_a_code_table():
    # Some software leaves the OBD code table empty: say nothing then
    ori = bytes(ecu([0] * CHECKS))
    changes = describe_changes(ori, egr_off(ori))
    assert changes["faults"]["fault_checks_off"] == len(EGR)
    assert changes["faults"]["systems"] == []
    assert not any("EGR" in line for line in changes["summary"])


def test_a_wiped_map_area_is_not_read_as_switched_off_checks():
    # A solid run of changed entries is a map the tune blanked
    ori = bytes(ecu(table_with_egr()))
    mod = bytearray(ori)
    for i in range(EGR[0], EGR[-1] + 1):
        struct.pack_into("<H", mod, MASKS_AT + 2 * i, 0xFFFF)
    masks = [MASKS_AT + 2 * i for i in range(EGR[0], EGR[-1] + 1)]
    assert find_codes(ori, masks, 2) is None


def test_a_numbered_table_is_not_read_as_codes():
    # IDs counting up (here through P0400, P0401, ... at the switched-off
    # checks) are not a code table
    ori = bytes(ecu([0x0400 - EGR[0] + i for i in range(CHECKS)]))
    assert describe_changes(ori, egr_off(ori))["faults"]["systems"] == []
