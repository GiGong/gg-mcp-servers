# GG-MCP-Servers

English | [한국어](README.ko.md)

GG-MCP-Servers is a collection of personal MCP servers and shared modules.

Run each server with your own API keys.

## Contents

- [Overview](#overview)
- [Install and run](#install-and-run)
- [Connecting an MCP client](#connecting-an-mcp-client)
- [Authentication module](#authentication-module)
- [Checks](#checks)
- [Adding a server](#adding-a-server)
- [License](#license)

## Overview

### How it works

```mermaid
flowchart LR
    C["MCP client<br/>(AI app)"] -->|"HTTP + auth"| S
    subgraph REPO["GG-MCP-Servers"]
        A["localauth<br/>shared auth module"]
        S["MCP servers<br/>stocks · lostark"]
        A -.-> S
    end
    S --> API["External APIs<br/>KIS · Lost Ark"]
```

### MCP servers

The repository currently includes the following MCP servers.

| Path | Description |
| --- | --- |
| [`servers/stocks/`](servers/stocks/) | Korean and international stock market data from the Korea Investment & Securities (KIS) Open API |
| [`servers/lostark/`](servers/lostark/) | Game data from the Lost Ark Open API |

### Shared components

| Path | Role |
| --- | --- |
| [`packages/localauth/`](packages/localauth/) | Authentication module for FastMCP supporting static bearer tokens and passphrase-based OAuth 2.1 without an external identity provider (IdP) |
| [`packages/mcp-common/`](packages/mcp-common/) | Shared code for this repository's servers: configuration, authentication (`localauth`), log masking, `/healthz`, and server startup |
| [`scripts/`](scripts/) | A server scaffolding script (`add_server.py`) and a connection check for a running server (`check_public.py`) |
| [`tests/`](tests/) | A script that runs every check (`run_all.py`) and a description of the checks |
| [`deploy/`](deploy/) | `launchd` and `systemd` service templates, an installation script, and a Git `pre-push` hook for checks before pushing |
| [`Dockerfile`](Dockerfile), [`docker/`](docker/) | Build configuration and usage instructions for a single Docker image containing all servers |

## Install and run

Python 3.14 or later and [uv](https://docs.astral.sh/uv/) are required. Run the following command from the repository root to install the uv workspace dependencies:

```bash
uv sync
```

### Configure

For each server, copy `.env.example` and fill in the API keys and authentication token. For `stocks`:

```bash
cp servers/stocks/.env.example servers/stocks/.env
chmod 600 servers/stocks/.env
```

| Server | Default port | Environment file |
| --- | --- | --- |
| `stocks` | `8000` | `servers/stocks/.env` |
| `lostark` | `8001` | `servers/lostark/.env` |

Each server must use a different port.

The example configuration uses static bearer token authentication (`AUTH_MODE=bearer`). Generate a token of at least 32 characters using the following command and set it as `MCP_BEARER_TOKEN`:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

With the example configuration, logs are written to `logs/gg-mcp-<server>.log` relative to the repository root. Leave `LOG_FILE` empty to log to the terminal only.

See each server's README and `.env.example` for instructions on obtaining API keys and configuring other settings.

### Run directly

Start the server you want to use from the repository root:

```bash
uv run gg-mcp-stocks
uv run gg-mcp-lostark
```

Check that the server is running:

```bash
curl http://127.0.0.1:8000/healthz
```

A response of `{"status":"ok"}` indicates that the server is running.

### Run as a service

- **launchd / systemd:** Register the service with `./deploy/install.sh stocks`. The server starts at login and restarts if it exits unexpectedly. The script selects the appropriate service manager for your operating system. Logs:
  - Server log (example configuration): `logs/gg-mcp-<server>.log` relative to the repository root
  - If the server fails to start or exits unexpectedly, check `logs/gg-mcp-<server>.launchd.log` on macOS, or run `journalctl --user -u gg-mcp-<server>` on Linux to check for errors.

  To remove the service, run `./deploy/install.sh --uninstall stocks`.
- **Docker:** A single image contains all servers. Run one container per server. See [`docker/README.md`](docker/README.md) for build and run instructions.

## Connecting an MCP client

Add an HTTP server in your MCP client and enter the corresponding address:

| Server | Local MCP address |
| --- | --- |
| `stocks` | `http://127.0.0.1:8000/mcp` |
| `lostark` | `http://127.0.0.1:8001/mcp` |

For static bearer token authentication, set the following request header:

```http
Authorization: Bearer <token>
```

For OAuth (`AUTH_MODE=oauth` or `both`), also set `MCP_PUBLIC_URL` in `.env`.

For remote MCP connections, see the official documentation for each service:

- [Claude: custom connectors using remote MCP](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)
- [ChatGPT: connecting a custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server)

## Authentication module

`localauth` can also be used with FastMCP servers outside this repository. See the [`localauth` documentation](packages/localauth/README.md) for authentication methods and usage.

## Checks

Run every check with the following command. No API keys or network access are needed:

```bash
uv run python tests/run_all.py
```

The checks cover the OAuth flow, attacks on the authorization server, server settings, and how each server handles responses. See [`tests/README.md`](tests/README.md) for details.

Use [`scripts/check_public.py`](scripts/check_public.py) to check the requests and responses of a running server. It requires a reachable server address and its configuration.

The code has not undergone an external security review. Review it before using it for important services.

## Adding a server

To add a server, run the following command from the repository root:

```bash
uv run python scripts/add_server.py <name>
```

Names may contain only lowercase letters, digits, and hyphens (`-`).

Available options:

| Option | Description |
| --- | --- |
| `--display-name` | Server display name |
| `--description` | Server description |
| `--port` | Specify the port |
| `--dry-run` | Preview changes without modifying files |

The script creates a server skeleton in `servers/<name>/` with configuration, startup code, an example tool (`echo`), `.env.example`, and a README. If no port is specified, it assigns the next port after those used by the existing servers. It also registers the new server in `pyproject.toml`, `Dockerfile`, and `.dockerignore` at the repository root.

After adding a server, run `uv sync` to install its dependencies. Update the following manually:

- Add the new server to the server list and port table in this document.
- If the server has checks that can run without credentials, save them as `servers/<name>/check_*.py`. [`tests/run_all.py`](tests/run_all.py) and CI pick them up.

## License

Licensed under the [MIT License](LICENSE).

Built with AI.
