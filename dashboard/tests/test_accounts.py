"""Slice 3b: accounts, signing in and what each role may do. Invented accounts only."""
import json

import pytest

from dashboard.server import accounts as A
from dashboard.server.accounts import Accounts, Refused
from test_server import PASSWORD, ask, cookie_of, post, served  # noqa: F401  (served is a fixture)


@pytest.fixture
def people(served):
    served.accounts.create("boss", PASSWORD, "super", must_change=False)
    served.accounts.create("editor", PASSWORD, "admin", must_change=False)
    return served


def test_passwords_are_not_kept_as_written(tmp_path):
    acc = Accounts(str(tmp_path / "u.sqlite"))
    acc.create("sara", PASSWORD, "viewer")
    acc.create("omar", PASSWORD, "viewer")
    assert PASSWORD.encode() not in (tmp_path / "u.sqlite").read_bytes()
    with acc._db() as db:
        salts, hashes = zip(*[(r["salt"], r["hash"]) for r in db.execute("SELECT salt, hash FROM users")])
    assert len(set(salts)) == 2 and len(set(hashes)) == 2           # the same password looks different for each
    assert set(acc.users()[0]) == {"id", "username", "name", "role", "active", "must_change"}


def test_bad_accounts_are_refused(tmp_path):
    acc = Accounts(str(tmp_path / "u.sqlite"))
    for args in (("ab", PASSWORD, "viewer"), ("has space", PASSWORD, "viewer"), ("sara", "short", "viewer"),
                 ("sara", PASSWORD, "owner")):
        with pytest.raises(Refused):
            acc.create(*args)
    acc.create("Sara", PASSWORD, "viewer")
    with pytest.raises(Refused):
        acc.create("sara", PASSWORD, "viewer")


def test_wrong_tries_lock_the_name_for_a_while(tmp_path):
    now = [1000.0]
    acc = Accounts(str(tmp_path / "u.sqlite"), clock=lambda: now[0])
    acc.create("sara", PASSWORD, "viewer")
    for _ in range(A.MAX_TRIES):
        with pytest.raises(Refused, match=A.WRONG):
            acc.sign_in("sara", "not-the-password")
    with pytest.raises(Refused, match=A.LOCKED):
        acc.sign_in("sara", PASSWORD)
    now[0] += A.LOCK_SECONDS + 1
    token = acc.sign_in("sara", PASSWORD)
    assert acc.user(token)["username"] == "sara"
    now[0] += A.IDLE_SECONDS + 1
    assert acc.user(token) is None


def test_nothing_without_signing_in(served):
    for path in ("/api/fields", "/api/contracts", "/api/meta", "/api/users", "/tiles/ndvi/2026/winter/12/0/0.png"):
        assert ask(served, path, cookie="")[0] == 401, path
    assert ask(served, "/api/contracts", cookie="cm_session_1=made-up")[0] == 401
    for path in ("/", "/index.html"):
        status, _, body = ask(served, path, cookie="")
        assert status == 200 and b"login.js" in body and b"app.js" not in body
    me = json.loads(ask(served, "/api/me", cookie="")[2])
    assert me == {"user": None, "setup": False}


def test_sign_in_sets_a_closed_cookie_and_sign_out_ends_it(served):
    status, headers, answer = post(served, "/api/login", {"username": "LOOKER", "password": PASSWORD}, cookie="")
    assert status == 200 and answer["user"]["role"] == "viewer"
    cookie = headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    cookie = cookie.split(";")[0]
    assert ask(served, "/api/contracts", cookie=cookie)[0] == 200
    assert post(served, "/api/logout", {}, cookie=cookie)[0] == 200
    assert ask(served, "/api/contracts", cookie=cookie)[0] == 401


def test_wrong_name_and_wrong_password_answer_the_same(served):
    a = post(served, "/api/login", {"username": "looker", "password": "nope-nope"}, cookie="")
    b = post(served, "/api/login", {"username": "nobody", "password": "nope-nope"}, cookie="")
    assert a[0] == b[0] == 400 and a[2] == b[2] == {"error": A.WRONG}


def test_another_page_cannot_post(people):
    boss = cookie_of(people, "boss")
    new = {"username": "intruder", "password": PASSWORD, "role": "super"}
    assert post(people, "/api/users/create", new, cookie=boss, origin=False)[0] == 403
    assert post(people, "/api/users/create", new, cookie=boss, headers={"Origin": "http://evil.example"})[0] == 403
    assert post(people, "/api/users/create", new, cookie=boss, headers={"Content-Type": "text/plain"})[0] == 415
    assert people.accounts.find("intruder") is None


