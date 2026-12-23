# Checks

Run every offline check from the repository root:

```bash
uv run python tests/run_all.py
```

No API keys, credentials or network access are needed. What failed and why is
repeated at the end of the output. CI and the Docker `test`
stage run the same command.

| Check | Covers |
|---|---|
| [`packages/localauth/tests/check_oauth.py`](../packages/localauth/tests/check_oauth.py) | OAuth flow, from client registration to an MCP call |
| [`packages/localauth/tests/check_security.py`](../packages/localauth/tests/check_security.py) | Attacks on the authorization server and the login page |
| [`packages/mcp-common/tests/check_settings.py`](../packages/mcp-common/tests/check_settings.py) | Settings that must stop a server from starting |
| [`servers/stocks/check_parsing.py`](../servers/stocks/check_parsing.py) | KIS response parsing, close logic, tool annotations |
| [`servers/lostark/check_parsing.py`](../servers/lostark/check_parsing.py) | Lost Ark response parsing, statistics, tool annotations |

Each file also runs on its own, for example
`uv run python servers/stocks/check_parsing.py`.

## Adding a check

Checks live next to the code they cover. `run_all.py` finds them by name:

- `packages/<name>/tests/check_*.py`
- `servers/<name>/check_*.py`

A check exits with a non-zero status on failure and must not need credentials or
network access. Scripts that do, such as `servers/<name>/smoke_test.py` and
[`scripts/check_public.py`](../scripts/check_public.py), are run by hand.
