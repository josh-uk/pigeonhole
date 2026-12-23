import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="pigeonhole-test-"))

from fastapi.testclient import TestClient  # noqa: E402
from joserfc import jwt  # noqa: E402
from joserfc.jwk import RSAKey  # noqa: E402

from app import auth, main  # noqa: E402

URL = "https://pigeonhole.test"
ISSUER = "https://id.test"
H = {"X-Pigeonhole": "1"}
KEY = RSAKey.generate_key(2048, {"kid": "k1"})
RealClient = httpx.AsyncClient


def browser() -> TestClient:
    return TestClient(main.app, base_url=URL, follow_redirects=False)


@pytest.fixture
def anon(monkeypatch):
    for name, value in {"PUBLIC_URL": URL, "ISSUER": ISSUER, "CLIENT_ID": "pigeon", "CLIENT_SECRET": "s3cret",
                        "GROUPS": {"admins", "coders"}, "API_TOKEN": "", "USED_LINKS": set()}.items():
        monkeypatch.setattr(auth, name, value)
    return browser()


@pytest.fixture
def web(anon):
    assert anon.post("/auth/link", data={"token": auth.new_link().split("token=")[1]}).status_code == 303
    return anon


def sign_in(monkeypatch, client, claims=None, userinfo=None, key=KEY, state=None):
    """Go through the whole sign-in against a pretend provider and return the callback's response."""
    sent = {}

    def provider(request: httpx.Request):
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(200, json={"issuer": ISSUER, **{f"{k}_endpoint": f"{ISSUER}/{k}" for k in
                                             ("authorization", "token", "userinfo")}, "jwks_uri": f"{ISSUER}/jwks"})
        if path == "/token":
            form = parse_qs(request.content.decode())
            assert form["client_secret"] == ["s3cret"] and form["code_verifier"]
            now = int(time.time())
            token = jwt.encode({"alg": "RS256", "kid": "k1"}, {
                "iss": ISSUER, "aud": "pigeon", "sub": "u1", "name": "Sam", "iat": now, "exp": now + 300,
                "nonce": sent["nonce"][0], **(claims or {})}, key)
            return httpx.Response(200, json={"id_token": token, "access_token": "at"})
        if path == "/jwks":
            return httpx.Response(200, json={"keys": [KEY.as_dict(private=False)]})
        return httpx.Response(200, json=userinfo or {"sub": "u1"})

    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kw: RealClient(transport=httpx.MockTransport(provider), **kw))
    r = client.get("/auth/login")
    assert r.status_code == 303 and r.headers["location"].startswith(f"{ISSUER}/authorization?")
    sent.update(parse_qs(urlsplit(r.headers["location"]).query))
    assert sent["redirect_uri"] == [f"{URL}/auth/callback"] and "groups" in sent["scope"][0].split()
    return client.get("/auth/callback", params={"code": "c", "state": state or sent["state"][0]})


def test_off_by_default():
    assert not auth.enabled() and not auth.problem()
    client = browser()
    assert client.get("/").status_code == 200
    assert client.get("/api/scripts").status_code == 200
    assert client.delete("/api/runs").status_code == 200  # no header needed either
    assert client.get("/api/session").json() == {"sign_in": False, "name": ""}
    assert client.get("/login").headers["location"] == "/"
    assert client.get("/auth/callback").headers["location"] == "/"
    assert client.post("/auth/link").headers["location"] == "/"


def test_everything_else_needs_a_session(anon):
    checked = 0
    for path, operations in main.app.openapi()["paths"].items():
        if path == "/api/hooks/{token}":
            continue
        for method in operations:
            url = path.replace("{sid}", "1").replace("{rid}", "1")
            r = anon.request(method, url, headers=H)
            assert r.status_code == 303 if url == "/" else r.status_code == 401, (method, path)
            checked += 1
    assert checked > 25
    for path in ("/", "/docs", "/openapi.json", "/nothing"):
        assert anon.get(path).headers["location"] == "/login"
    assert anon.get("/api/session").status_code == 401
    assert anon.post("/auth/logout", headers=H).status_code == 401
    assert anon.get("/login").status_code == 200
    assert anon.get("/static/favicon.svg").status_code == 200


def test_webhooks_and_mcp_check_their_own_tokens(anon):
    assert anon.post("/api/hooks/nope").json()["detail"] == "unknown webhook"
    main.set_setting("mcp_token", "right")
    try:
        assert anon.post("/mcp", headers={"Authorization": "Bearer wrong"}).json()["detail"] == "missing or wrong MCP token"
    finally:
        main.set_setting("mcp_token", "")


@pytest.mark.parametrize("groups", [["coders", "family"], "admins"])
def test_sign_in_with_an_allowed_group(anon, monkeypatch, groups):
    r = sign_in(monkeypatch, anon, {"groups": groups})
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert all(flag in r.headers["set-cookie"] for flag in ("__Host-pigeonhole=", "HttpOnly", "Secure", "SameSite=lax"))
    assert anon.get("/api/session").json() == {"sign_in": True, "name": "Sam"}
    assert anon.get("/").status_code == 200
    monkeypatch.setattr(auth, "GROUPS", {"others"})  # the group is taken off the list
    assert anon.get("/api/scripts").status_code == 401