def test_only_the_super_admin_manages_accounts(people):
    for name in ("looker", "editor"):
        cookie = cookie_of(people, name)
        assert ask(people, "/api/users", cookie=cookie)[0] == 403
        new = {"username": "helper", "password": PASSWORD, "role": "super"}
        assert post(people, "/api/users/create", new, cookie=cookie)[0] == 403
        me = people.accounts.find(name)["id"]
        assert post(people, "/api/users/update", {"id": me, "role": "super"}, cookie=cookie)[0] == 403
    assert people.accounts.find("helper") is None


def test_new_account_must_change_its_password_first(people):
    boss = cookie_of(people, "boss")
    status, _, listed = post(people, "/api/users/create",
                             {"username": "helper", "name": "مساعد", "password": PASSWORD, "role": "admin"}, cookie=boss)
    assert status == 200 and any(u["username"] == "helper" and u["must_change"] for u in listed)
    helper = cookie_of(people, "helper")
    assert ask(people, "/api/contracts", cookie=helper)[0] == 403
    assert b"login.js" in ask(people, "/", cookie=helper)[2]
    assert post(people, "/api/password", {"old": PASSWORD, "new": PASSWORD}, cookie=helper)[0] == 400
    assert post(people, "/api/password", {"old": "wrong-one", "new": "another-pass-2"}, cookie=helper)[0] == 400
    assert post(people, "/api/password", {"old": PASSWORD, "new": "another-pass-2"}, cookie=helper)[0] == 200
    assert ask(people, "/api/contracts", cookie=helper)[0] == 200


def test_role_switch_off_and_reset_count_at_once(people):
    boss, editor = cookie_of(people, "boss"), cookie_of(people, "editor")
    who = people.accounts.find("editor")["id"]
    assert post(people, "/api/users/update", {"id": who, "role": "super"}, cookie=boss)[0] == 200
    assert ask(people, "/api/users", cookie=editor)[0] == 200
    assert post(people, "/api/users/update", {"id": who, "role": "viewer"}, cookie=boss)[0] == 200
    assert ask(people, "/api/users", cookie=editor)[0] == 403
    assert post(people, "/api/users/update", {"id": who, "active": False}, cookie=boss)[0] == 200
    assert ask(people, "/api/contracts", cookie=editor)[0] == 401
    assert post(people, "/api/login", {"username": "editor", "password": PASSWORD}, cookie="")[0] == 400
    assert post(people, "/api/users/update", {"id": who, "active": True}, cookie=boss)[0] == 200
    assert post(people, "/api/users/update", {"id": who, "password": "temporary-33"}, cookie=boss)[0] == 200
    again = cookie_of(people, "editor", "temporary-33")
    assert ask(people, "/api/contracts", cookie=again)[0] == 403


def test_super_admin_cannot_lock_themselves_out(people):
    boss = cookie_of(people, "boss")
    me = people.accounts.find("boss")["id"]
    for change in ({"role": "viewer"}, {"active": False}, {"password": "temporary-33"}):
        assert post(people, "/api/users/update", {"id": me, **change}, cookie=boss)[0] == 400
    assert post(people, "/api/users/update", {"id": 999, "active": False}, cookie=boss)[0] == 400
    assert post(people, "/api/users/update", {"id": "1", "active": False}, cookie=boss)[0] == 400


def test_command_makes_the_first_account_and_recovers_it(world, monkeypatch, capsys):
    from dashboard import users
    args = ["--config", str(world / "dashboard.json"), "--users-db", str(world / "u.sqlite")]
    typed = iter([PASSWORD, PASSWORD, "another-pass-2", "another-pass-2", PASSWORD, "differs-from-it"])
    monkeypatch.setattr(users.getpass, "getpass", lambda *_: next(typed))
    users.main(["create-superadmin", "boss", *args])
    acc = Accounts(str(world / "u.sqlite"))
    assert acc.find("boss")["role"] == "super" and not acc.find("boss")["must_change"]
    users.main(["reset-password", "boss", *args])
    assert acc.sign_in("boss", "another-pass-2")
    with pytest.raises(SystemExit, match="differ"):
        users.main(["reset-password", "boss", *args])
    users.main(["list", *args])
    assert "boss" in capsys.readouterr().out
