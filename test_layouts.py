"""Bosch map layouts learned from checking the analyser against A2L map
definitions. The files are built here byte by byte, so no calibration data
is needed (or kept) in the repository."""
import struct

import analyzer
from analyzer import analyse, find_bosch_limiters
from changes import pattern_checks

# EDC17: little-endian, engine speed raw = 2 x rpm, torque raw = 10 x Nm
RPM_RAW = [1400, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000, 11000]
TORQUE = [2000, 2600, 3200, 3600, 3800, 3800, 3600, 3200, 2600, 1500, 0]


def variant_map(variant_torques):
    """[n_rpm, n_variants, rpm axis, 0, 1, 2..., values per rpm point]"""
    ny = len(variant_torques)
    values = [variant_torques[k][i] for i in range(len(RPM_RAW)) for k in range(ny)]
    words = [len(RPM_RAW), ny, *RPM_RAW, *range(ny), *values]
    return struct.pack(f"<{len(words)}h", *words)


def file_with(block, at=0x1000, size=0x10000):
    data = bytearray(size)
    data[at:at + len(block)] = block
    return bytes(data)


def test_rpm_by_coding_variant_limiter_is_found_in_one_file():
    # Three power versions of one engine; the strongest is reported
    stronger = [round(v * 1.2) for v in TORQUE]
    data = file_with(variant_map([TORQUE, TORQUE, stronger]))
    (limiter,) = find_bosch_limiters(data)
    assert limiter["kind"] == "variant_map"
    assert limiter["peak_nm"] == 456.0
    assert limiter["variants"] == 3
    assert "strongest of 3 coding variants" in pattern_checks(data)["findings"][0]


def test_rpm_by_coding_variant_limiter_is_graphed_when_raised():
    ori = file_with(variant_map([TORQUE, TORQUE, TORQUE]))
    tuned = [v + 600 if v else 0 for v in TORQUE]
    stage = file_with(variant_map([tuned, tuned, tuned]))
    result = analyse(ori, stage)
    assert result["map_type"] == "torque_limiter"
    assert result["candidate"]["layout"] == "bosch_variant_map"
    assert result["summary"]["peak_ori"] == 380.0
    assert result["summary"]["peak_stage1"] == 440.0


def test_map_with_rpm_axis_first_is_not_read_as_a_torque_curve(monkeypatch):
    # An injection map: [n_rpm, n_quantity, rpm axis, quantity axis (0.01 mg), values].
    # Read as a curve from its first word, the second size word joins the rpm
    # axis and the quantity axis looks like a torque curve.
    rpm = [1300, 1600, 2000, 2500, 3000, 3500, 4000, 4500, 5000, 6000, 7000, 8000, 8400, 9000]
    quantity = [0, 500, 750, 1250, 1750, 2500, 3000, 4000, 5000, 6500]
    values = [1500] * (len(rpm) * len(quantity))
    words = [len(rpm), len(quantity), *rpm, *quantity, *values]
    data = file_with(struct.pack(f"<{len(words)}h", *words))
    assert find_bosch_limiters(data) == []

    # Without the check it would be taken for a torque limiter
    monkeypatch.setattr(analyzer, "_inside_map", lambda *args: False)
    assert any(r["kind"] == "curve" for r in find_bosch_limiters(data))