def test_groups_can_come_from_userinfo(anon, monkeypatch):
    assert sign_in(monkeypatch, anon, userinfo={"sub": "u1", "groups": ["admins"]}).status_code == 303
    assert anon.get("/api/scripts").status_code == 200


@pytest.mark.parametrize("claims, userinfo", [
    ({"groups": ["family"]}, None), ({"groups": []}, None), ({}, None), ({"groups": "admins2"}, None),
    ({}, {"sub": "someone else", "groups": ["admins"]}),
])
def test_other_groups_are_refused(anon, monkeypatch, claims, userinfo):
    assert sign_in(monkeypatch, anon, claims, userinfo).status_code == 403
    assert anon.get("/api/scripts").status_code == 401


@pytest.mark.parametrize("bad", [
    {"claims": {"aud": "another"}}, {"claims": {"iss": "https://evil.test"}}, {"claims": {"exp": 1}},
    {"claims": {"nonce": "x"}}, {"key": RSAKey.generate_key(2048, {"kid": "k1"})}, {"state": "x"},
])
def test_bad_logins_are_refused(anon, monkeypatch, bad):
    bad = {**bad, "claims": {"groups": ["admins"], **bad.get("claims", {})}}
    assert sign_in(monkeypatch, anon, **bad).status_code in (400, 502)
    assert anon.get("/api/scripts").status_code == 401


def test_forged_cookies(anon):
    who = {"via": "link", "name": "x"}
    for value in ("junk", auth.signer("flow").dumps(who), auth.URLSafeTimedSerializer("guess", salt="pigeonhole-session").dumps(who)):
        assert anon.get("/api/scripts", headers={"Cookie": f"{auth.cookie()}={value}"}).status_code == 401


def test_other_sites_cannot_act_for_you(web):
    assert web.delete("/api/runs").status_code == 403
    assert web.delete("/api/runs", headers={**H, "Origin": "https://evil.test"}).status_code == 403
    assert web.delete("/api/runs", headers={**H, "Origin": URL}).status_code == 200


def test_sign_out(web):
    assert web.post("/auth/logout").status_code == 403
    assert web.post("/auth/logout", headers=H).status_code == 200
    assert web.get("/api/scripts").status_code == 401


def test_login_link_works_once(anon, monkeypatch):
    link = auth.new_link()
    token = link.split("token=")[1]
    assert anon.get(link).status_code == 200  # looking at it doesn't use it up
    assert anon.post("/auth/link", data={"token": token}).status_code == 303
    assert anon.get("/api/scripts").status_code == 200
    assert browser().post("/auth/link", data={"token": token}).status_code == 400
    monkeypatch.setattr(auth, "LINK_SECONDS", -1)
    assert browser().post("/auth/link", data={"token": auth.new_link().split("token=")[1]}).status_code == 400


def test_api_token_only_reads(anon, monkeypatch):
    assert anon.get("/api/scripts", headers={"Authorization": "Bearer "}).status_code == 401  # not set
    monkeypatch.setattr(auth, "API_TOKEN", "reader")
    good = {"Authorization": "Bearer reader", **H}
    assert anon.get("/api/backup", headers=good).status_code == 200
    assert anon.get("/api/scripts", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert anon.delete("/api/runs", headers=good).status_code == 401
    assert anon.get("/", headers=good).status_code == 303


def test_scripts_do_not_get_the_secrets(monkeypatch):
    for name in auth.PRIVATE_ENV:
        monkeypatch.setenv(name, "x")
    assert not set(auth.PRIVATE_ENV) & set(main.child_env())


FULL = {"OIDC_ISSUER": ISSUER, "OIDC_CLIENT_ID": "a", "OIDC_CLIENT_SECRET": "b", "OIDC_ALLOWED_GROUPS": "admins, coders", "PUBLIC_URL": URL}


def start(*argv, **env):
    base = {k: v for k, v in os.environ.items() if k not in FULL}
    return subprocess.run([sys.executable, *argv], env={**base, "DATA_DIR": tempfile.mkdtemp(prefix="pigeonhole-test-"), **env},
                          cwd=Path(__file__).parent.parent, capture_output=True, text=True)


@pytest.mark.parametrize("missing", FULL)
def test_a_partial_setup_does_not_start(missing):
    r = start("-c", "import app.main", **{**FULL, missing: ""})
    assert r.returncode != 0 and f"Also set {missing}," in r.stderr


def test_start_and_login_link_command():
    r = start("-c", "import app.main; print(sorted(app.main.auth.GROUPS))", **FULL)
    assert r.returncode == 0 and r.stdout.strip() == "['admins', 'coders']"
    assert start("-c", "import app.main", **dict.fromkeys(FULL, "")).returncode == 0  # blank is the same as not set
    assert f"{URL}/auth/link?token=" in start("-m", "app.auth", "login-link", **FULL).stdout
    assert "turned off" in start("-m", "app.auth", "login-link").stderr
