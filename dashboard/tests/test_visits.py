"""The field visit loop: a list goes out as a Mergin project, filled answers come back. Invented data only."""
import io
import json
import zipfile

import pandas as pd
import pyogrio
import pytest

from conftest import CRS  # noqa: F401
from dashboard.server import visits
from test_accounts import people  # noqa: F401  (a server with a viewer, an admin and a super admin)
from test_edits import editor, entered  # noqa: F401
from test_server import ask, post, served  # noqa: F401
from test_shapes import SEASON, find


def export(server, places, **kw):
    return post(server, "/api/visit/export", dict(SEASON, places=places), **kw)


def unpack(raw, folder):
    zipfile.ZipFile(io.BytesIO(raw)).extractall(folder)
    return folder / "visits.gpkg"


def fill(gpkg, answers, when="2026-05-10 09:00"):
    """answers: {uid or contract_uid: {column: value}} written as a field visitor would."""
    v = pyogrio.read_dataframe(gpkg, layer="visits")
    for column in ("reached", "cls", "crop", "irr", "note", "observer"):
        v[column] = v[column].astype(object)
    for i, row in v.iterrows():
        given = answers.get(row.uid if row.kind == "field" else row.contract_uid)
        if given:
            v.loc[i, "visit_time"] = pd.Timestamp(when)
            for column, value in given.items():
                v.loc[i, column] = value
    pyogrio.write_dataframe(v, gpkg, layer="visits", driver="GPKG")
    return gpkg


def send(server, raw, query=""):
    status, headers, body = ask(server, "/api/visit/import" + query, method="POST",
                                headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(raw)),
                                         "Origin": f"http://127.0.0.1:{server.server_address[1]}"}, rawbody=raw)
    return status, json.loads(body)


@pytest.fixture
def listed(editor, tmp_path):
    """A visit list of one field inside contract a, one outside, and contract c which nothing was planted in."""
    inside, outside = find(editor, 12, "a"), find(editor, 4, "")
    status, headers, raw = export(editor, [{"id": inside, "type": "field", "why": "check"},
                                           {"id": outside, "type": "field", "why": "outside"},
                                           {"id": "c", "type": "contract", "why": "notplanted"}])
    assert status == 200 and headers["Content-Type"] == "application/zip"
    return editor, unpack(raw, tmp_path / "project"), inside, outside, raw


def test_the_list_is_a_project_with_empty_answers(listed):
    server, gpkg, inside, outside, raw = listed
    assert sorted(zipfile.ZipFile(io.BytesIO(raw)).namelist()) == ["CropMonitor_Visits.qgz", "README_ar.txt", "visits.gpkg"]
    v = pyogrio.read_dataframe(gpkg, layer="visits")
    assert sorted(v["no"]) == [1, 2, 3] and set(v.kind) == {"field", "contract"}
    assert v.reached.isna().all() and v.cls.isna().all()
    assert set(v.holder.fillna("")) == {""}                  # the sample names of the test data never go out
    assert sorted(pyogrio.list_layers(gpkg)[:, 0]) == ["list_cls", "list_crop", "outlines", "visits"]
    project = zipfile.ZipFile(gpkg.parent / "CropMonitor_Visits.qgz")
    text = project.read(project.namelist()[0]).decode("utf-8")
    assert 'name="theMapCanvas"' in text and "DefaultViewExtent" in text and "./visits.gpkg|layername=visits" in text


def test_answers_set_the_class_keep_a_record_and_undo_as_one(listed):
    server, gpkg, inside, outside, _ = listed
    fill(gpkg, {inside: {"reached": "yes", "cls": "PER", "note": "نخيل"},
                outside: {"reached": "no"},
                "c": {"reached": "seen", "cls": "FAL"}})
    status, answer = send(server, gpkg.read_bytes())
    assert status == 200
    report = answer["report"]
    assert (report["added"], report["labelled"], report["away"]) == (3, 1, 1)
    label = answer["records"][inside]
    assert (label["cls"], label["source"], label["confidence"], label["observed"]) == ("PER", "زيارة ميدانية", "أكيد", "2026-05-10")
    assert outside not in answer["records"]
    assert answer["visits"]["c"][0]["cls"] == "FAL" and answer["visits"][inside][0]["note"] == "نخيل"
    assert send(server, gpkg.read_bytes())[1]["report"]["known"] == 3
    status, _, undone = post(server, "/api/undo", {})
    assert status == 200 and undone["visits"] == {} and undone["records"][inside] is None


def test_a_late_visit_does_not_rewrite_the_season_unless_asked(listed):
    server, gpkg, inside, _, _ = listed
    fill(gpkg, {inside: {"reached": "yes", "cls": "ANN", "crop": "حنطة"}}, when="2026-12-01 10:00")
    report = send(server, gpkg.read_bytes())[1]["report"]
    assert (report["late"], report["labelled"]) == (1, 0)
    post(server, "/api/undo", {})
    status, answer = send(server, gpkg.read_bytes(), "?force=1")
    assert answer["report"]["labelled"] == 1 and answer["records"][inside]["crop"] == "حنطة"


def test_what_is_not_on_the_lists_is_left_out(listed):
    server, gpkg, inside, outside, _ = listed
    fill(gpkg, {inside: {"reached": "yes", "cls": "XXX"}, outside: {"reached": "yes", "cls": "ANN"}})
    report = send(server, gpkg.read_bytes())[1]["report"]
    assert (report["wrong"], report["nocrop"], report["labelled"], report["added"]) == (1, 1, 0, 1)


def test_a_zipped_project_folder_is_read_too(listed, tmp_path):
    server, gpkg, inside, _, _ = listed
    fill(gpkg, {inside: {"reached": "yes", "cls": "BAR"}})
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
        z.write(gpkg, "my project/visits.gpkg")
        z.writestr("my project/photo.jpg", b"x")
    assert send(server, packed.getvalue())[1]["report"]["added"] == 1


def test_bad_files_and_bad_requests(listed):
    server, gpkg, inside, _, _ = listed
    for raw in (b"nothing", b"PK\x03\x04broken", b"SQLite format 3\x00" + b"0" * 100):
        status, answer = send(server, raw)
        assert status == 400 and "visits.gpkg" in answer["error"]
    assert entered(server)["visits"] == {}
    assert export(server, [])[0] == 400
    assert export(server, [{"id": "nothing", "type": "field", "why": "check"}])[0] == 400
    assert export(server, [{"id": inside, "type": "field", "why": "because"}])[0] == 400


def test_a_viewer_can_do_neither(served):
    assert export(served, [{"id": "c", "type": "contract", "why": "picked"}])[0] == 403
    assert send(served, b"nothing")[0] == 403


def test_a_sample_name_stays_home_and_a_real_one_goes(listed, tmp_path):
    server, _, _, _, _ = listed
    post(server, "/api/holder", {"contract": "c", "name": "اسم حقيقي للتجربة", "number": "C-9"})
    raw = export(server, [{"id": "c", "type": "contract", "why": "picked"}])[2]
    v = pyogrio.read_dataframe(unpack(raw, tmp_path / "again"), layer="visits")
    assert v.holder[0] == "اسم حقيقي للتجربة" and v.contract_no[0] == "C-9"
