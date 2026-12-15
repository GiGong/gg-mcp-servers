#!/usr/bin/env python
"""Create a new server under servers/ from scripts/templates/server/.

    python scripts/add_server.py weather
    python scripts/add_server.py real-estate --display-name GG-MCP-RealEstate
    python scripts/add_server.py weather --dry-run

It writes servers/<name>/ (package gg-mcp-<name>, module gg_mcp_<name>) wired to
mcp-common, with one example tool, and registers the server in the root
pyproject.toml, the Dockerfile and .dockerignore. The port is the next one after
those in the other servers' .env.example unless --port is given.

Afterwards: uv sync, copy .env.example to .env, then uv run gg-mcp-<name>.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "scripts" / "templates" / "server"
SERVERS = REPO / "servers"
DEFAULT_FIRST_PORT = 8000

NAME_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
PLACEHOLDER_RE = re.compile(r"\{\{(\w+)\}\}")


class AddServerError(RuntimeError):
    pass


def next_port() -> int:
    ports = []
    for example in SERVERS.glob("*/.env.example"):
        match = re.search(r"^MCP_PORT=(\d+)\s*$", example.read_text(encoding="utf-8"), re.M)
        if match:
            ports.append(int(match.group(1)))
    return max(ports) + 1 if ports else DEFAULT_FIRST_PORT


def render(text: str, values: dict[str, str]) -> str:
    def sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise AddServerError(f"unknown template placeholder {{{{{key}}}}}")
        return values[key]

    return PLACEHOLDER_RE.sub(sub, text)


def plan_files(values: dict[str, str]) -> dict[Path, str]:
    target = SERVERS / values["name"]
    files: dict[Path, str] = {}
    for source in sorted(TEMPLATE.rglob("*")):
        if not source.is_file() or "__pycache__" in source.parts:
            continue
        relative = render(str(source.relative_to(TEMPLATE)), values)
        files[target / relative] = render(source.read_text(encoding="utf-8"), values)
    return files


def edit_pyproject(text: str, package: str) -> str:
    """Add the server to [project].dependencies and [tool.uv.sources]."""
    data = tomllib.loads(text)
    deps = data["project"]["dependencies"]
    if package in deps or package in data.get("tool", {}).get("uv", {}).get("sources", {}):
        raise AddServerError(f"{package} is already in pyproject.toml")

    new_deps = "dependencies = [" + ", ".join(f'"{d}"' for d in [*deps, package]) + "]"
    text, count = re.subn(r"^dependencies = \[[^\]]*\]", new_deps, text, count=1, flags=re.M)
    if count != 1:
        raise AddServerError("could not find the dependencies list in pyproject.toml")

    lines = text.splitlines(keepends=True)
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == "[tool.uv.sources]")
    except StopIteration:
        raise AddServerError("no [tool.uv.sources] table in pyproject.toml") from None
    end = start + 1
    while end < len(lines) and lines[end].strip() and not lines[end].startswith("["):
        end += 1
    lines.insert(end, f"{package} = {{ workspace = true }}\n")
    text = "".join(lines)

    tomllib.loads(text)  # still valid
    return text


def edit_dockerfile(text: str, name: str) -> str:
    """COPY the server, pip install it, and link its .env to /secrets/.env."""
    lines = text.splitlines(keepends=True)

    def last(pattern: str) -> int:
        matches = [i for i, line in enumerate(lines) if re.match(pattern, line)]
        if not matches:
            raise AddServerError(f"Dockerfile has no line matching {pattern!r}")
        return matches[-1]

    i = last(r"COPY servers/\S+ \./servers/\S+\s*$")
    lines.insert(i + 1, f"COPY servers/{name} ./servers/{name}\n")

    i = last(r"\s+-e \./servers/\S+ \\\s*$")
    lines.insert(i + 1, f"        -e ./servers/{name} \\\n")

    i = last(r" && ln -s /secrets/\.env \./servers/\S+/\.env( \\)?\s*$")
    link = f" && ln -s /secrets/.env ./servers/{name}/.env"
    if lines[i].rstrip().endswith("\\"):
        lines.insert(i + 1, link + " \\\n")
    else:
        lines[i] = lines[i].rstrip("\n") + " \\\n"
        lines.insert(i + 1, link + "\n")
    return "".join(lines)


def edit_dockerignore(text: str, name: str) -> str:
    """Add the server to the allowlist."""
    lines = text.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if re.match(r"!servers/[^/\s]+/\s*$", line)]
    if not matches:
        raise AddServerError(".dockerignore has no !servers/<name>/ line")
    lines.insert(matches[-1] + 1, f"!servers/{name}/\n")
    return "".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="folder name under servers/, lowercase, e.g. weather or real-estate")
    parser.add_argument("--display-name", help="name in docs (default: GG-MCP-<Name>)")
    parser.add_argument("--description", help="one line for pyproject.toml, the README and the server instructions")
    parser.add_argument("--port", type=int, help="default MCP_PORT (default: next free in servers/*/.env.example)")
    parser.add_argument("--dry-run", action="store_true", help="show what would change and write nothing")
    args = parser.parse_args()

    name = args.name
    if not NAME_RE.match(name):
        print(f"error: {name!r} must be lowercase letters and digits, words joined by '-'", file=sys.stderr)
        return 2
    if (SERVERS / name).exists():
        print(f"error: servers/{name} already exists", file=sys.stderr)
        return 2

    package = f"gg-mcp-{name}"
    display = args.display_name or "GG-MCP-" + "".join(w.capitalize() for w in name.split("-"))
    values = {
        "name": name,
        "package": package,
        "module": package.replace("-", "_"),
        "display": display,
        "description": args.description or f"{display} MCP server.",
        "port": str(args.port or next_port()),
    }

    try:
        files = plan_files(values)
        edits = {
            REPO / "pyproject.toml": edit_pyproject((REPO / "pyproject.toml").read_text(encoding="utf-8"), package),
            REPO / "Dockerfile": edit_dockerfile((REPO / "Dockerfile").read_text(encoding="utf-8"), name),
            REPO / ".dockerignore": edit_dockerignore((REPO / ".dockerignore").read_text(encoding="utf-8"), name),
        }
    except AddServerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    verb = "would create" if args.dry_run else "created"
    for path in files:
        print(f"{verb}  {path.relative_to(REPO)}")
    for path in edits:
        print(f"{'would edit' if args.dry_run else 'edited'}   {path.relative_to(REPO)}")
    if args.dry_run:
        return 0

    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    for path, content in edits.items():
        path.write_text(content, encoding="utf-8")

    print(
        f"""
{display} is at servers/{name}/ (package {package}, port {values['port']}).

Next:
  uv sync
  cp servers/{name}/.env.example servers/{name}/.env && chmod 600 servers/{name}/.env
  # set MCP_BEARER_TOKEN in that .env
  uv run {package}
  curl http://127.0.0.1:{values['port']}/healthz

Then replace the echo tool in servers/{name}/src/{values['module']}/server.py,
add the server to the server and port tables in README.md and README.ko.md, and
add any checks that need no credentials to .github/workflows/check.yml."""
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
