# {{display}}

{{description}}

Shared setup (the workspace, authentication, running a server and connecting a
client) is in the [repository README](../../README.md). This page covers what is
specific to this server.

## Setup

```bash
cp servers/{{name}}/.env.example servers/{{name}}/.env
chmod 600 servers/{{name}}/.env
uv run {{package}}
```

Port {{port}} by default (`MCP_PORT`).

## Tools

| Tool | Returns |
|---|---|
| `echo` | The text it was given. Replace it with the server's own tools. |
