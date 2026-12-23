"""Optional sign-in with OpenID Connect. Off unless the OIDC_* variables are set, and then every page and
API call needs a session, except webhooks and MCP, which check their own tokens."""
import base64
import hashlib
import html
import os
import secrets
import sys
import time
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
ISSUER = os.environ.get("OIDC_ISSUER", "").strip().rstrip("/")
CLIENT_ID = os.environ.get("OIDC_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("OIDC_CLIENT_SECRET", "").strip()
GROUPS = {g.strip() for g in os.environ.get("OIDC_ALLOWED_GROUPS", "").split(",") if g.strip()}
API_TOKEN = os.environ.get("PIGEONHOLE_API_TOKEN", "").strip()  # reads the API without a session, for backup tools
PRIVATE_ENV = ("OIDC_CLIENT_SECRET", "PIGEONHOLE_API_TOKEN")  # not passed on to scripts

DAYS = 7
LINK_SECONDS = 300
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA", "Ed25519"]
OPEN_PATHS = {"/login", "/auth/login", "/auth/callback", "/auth/link", "/mcp", "/mcp/", "/favicon.ico"}
OPEN_PREFIXES = ("/static/", "/api/hooks/")
USED_LINKS: set[str] = set()

router = APIRouter(include_in_schema=False)


def enabled() -> bool:
    return bool(ISSUER)


def problem() -> str:
    """A half-finished setup must stop the app: running without sign-in would leave it open to everyone."""
    if not (ISSUER or CLIENT_ID or CLIENT_SECRET or GROUPS):
        return ""
    missing = [name for name, value in (("OIDC_ISSUER", ISSUER), ("OIDC_CLIENT_ID", CLIENT_ID),
                                        ("OIDC_CLIENT_SECRET", CLIENT_SECRET), ("OIDC_ALLOWED_GROUPS", GROUPS),
                                        ("PUBLIC_URL", PUBLIC_URL)) if not value]
    if missing:
        return f"Sign-in is only partly set up. Also set {', '.join(missing)}, or remove every OIDC_ variable to turn it off."
    if not PUBLIC_URL.startswith(("http://", "https://")):
        return "PUBLIC_URL must start with http:// or https://"
    return ""


# ---------------------------------------------------------------- sessions
def secure() -> bool:
    return PUBLIC_URL.startswith("https://")


def cookie(suffix: str = "") -> str:
    return ("__Host-" if secure() else "") + "pigeonhole" + suffix


def signer(purpose: str) -> URLSafeTimedSerializer:
    # Signed with the client secret rather than a stored key, so a backup can't be used to forge a session.
    return URLSafeTimedSerializer(CLIENT_SECRET, salt=f"pigeonhole-{purpose}")


def set_cookie(response, name: str, value: str, seconds: int):
    response.set_cookie(name, value, max_age=seconds, httponly=True, secure=secure(), samesite="lax", path="/")


def user(request: Request) -> Optional[dict]:
    try:
        who = signer("session").loads(request.cookies.get(cookie(), ""), max_age=DAYS * 86400)
    except BadSignature:
        return None
    # Removing a group from the setting signs its people out. Link sessions came from the container's shell.
    return who if who["via"] == "link" or GROUPS.intersection(who["groups"]) else None


def signed_in(who: dict) -> RedirectResponse:
    r = RedirectResponse("/", 303)
    set_cookie(r, cookie(), signer("session").dumps(who), DAYS * 86400)
    r.delete_cookie(cookie("-login"), path="/", secure=secure(), httponly=True)
    return r


def refusal(request: Request):
    """The response for a request that may not go ahead, or None if it may."""
    path, reading = request.url.path, request.method in ("GET", "HEAD")
    if path in OPEN_PATHS or path.startswith(OPEN_PREFIXES):
        return None
    given = request.headers.get("authorization", "")
    if API_TOKEN and reading and path.startswith("/api/") and secrets.compare_digest(
            given.encode(), f"Bearer {API_TOKEN}".encode()):
        return None
    if not user(request):
        if reading and not path.startswith("/api/"):
            return RedirectResponse("/login", 303)
        return JSONResponse({"detail": "Please sign in"}, 401)
    if not reading:
        # A page on another site can neither set this header nor hide its origin.
        origin, home = request.headers.get("origin"), urlsplit(PUBLIC_URL)
        if request.headers.get("x-pigeonhole") != "1" or (origin and origin.lower() != f"{home.scheme}://{home.netloc}".lower()):
            return JSONResponse({"detail": "This request did not come from Pigeonhole's own page. Open it at "
                                           f"{PUBLIC_URL}, the address set as PUBLIC_URL"}, 403)
    return None


class RequireSignIn:
    """Guards the whole app, so a new route is closed unless it is listed above. Plain ASGI: live logs are not buffered."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if enabled() and scope["type"] == "websocket":  # there are none; don't let one slip past the check
            return await send({"type": "websocket.close", "code": 1008})
        if enabled() and scope["type"] == "http":
            response = refusal(Request(scope))
            if response:
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


# ------------------------------------------------------------------- pages
def page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · Pigeonhole</title>
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml"><style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#14161a;color:#d7dae0;font:15px/1.5 system-ui,sans-serif}}
main{{box-sizing:border-box;width:min(380px,calc(100vw - 32px));padding:28px;background:#1b1e24;border:1px solid #2d323b;border-radius:10px;text-align:center}}
h1{{font-size:20px;margin:10px 0}}p{{overflow-wrap:anywhere}}.hint{{color:#8a919e;font-size:13px}}
.btn{{display:inline-block;padding:8px 20px;border:0;border-radius:6px;background:#6ea8fe;color:#0b1220;font:inherit;font-weight:600;text-decoration:none;cursor:pointer}}
code{{font:12px ui-monospace,Menlo,Consolas,monospace;background:#14161a;padding:1px 4px;border-radius:4px}}
</style></head><body><main><img src="/static/favicon.svg" width="56" height="56" alt=""><h1>{title}</h1>{body}</main></body></html>""",
                        status, {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def failed(message: str, status: int = 400) -> HTMLResponse:
    return page("Couldn't sign in", f'<p>{html.escape(message)}</p><a class="btn" href="/login">Try again</a>', status)


@router.get("/login")
async def login_page(request: Request):
    if not enabled() or user(request):
        return RedirectResponse("/", 303)
    return page("Pigeonhole", '<p>Sign in to manage your scripts.</p><a class="btn" href="/auth/login">Sign in</a>'
                '<p class="hint">Sign-in provider not working? Run <code>pigeonhole login-link</code> in the container\'s shell.</p>')


@router.get("/api/session")
async def session(request: Request):
    return {"sign_in": enabled(), "name": (user(request) or {}).get("name", "") if enabled() else ""}


@router.post("/auth/logout")
async def logout():
    r = JSONResponse({"ok": True})
    r.delete_cookie(cookie(), path="/", secure=secure(), httponly=True)
    return r


# ---------------------------------------------------------- OpenID Connect
def callback_url() -> str:
    return f"{PUBLIC_URL}/auth/callback"


async def discover(client: httpx.AsyncClient) -> dict:
    r = await client.get(ISSUER + "/.well-known/openid-configuration")
    r.raise_for_status()
    meta = r.json()
    if meta["issuer"].rstrip("/") != ISSUER:
        raise ValueError(f"the provider calls itself {meta['issuer']}, but OIDC_ISSUER is {ISSUER}")
    return meta


@router.get("/auth/login")
async def login():
    if not enabled():
        return RedirectResponse("/", 303)
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            meta = await discover(c)
            endpoint = meta["authorization_endpoint"]
    except Exception as e:  # noqa: BLE001
        return failed(f"The sign-in provider can't be used: {e}", 502)
    flow = {"state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24), "verifier": secrets.token_urlsafe(48)}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(flow["verifier"].encode()).digest()).rstrip(b"=").decode()
    r = RedirectResponse(endpoint + ("&" if "?" in endpoint else "?") + urlencode({
        "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": callback_url(),
        "scope": "openid profile email groups", "state": flow["state"], "nonce": flow["nonce"],
        "code_challenge": challenge, "code_challenge_method": "S256"}), 303)
    set_cookie(r, cookie("-login"), signer("flow").dumps(flow), 600)
    return r


@router.get("/auth/callback")
async def callback(request: Request):
    if not enabled():
        return RedirectResponse("/", 303)
    q = request.query_params
    try:
        flow = signer("flow").loads(request.cookies.get(cookie("-login"), ""), max_age=600)
    except BadSignature:
        return failed("This sign-in took too long or was started in another browser. Please try again.")
    if not secrets.compare_digest(q.get("state", "").encode(), flow["state"].encode()):
        return failed("This sign-in does not match the one you started. Please try again.")
    if q.get("error"):
        return failed(f"The sign-in provider said: {q.get('error_description') or q['error']}")
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            meta = await discover(c)
            t = await c.post(meta["token_endpoint"], data={
                "grant_type": "authorization_code", "code": q.get("code", ""), "redirect_uri": callback_url(),
                "code_verifier": flow["verifier"], "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET})
            if t.status_code != 200:
                return failed(f"The sign-in provider refused the login (HTTP {t.status_code}). Check the client ID and secret.", 502)
            tokens = t.json()
            keys = await c.get(meta["jwks_uri"])
            keys.raise_for_status()
            claims = verify(tokens["id_token"], keys.json(), meta["issuer"], flow["nonce"])
            if "groups" not in claims:  # some providers only list them here
                u = await c.get(meta["userinfo_endpoint"], headers={"Authorization": f"Bearer {tokens['access_token']}"})
                if u.status_code == 200 and u.json().get("sub") == claims["sub"]:
                    claims = {**u.json(), **claims}
    except (httpx.HTTPError, KeyError, ValueError, JoseError) as e:
        return failed(f"The sign-in could not be checked: {e}", 502)
    groups = claims.get("groups") or []
    # Only the groups that matter go in the cookie, which has a size limit.
    mine = sorted(GROUPS.intersection([groups] if isinstance(groups, str) else groups))
    if not mine:
        return failed("You are signed in, but not in a group that may use Pigeonhole.", 403)
    return signed_in({"via": "oidc", "groups": mine, "name": claims.get("name") or claims.get("email") or claims["sub"]})


def verify(token: str, keys: dict, issuer: str, nonce: str) -> dict:
    claims = jwt.decode(token, KeySet.import_key_set(keys), algorithms=ALGORITHMS).claims
    now, aud = time.time(), claims.get("aud")
    if claims.get("iss") != issuer:
        raise ValueError("wrong issuer")
    if CLIENT_ID not in (aud if isinstance(aud, list) else [aud]):
        raise ValueError("the login was meant for another app")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < now - 60 or claims.get("iat", now) > now + 300:
        raise ValueError("the login has expired. Check the clocks on both machines")
    if not secrets.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
        raise ValueError("the login does not belong to this sign-in")
    if not claims.get("sub"):
        raise ValueError("no user in the login")
    return claims


# ----------------------------------------------------------- one-time links
def new_link() -> str:
    return f"{PUBLIC_URL}/auth/link?" + urlencode({"token": signer("link").dumps(secrets.token_urlsafe(16))})


@router.get("/auth/link")
async def link_page(token: str = ""):
    if not enabled():
        return RedirectResponse("/", 303)
    # A button, so that a chat app previewing the address doesn't use it up.
    return page("One-time sign-in", f'<form method="post" action="/auth/link"><input type="hidden" name="token" value="{html.escape(token)}">'
                '<button class="btn">Sign in</button></form>')


@router.post("/auth/link")
async def link_use(request: Request):
    if not enabled():
        return RedirectResponse("/", 303)
    token = parse_qs((await request.body())[:2000].decode("utf-8", "replace")).get("token", [""])[0]
    try:
        link = signer("link").loads(token, max_age=LINK_SECONDS)
    except BadSignature:
        link = None
    if not link or link in USED_LINKS:
        return failed("This link has expired or was already used. Run pigeonhole login-link again.")
    USED_LINKS.add(link)
    return signed_in({"via": "link", "name": "One-time link"})


if __name__ == "__main__":  # the `pigeonhole` command in the container
    if sys.argv[1:] != ["login-link"]:
        sys.exit("usage: pigeonhole login-link")
    if problem() or not enabled():
        sys.exit(problem() or "Sign-in is turned off, so no link is needed.")
    print(f"Open this within {LINK_SECONDS // 60} minutes. It works once:\n{new_link()}")
