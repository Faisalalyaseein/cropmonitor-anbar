"""Sign-in switched off: the dashboard opens straight away, on this computer only."""
import json

from dashboard.server.accounts import Accounts
from test_server import ask, post, served  # noqa: F401


def opened(server):
    server.login, server.cookie = False, ""
    return server


def test_the_page_and_the_data_need_no_account(served):
    server = opened(served)
    me = json.loads(ask(server, "/api/me")[2])
    assert me["user"]["role"] == "admin" and me["user"]["local"] and me["setup"] is False
    assert ask(server, "/api/fields")[0] == 200 and ask(server, "/api/labels")[0] == 200
    for path in ("/", "/login.html"):
        assert b'id="nav-map"' in ask(server, path)[2]
    assert ask(server, "/api/users")[0] == 403                       # no accounts to manage


def test_entering_works_and_is_still_refused_from_elsewhere(served):
    server = opened(served)
    uid = json.loads(ask(server, "/api/fields")[2])["features"][0]["properties"]["id"]
    body = {"uids": [uid], "change": {"cls": "ANN", "crop": "شعير"}, "entry": {}}
    assert post(server, "/api/labels", body, origin=False)[0] == 403
    assert post(server, "/api/labels", body, headers={"Origin": "http://example.test"})[0] == 403
    assert ask(server, "/api/fields", host="example.test")[0] == 403
    status, _, answer = post(server, "/api/labels", body)
    assert status == 200 and answer["records"][uid]["by"] == server.local_user["username"]


def test_sign_in_comes_back_when_switched_on(served):
    served.cookie = ""
    assert ask(served, "/api/fields")[0] == 401
