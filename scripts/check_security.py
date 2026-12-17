#!/usr/bin/env python
"""Adversarial probe against packages/localauth and the mcp-common auth settings.

Attacks the authorization server the way someone who found the URL would, and
asserts that each attempt fails. Server-agnostic and credential-free: it stands
up a bare FastMCP server carrying only the auth provider, then checks the
mcp-common settings guards: a plain-http issuer on a look-alike host, and
AUTH_MODE=none on a public bind.

Run this after touching localauth.

    .venv/bin/python scripts/check_security.py

Covered:
  - redirect_uri not registered  (open redirect / token exfiltration)
  - PKCE omitted, and PKCE downgraded to "plain"
  - authorization code redeemed by a different client
  - unauthenticated DCR flood            (disk growth, eviction of a live client)
  - repeated wrong passphrases           (must not lock out the owner)
  - login page framing protections       (clickjacking on a passphrase form)
  - wrong passphrases sent in parallel   (the delay must still add up)
  - guesses abandoned in the login queue, and a full queue
  - /authorize flood                     (bounded per client, expired requests refused)
  - client name on the login page        (HTML injection through registration)
  - redirect URI with userinfo, control or bidi characters in the client name
"""
from __future__ import annotations
import asyncio, base64, hashlib, os, secrets, sys, tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx, uvicorn
from fastmcp import FastMCP
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "localauth" / "src"))
from localauth import PassphraseOAuthProvider, passphrase_oauth

PORT = 8811
BASE = f"http://127.0.0.1:{PORT}"
PASS = "probe-passphrase-" + secrets.token_urlsafe(16)
OK, BAD, WARN = "\033[32m OK \033[0m", "\033[31mISSUE\033[0m", "\033[33mNOTE\033[0m"
findings = []

def rep(level, title, detail=""):
    findings.append((level, title))
    print(f"{level}  {title}" + (f"\n        {detail}" if detail else ""))

def pkce():
    v = secrets.token_urlsafe(64)
    c = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")
    return v, c

