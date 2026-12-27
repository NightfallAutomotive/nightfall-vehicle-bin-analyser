"""Known-edit database and matching originals by contents."""
import gzip
import json
import random

from changes import OriLibrary, analyse_single
from known_edits import DB_VERSION, KNOWN_EDITS_FILE, KnownEdits, edit_runs, sha1

SIZE = 512 * 1024


def make_ori(seed=1):
    rnd = random.Random(seed)
    return bytes(rnd.randrange(256) for _ in range(SIZE))


def patch(data, changes):
    out = bytearray(data)
    for off, new in changes:
        out[off:off + len(new)] = new
    return bytes(out)


EGR = [(1000, b"\xff\xff" * 40), (5000, b"\x00" * 30)]
DPF = [(9000, b"\xff\xff" * 50)]


def write_db(folder, ori, tunes):
    db = {"version": DB_VERSION, "originals": {sha1(ori): [
        {"hash": sha1(t), "labels": labels, "changed_bytes": 0, "runs": edit_runs(ori, t)} for labels, t in tunes
    ]}}
    with gzip.open(folder / KNOWN_EDITS_FILE, "wt", encoding="utf-8") as fh:
        json.dump(db, fh)


def test_edit_runs_hold_only_changed_bytes():
    ori = make_ori()
    mod = patch(ori, [(10, bytes([ori[10] ^ 1, ori[11] ^ 1])), (20, bytes([ori[20] ^ 1]))])
    assert edit_runs(ori, mod) == [[10, mod[10:12].hex()], [20, mod[20:21].hex()]]


def test_identical_contains_and_unknown(tmp_path):
    ori = make_ori()
    egr, dpf = patch(ori, EGR), patch(ori, DPF)
    write_db(tmp_path, ori, [(["EGR off"], egr), (["DPF/FAP off"], dpf)])
    known = KnownEdits(tmp_path)

    m = known.match(ori, egr)
    assert m["matches"][0]["labels"] == ["EGR off"] and m["matches"][0]["identical"]
    assert m["summary"][0].startswith("Identical to a known tune for this software: EGR off")

    both = known.match(ori, patch(ori, EGR + DPF))
    names = {tuple(x["labels"]): x for x in both["matches"]}
    assert set(names) == {("EGR off",), ("DPF/FAP off",)}
    assert not any(x["identical"] for x in both["matches"])
    assert all(line.startswith("Contains the changes") for line in both["summary"])

    other = known.match(ori, patch(ori, [(20000, b"\x12" * 64)]))
    assert other["known_tunes"] == 2 and other["matches"] == []

    assert known.match(make_ori(2), egr) is None   # nothing known about that original


def test_library_matches_files_without_software_number_by_contents(tmp_path):
    ori = make_ori(3)
    (tmp_path / f"nosw_{SIZE}_test.bin").write_bytes(ori)
    (tmp_path / f"nosw_{SIZE}_other.bin").write_bytes(make_ori(4))
    tune = patch(ori, EGR)
    write_db(tmp_path, ori, [(["Stage 1"], tune)])
    lib = OriLibrary(tmp_path)

    path, sw, ref = lib.find(tune)
    assert path.name == f"nosw_{SIZE}_test.bin" and sw is None and ref == ori
    assert lib.find(make_ori(5)) is None           # an unrelated file finds nothing

    result = analyse_single(tune, "x.bin", lib)
    assert result["comparison"]["mode"] == "library_contents"
    assert result["known_edits"]["summary"][0].startswith("Identical to a known tune for this software: Stage 1")


def test_packed_database_round_trip(tmp_path):
    import gzip
    import json
    from known_edits import pack
    ori = bytes(range(256)) * 4
    mod = bytearray(ori)
    mod[100:110] = b"\xaa" * 10
    tune = {"hash": sha1(bytes(mod)), "labels": ["Stage 1"], "changed_bytes": 10, "runs": edit_runs(ori, bytes(mod))}
    with gzip.open(tmp_path / KNOWN_EDITS_FILE, "wt", encoding="utf-8") as fh:
        json.dump({"version": DB_VERSION, "originals": {sha1(ori): pack([tune])}}, fh)
    known = KnownEdits(tmp_path)
    assert known.tunes_for(sha1(ori)) == [tune]
    assert known.match(ori, bytes(mod))["matches"][0]["identical"]
