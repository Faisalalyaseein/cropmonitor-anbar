import json
import os
import shutil

from cropmonitor.cache import Manifest, _entry, merge_from


def _make(root, scenes_names, with_anc=False):
    os.makedirs(os.path.join(root, "composites", "2026-04-20_2026-05-05"), exist_ok=True)
    m = Manifest(root)
    for bid in scenes_names:
        p = os.path.join(root, "composites", "2026-04-20_2026-05-05", f"{bid}_ndvi_peak.tif")
        open(p, "wb").write(b"x" * 10 + bid.encode())
        m.add(_entry(p, bid, "2026-04-20", "2026-05-05", "ndvi_peak", {"scenes": ["S2B_MSIL2A_20260425T074611_R1_T1_x"], "level": "basic"}))
    if with_anc:
        os.makedirs(os.path.join(root, "ancillary", "wet20"), exist_ok=True)
        open(os.path.join(root, "ancillary", "wet20", scenes_names[0] + ".tif"), "wb").write(b"w")
    m.save()
    return m


def test_cache_moved_to_another_folder_still_finds_files(tmp_path):
    a = tmp_path / "ali" / "cache"
    _make(str(a), ["E340N3600", "E340N3620"])
    b = tmp_path / "copy_somewhere" / "Cache2"
    shutil.copytree(a, b)
    shutil.rmtree(a)                                   # the original place is gone: the manifest still names it
    m = Manifest(str(b))
    it = m.find("E340N3600", "2026-04-20", "2026-05-05", "basic")
    assert it and os.path.exists(it["path"]) and str(b) in it["path"]


def test_merge_adds_only_what_is_missing_and_is_repeatable(tmp_path):
    mine, other = str(tmp_path / "mine"), str(tmp_path / "other")
    _make(mine, ["E340N3600"])
    _make(other, ["E340N3600", "E360N3600", "E380N3600"], with_anc=True)
    dst = Manifest(mine)
    dry = merge_from(dst, other, dry_run=True)
    assert dry["added"] == 2 and dry["kept"] == 1 and dry["ancillary"] == 1
    assert not os.path.exists(os.path.join(mine, "composites", "2026-04-20_2026-05-05", "E360N3600_ndvi_peak.tif"))
    r = merge_from(dst, other)
    assert r["added"] == 2 and r["differ"] == 0
    m2 = Manifest(mine)
    assert m2.find("E380N3600", "2026-04-20", "2026-05-05", "basic") and os.path.exists(os.path.join(mine, "ancillary", "wet20", "E340N3600.tif"))
    again = merge_from(m2, other)
    assert again["added"] == 0 and again["kept"] == 3