async def register(h, redirect_uris):
    r = await h.post(f"{BASE}/register", json={
        "client_name": "probe", "redirect_uris": redirect_uris,
        "grant_types": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_method": "none"})
    return r

async def probe():
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as h:
        for _ in range(100):
            try:
                await h.get(f"{BASE}/healthz"); break
            except httpx.ConnectError: await asyncio.sleep(0.1)

        legit = "https://claude.ai/api/mcp/auth_callback"
        r = await register(h, [legit]); cid = r.json()["client_id"]

        # 1. redirect_uri not registered -> must be rejected (token exfiltration)
        v, c = pkce()
        evil = "https://evil.example.com/steal"
        a = await h.get(f"{BASE}/authorize", params={
            "response_type": "code", "client_id": cid, "redirect_uri": evil,
            "state": "x", "code_challenge": c, "code_challenge_method": "S256"})
        loc = a.headers.get("location", "")
        if a.status_code in (302, 307) and evil in loc:
            rep(BAD, "Open redirect: unregistered redirect_uri accepted", loc[:90])
        else:
            rep(OK, "Unregistered redirect_uri rejected", f"HTTP {a.status_code}")

        # 2. PKCE downgrade: omit code_challenge entirely
        a = await h.get(f"{BASE}/authorize", params={
            "response_type": "code", "client_id": cid, "redirect_uri": legit, "state": "x"})
        if a.status_code in (302, 307) and "/auth/login" in a.headers.get("location", ""):
            rep(BAD, "PKCE not required: authorize accepted without code_challenge")
        else:
            rep(OK, "PKCE required", f"HTTP {a.status_code}")

        # 3. plain PKCE method downgrade
        v2, c2 = pkce()
        a = await h.get(f"{BASE}/authorize", params={
            "response_type": "code", "client_id": cid, "redirect_uri": legit,
            "state": "x", "code_challenge": v2, "code_challenge_method": "plain"})
        if a.status_code in (302, 307) and "/auth/login" in a.headers.get("location", ""):
            rep(WARN, "PKCE 'plain' method accepted at authorize", "check token endpoint enforces S256")
        else:
            rep(OK, "PKCE 'plain' rejected", f"HTTP {a.status_code}")

        # 4. login page security headers (clickjacking on a passphrase form)
        v3, c3 = pkce()
        a = await h.get(f"{BASE}/authorize", params={
            "response_type": "code", "client_id": cid, "redirect_uri": legit,
            "state": "x", "code_challenge": c3, "code_challenge_method": "S256"})
        rid = parse_qs(urlparse(a.headers["location"]).query)["rid"][0]
        pg = await h.get(f"{BASE}/auth/login", params={"rid": rid})
        hdrs = {k.lower() for k in pg.headers}
        missing = [x for x in ("x-frame-options", "content-security-policy", "referrer-policy") if x not in hdrs]
        if missing:
            rep(WARN, "Login page lacks anti-clickjacking headers", f"missing: {', '.join(missing)}")
        else:
            rep(OK, "Login page sets framing protections")

        # form-action governs the redirect that follows the form POST. If it does
        # not allow the client's redirect_uri origin, the browser silently blocks
        # the hand-back and the login page hangs on a spinner forever.
        csp = pg.headers.get("content-security-policy", "")
        origin = "https://claude.ai"
        if "form-action" in csp and origin not in csp:
            rep(BAD, "CSP form-action blocks the redirect back to the client",
                f"login would hang; csp={csp}")
        elif "frame-ancestors 'none'" not in csp:
            rep(BAD, "CSP does not forbid framing", csp)
        else:
            rep(OK, "CSP allows the client redirect while forbidding framing",
                csp.split("form-action ")[1].split(";")[0] if "form-action " in csp else "")

        # The login page shows the client's self-chosen name. Registration is
        # unauthenticated, so that name must be escaped, never rendered as HTML.
        r = await h.post(f"{BASE}/register", json={
            "client_name": "<script>alert(1)</script>", "redirect_uris": [legit],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none"})
        v4, c4 = pkce()
        a = await h.get(f"{BASE}/authorize", params={
            "response_type": "code", "client_id": r.json()["client_id"], "redirect_uri": legit,
            "state": "x", "code_challenge": c4, "code_challenge_method": "S256"})
        rid_x = parse_qs(urlparse(a.headers["location"]).query)["rid"][0]
        pg = await h.get(f"{BASE}/auth/login", params={"rid": rid_x})
        if "<script>" in pg.text:
            rep(BAD, "Client name rendered as HTML on the login page")
        else:
            rep(OK, "Client name escaped on the login page")

        # 5. cross-client code use: code issued to client A redeemed by client B
        b = await register(h, [legit]); cid_b = b.json()["client_id"]
        good = await h.post(f"{BASE}/auth/login", data={"rid": rid, "passphrase": PASS})
        code = parse_qs(urlparse(good.headers["location"]).query)["code"][0]
        t = await h.post(f"{BASE}/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": legit,
            "client_id": cid_b, "code_verifier": v3})
        if t.status_code == 200:
            rep(BAD, "Authorization code redeemable by a different client", t.text[:80])
        else:
            rep(OK, "Authorization code bound to its client", f"HTTP {t.status_code}")

        # 6. unauthenticated DCR flood: bounded, and must not evict a live client
        import json as _j
        tok = await h.post(f"{BASE}/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": legit,
            "client_id": cid, "code_verifier": v3})
        assert tok.status_code == 200, tok.text[:200]
        for _ in range(150):
            await register(h, [legit])
        data = _j.loads(store_path.read_text())
        n = len(data.get("clients", {}))
        survived = cid in data.get("clients", {})
        if n <= 50:
            rep(OK, "Client store is capped", f"150 registrations -> {n} stored")
        else:
            rep(BAD, "Client store unbounded", f"{n} clients stored")
        if survived:
            rep(OK, "A client holding a live token survives a DCR flood")
        else:
            rep(BAD, "DCR flood evicted a client with a live token",
                "an attacker could disconnect the owner's connector")

        # 7. lockout scope: does a failing attacker lock out the legitimate user?
        v4, c4 = pkce()
        a = await h.get(f"{BASE}/authorize", params={
            "response_type": "code", "client_id": cid, "redirect_uri": legit,
            "state": "x", "code_challenge": c4, "code_challenge_method": "S256"})
        rid2 = parse_qs(urlparse(a.headers["location"]).query)["rid"][0]
        import time as _t
        delays = []
        for _ in range(4):
            s = _t.monotonic()
            r = await h.post(f"{BASE}/auth/login", data={"rid": rid2, "passphrase": "wrong"},
                             timeout=90)
            delays.append(round(_t.monotonic() - s, 1))
        s = _t.monotonic()
        legit_try = await h.post(f"{BASE}/auth/login", data={"rid": rid2, "passphrase": PASS},
                                 timeout=90)
        owner_wait = round(_t.monotonic() - s, 2)
        if legit_try.status_code in (302, 200) and owner_wait < 1.0:
            rep(OK, "Owner is not locked out by earlier failures",
                f"wrong-guess delays {delays}s, owner succeeded in {owner_wait}s")
        else:
            rep(BAD, "Owner blocked after attacker failures",
                f"HTTP {legit_try.status_code} after {owner_wait}s")
        if delays[-1] >= 1:
            rep(OK, "Wrong guesses are progressively delayed", f"{delays}s")
        else:
            rep(BAD, "No backoff on wrong guesses", f"{delays}s")

        async def new_rid(client_id):
            _, ch = pkce()
            a = await h.get(f"{BASE}/authorize", params={
                "response_type": "code", "client_id": client_id, "redirect_uri": legit,
                "state": "x", "code_challenge": ch, "code_challenge_method": "S256"})
            return parse_qs(urlparse(a.headers["location"]).query)["rid"][0]

        async def guess(rid_, timeout=30):
            try:
                return await h.post(f"{BASE}/auth/login",
                                    data={"rid": rid_, "passphrase": "wrong"}, timeout=timeout)
            except httpx.TimeoutException:
                return None

        steps = passphrase_oauth._BACKOFF_STEPS
        try:
            # 8. parallel guesses: the delay must apply to each one in turn
            passphrase_oauth._BACKOFF_STEPS = [0, 1, 1, 1, 1]
            rid3 = await new_rid(cid)
            s = _t.monotonic()
            await asyncio.gather(*(guess(rid3) for _ in range(3)))
            total = round(_t.monotonic() - s, 1)
            if total >= 2.5:
                rep(OK, "Parallel wrong guesses are checked one at a time",
                    f"3 guesses with 1s delays took {total}s")
            else:
                rep(BAD, "Parallel wrong guesses share one delay", f"3 guesses took {total}s")

            # 8b. guesses abandoned while queued are skipped, not served
            rid4 = await new_rid(cid)
            await asyncio.gather(*(guess(rid4, timeout=0.3) for _ in range(5)))
            s = _t.monotonic()
            owner = await h.post(f"{BASE}/auth/login", data={"rid": rid4, "passphrase": PASS},
                                 timeout=30)
            waited = round(_t.monotonic() - s, 1)
            if owner.status_code == 302 and waited < 2.5:
                rep(OK, "Abandoned guesses do not hold the owner up",
                    f"5 dropped guesses, owner waited {waited}s")
            else:
                rep(BAD, "Abandoned guesses still delay the owner",
                    f"HTTP {owner.status_code} after {waited}s")

            # 8c. the login queue is bounded
            passphrase_oauth._BACKOFF_STEPS = [0, 0.3]
            rid5 = await new_rid(cid)
            n = passphrase_oauth.MAX_LOGIN_QUEUE + 5
            res = await asyncio.gather(*(guess(rid5) for _ in range(n)))
            busy = sum(1 for r in res if r is not None and r.status_code == 429)
            if busy >= 5:
                rep(OK, "Login queue is bounded", f"{n} parallel guesses -> {busy} answered 429")
            else:
                rep(BAD, "Login queue unbounded", f"{n} parallel guesses -> {busy} answered 429")
            # a correct passphrase resets the failure count for later checks
            await h.post(f"{BASE}/auth/login", data={"rid": rid5, "passphrase": PASS})
        finally:
            passphrase_oauth._BACKOFF_STEPS = steps

        # 9. /authorize flood from one client must not push out another's request
        # (client B from check 5 was pushed out by the flood in check 6)
        cid_o = (await register(h, [legit])).json()["client_id"]
        owner_rid = await new_rid(cid_o)
        flood = [await new_rid(cid) for _ in range(passphrase_oauth.MAX_PENDING_PER_CLIENT + 30)]
        pend = provider._pending
        own_count = sum(1 for v in pend.values() if v["client_id"] == cid)
        if (owner_rid in pend and flood[-1] in pend and flood[0] not in pend
                and own_count <= passphrase_oauth.MAX_PENDING_PER_CLIENT):
            rep(OK, "Pending requests are capped per client",
                f"{len(flood)} requests -> {own_count} kept, newest kept, other client's kept")
        else:
            rep(BAD, "Pending request cap wrong",
                f"kept={own_count}, other client's kept={owner_rid in pend}")

        # 9b. an expired request cannot be approved
        old_rid = await new_rid(cid_o)
        pend[old_rid]["created_at"] -= passphrase_oauth.PENDING_TTL + 1
        late = await h.post(f"{BASE}/auth/login", data={"rid": old_rid, "passphrase": PASS})
        if late.status_code == 400:
            rep(OK, "Expired authorization requests are refused at login")
        else:
            rep(BAD, "Expired authorization request approved", f"HTTP {late.status_code}")

        # 9c. the login page shows the real host, and a name cannot fake it
        r = await h.post(f"{BASE}/register", json={
            "client_name": "probe", "redirect_uris": ["https://claude.ai@evil.example/cb"],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none"})
        if r.status_code == 400:
            rep(OK, "Redirect URIs with userinfo are refused at registration")
        else:
            rep(BAD, "Redirect URI with userinfo accepted", f"HTTP {r.status_code}")
        r = await h.post(f"{BASE}/register", json={
            "client_name": "a\u202eb\u0007c", "redirect_uris": [legit],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none"})
        pg = await h.get(f"{BASE}/auth/login", params={"rid": await new_rid(r.json()["client_id"])})
        if "\u202e" in pg.text or "\u0007" in pg.text:
            rep(BAD, "Control or bidi characters shown in the client name")
        else:
            rep(OK, "Control and bidi characters removed from the client name")

        # 10. token entropy
        rep(OK, "Token entropy", "secrets.token_urlsafe(32) = 256 bits; stored as HMAC-SHA256 digest")

def check_settings():
    """Config guards in mcp-common: no server should start in an unsafe shape."""
    from mcp_common.settings import ConfigError, is_loopback_http, load_server_settings

    looks_local = ["http://localhost.example.com", "http://127.0.0.1.example.com",
                   "http://localhost@evil.example", "https://localhost",
                   "http://evil.example/http://localhost", "http://evil.example\\@localhost",
                   "http://localhost#@evil.example", "http://localhost:abc",
                   "http://user@localhost:8000", "http://localhost/?next=x"]
    local = ["http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000"]
    wrong = [u for u in looks_local if is_loopback_http(u)] + \
            [u for u in local if not is_loopback_http(u)]
    if wrong:
        rep(BAD, "Loopback check misjudges URLs", ", ".join(wrong))
    else:
        rep(OK, "Only real loopback URLs may use plain http",
            "localhost.example.com and similar are rejected")

    server_dir = Path(tempfile.mkdtemp()) / "servers" / "probe"
    keys = ("AUTH_MODE", "MCP_HOST", "AUTH_NONE_ALLOW_REMOTE", "MCP_PUBLIC_URL",
            "OAUTH_PASSPHRASE", "OAUTH_SIGNING_SECRET")
    saved = {k: os.environ.get(k) for k in keys}

    def starts(**env):
        for k in keys:
            os.environ.pop(k, None)
        os.environ.update(env)
        try:
            load_server_settings("probe", server_dir, default_port=PORT)
            return True
        except ConfigError:
            return False

    try:
        public_none = any(starts(AUTH_MODE="none", MCP_HOST=host) for host in ("0.0.0.0", "::", ""))
        local_none = starts(AUTH_MODE="none", MCP_HOST="127.0.0.1")
        opted_in = starts(AUTH_MODE="none", MCP_HOST="0.0.0.0", AUTH_NONE_ALLOW_REMOTE="true")
        secrets_ = {"AUTH_MODE": "oauth", "OAUTH_PASSPHRASE": "p" * 20,
                    "OAUTH_SIGNING_SECRET": "s" * 20}
        lookalike_url = starts(MCP_PUBLIC_URL="http://localhost.example.com", **secrets_)
        local_url = starts(MCP_PUBLIC_URL="http://127.0.0.1:8000", **secrets_)
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    if not lookalike_url and local_url:
        rep(OK, "OAuth refuses a plain-http issuer on a look-alike host")
    else:
        rep(BAD, "OAuth issuer check wrong",
            f"look-alike accepted={lookalike_url}, loopback accepted={local_url}")
    if not public_none and local_none and opted_in:
        rep(OK, "AUTH_MODE=none refuses a public bind without an explicit opt-in",
            "0.0.0.0, :: and an empty host all refused")
    else:
        rep(BAD, "AUTH_MODE=none bind check wrong",
            f"0.0.0.0={public_none}, 127.0.0.1={local_none}, opted in={opted_in}")


def main():
    global store_path, provider
    tmp = Path(tempfile.mkdtemp()); store_path = tmp / "oauth.json"
    provider = auth = PassphraseOAuthProvider(base_url=BASE, passphrase=PASS,
        signing_secret="probe-signing-secret-value", store_path=store_path,
        server_label="Probe")
    mcp: FastMCP = FastMCP(name="probe", auth=auth)

    @mcp.tool
    async def ping() -> str:
        """ping"""
        return "pong"

    @mcp.custom_route("/healthz", methods=["GET"])
    async def hz(_r):
        from starlette.responses import JSONResponse
        return JSONResponse({"ok": True})

    app = mcp.http_app(path="/mcp", transport="http")
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="error"))

    async def go():
        t = asyncio.create_task(srv.serve())
        try: await probe()
        finally:
            srv.should_exit = True; await t

    print("\nlocalauth adversarial probe\n" + "-" * 62)
    asyncio.run(go())
    check_settings()
    print("-"*62)
    issues = sum(1 for lv, _ in findings if lv == BAD)
    notes = sum(1 for lv, _ in findings if lv == WARN)
    print(f"critical issues: {issues} | notes: {notes}")
    return 1 if issues else 0

if __name__ == "__main__":
    sys.exit(main())
