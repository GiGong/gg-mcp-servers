# localauth

English | [한국어](README.ko.md)

`localauth` is a Python package that adds authentication to FastMCP servers without an external identity provider (IdP). It supports static bearer tokens and passphrase-based OAuth 2.1.

## Contents

- [Authentication methods](#authentication-methods)
- [Install](#install)
- [Usage](#usage)
- [OAuth flow](#oauth-flow)
- [Security](#security)
- [Checks](#checks)

## Authentication methods

| | `StaticBearerVerifier` | `PassphraseOAuthProvider` |
| --- | --- | --- |
| Authentication | Static bearer token | OAuth 2.1 with a passphrase |
| Token lifetime | Until manually replaced | Access token: 8 hours; refresh token: 30 days (defaults) |
| Token renewal | Manual replacement | Refresh token rotation on each use |
| Best suited for | Clients that can set request headers | Clients that require OAuth |

Both methods can be used together.

## Install

`localauth` is not published on PyPI. Install it directly from the Git repository:

```bash
uv add "localauth @ git+https://github.com/GiGong/gg-mcp-servers#subdirectory=packages/localauth"
pip install "localauth @ git+https://github.com/GiGong/gg-mcp-servers#subdirectory=packages/localauth"
```

To pin to a specific commit, add `@<commit>` before `#subdirectory`.

## Usage

### Static bearer token

Pass the token to `StaticBearerVerifier`. The token must be at least 32 characters long.

```python
import os

from fastmcp import FastMCP
from localauth import StaticBearerVerifier

auth = StaticBearerVerifier(token=os.environ["MCP_BEARER_TOKEN"])
mcp = FastMCP("your-server", auth=auth)
mcp.run(transport="http", host="127.0.0.1", port=8000, path="/mcp")
```

Set the following request header in your MCP client:

```http
Authorization: Bearer <token>
```

### Passphrase-based OAuth

`PassphraseOAuthProvider` sets up an OAuth 2.1 authorization server without an external identity provider. The passphrase (`passphrase`) and signing secret (`signing_secret`) must each be at least 16 characters long.

```python
import os
from pathlib import Path

from fastmcp import FastMCP
from localauth import PassphraseOAuthProvider

auth = PassphraseOAuthProvider(
    base_url="https://your-server.example.com",  # base URL that clients use to reach the server
    passphrase=os.environ["OAUTH_PASSPHRASE"],
    signing_secret=os.environ["OAUTH_SIGNING_SECRET"],
    store_path=Path("~/.cache/your-server/oauth.json").expanduser(),
    server_label="Your service",                 # shown on the login page
)

mcp = FastMCP("your-server", auth=auth)
mcp.run(transport="http", host="127.0.0.1", port=8000, path="/mcp")
```

Set `base_url` to the URL that clients actually use to reach the server.

### Using both methods

Set `static_bearer_token` in `PassphraseOAuthProvider` to accept both OAuth tokens and the specified static bearer token.

## OAuth flow

The client registers using Dynamic Client Registration (DCR), and the user enters the passphrase in a browser. Once the passphrase is verified, the server issues an authorization code. The client exchanges the code for tokens and uses the access token to make MCP requests.

```mermaid
sequenceDiagram
    autonumber
    participant C as MCP client
    participant B as User's browser
    participant S as MCP server (localauth)

    C->>S: POST /register (DCR)
    S-->>C: Client registered
    C->>B: Start authorization
    B->>S: GET /authorize (PKCE S256)
    S-->>B: Redirect to the login page (/auth/login)
    B->>S: Enter the passphrase
    S-->>B: Redirect to the registered redirect_uri (authorization code)
    B-->>C: Pass the authorization code
    C->>S: POST /token (code + verifier)
    S-->>C: Access token + refresh token
    C->>S: POST /mcp (Authorization: Bearer …)
```

## Security

Passphrase-based OAuth includes the following security measures:

- Authorization code issuance only after passphrase verification
- Storage of HMAC-SHA256 digests instead of raw tokens
- Passphrase comparison using `hmac.compare_digest`
- Progressive response delays after failed login attempts
- Login attempts checked one at a time
- The requesting client and the address approval redirects to, shown on the login page
- Mandatory PKCE S256 and single-use authorization codes
- Refresh token rotation on each use
- Atomic state file replacement with `0600` file permissions

Response delays increase with the number of failed login attempts. A successful login resets the failure count.

| Failed attempts | 1 | 2 | 3 | 4 | 5 | 6 or more |
| --- | --- | --- | --- | --- | --- | --- |
| Delay | None | 1 s | 3 s | 10 s | 30 s | 60 s |

Login attempts are checked one at a time, so sending requests in parallel does not skip the delay. The queue holds up to 10 attempts for up to 60 seconds; beyond that the server answers `429`. Attempts whose connection closed while waiting are skipped unchecked. While wrong passphrases keep arriving, a genuine login waits its turn as well or gets `429`. Bearer tokens and tokens already issued are not affected.

The client name on the login page is chosen by the client when it registers. Check that the redirect address belongs to the client you are using before entering the passphrase. Redirect URIs containing userinfo (`user@host`) are refused at registration.

The code has not undergone an external security review. Review it before using it for important services.

## Checks

Run the OAuth and security checks from the GG-MCP-Servers repository root:

```bash
uv run python packages/localauth/tests/check_oauth.py
uv run python packages/localauth/tests/check_security.py
```
