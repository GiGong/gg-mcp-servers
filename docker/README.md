# Running the servers in Docker

One image holds `localauth`, `mcp-common`, `gg-mcp-stocks` and `gg-mcp-lostark`. Run one container per server.

## Why the image keeps the repository layout

Each server reads `.env` from its own source directory (`servers/<name>/.env`). `gg-mcp-lostark` also resolves relative paths and its bundled `data/*.toml` from there. So the image copies `packages/` and `servers/<name>/` to `/app/...` and installs them in editable mode. No code changes are needed.

`servers/<name>/.env` inside the image is a symlink to `/secrets/.env`. Mount a directory holding the server's `.env` at `/secrets`, read-only.

## Settings to override for a container

`.env` is loaded with `override=False`, so variables set on the container take precedence. Keep `.env` as it is and set these on the container:

| Variable | Container value | Why |
|---|---|---|
| `MCP_HOST` | `0.0.0.0` | Publish the port on the host as `127.0.0.1:<port>:<port>` instead |
| `OAUTH_STORE` | `/data/oauth-store.json` | Written at runtime |
| `LOG_FILE` | `/data/<name>.log` | Written at runtime |
| `KIS_TOKEN_CACHE` (stocks) | `/data/token.json` | Written at runtime |
| `LOSTARK_SNAPSHOT_DB` (lostark) | `/data/snapshots.sqlite3` | Written at runtime |
| `LOSTARK_RANKERS_FILE` (lostark) | `/data/rankers.txt` | Local data, not in git |

With `AUTH_MODE=none` the server refuses to start on `0.0.0.0`. Set `AUTH_NONE_ALLOW_REMOTE=true` as well, and publish the port on `127.0.0.1` only.

## Files

- `Dockerfile`: `base` → `test` (the offline checks CI runs) / `runtime` (default, uid 1000).
- `constraints.txt`: a freeze of the development environment, used with `pip install -c`.
- `ARG PYTHON_IMAGE`: the base image, pinned by tag and digest. Override with `--build-arg`.

## Build and check

```bash
docker build --target test .        # runs check_oauth, check_security, check_parsing
docker build -t gg-mcp-servers .
```

Health endpoint: `GET /healthz` → 200. Before authentication, `/mcp` → 401. With `AUTH_MODE` set to `oauth` or `both`, `/.well-known/oauth-authorization-server` → 200.
