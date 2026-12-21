"""FastMCP server assembly, served over Streamable HTTP."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastmcp import FastMCP
from pydantic import Field

from mcp_common import build_auth, serve, setup_logging

from .config import Settings, load_settings

logger = logging.getLogger(__name__)

# Sent to the client when it connects. Say what the server covers and how to
# read its results, so the model does not have to guess.
SERVER_INSTRUCTIONS = """\
{{description}}
"""


def build_server(settings: Settings) -> FastMCP:
    mcp: FastMCP = FastMCP(
        name="{{package}}",
        instructions=SERVER_INSTRUCTIONS,
        auth=build_auth(settings),
    )

    # readOnlyHint: the tool changes nothing. openWorldHint: it calls an external
    # service. Clients use these to decide how much to confirm with the user.
    @mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
    async def echo(
        text: Annotated[str, Field(description="Text to send back")],
    ) -> dict[str, Any]:
        """Return the text as given. Replace this with the server's own tools."""
        return {"text": text}

    return mcp


def main() -> None:
    settings = load_settings()
    setup_logging(settings.log_level, settings.log_file, console=settings.log_console)
    logger.info(
        "starting {{package}} | auth=%s bind=%s:%s%s",
        settings.auth_mode,
        settings.host,
        settings.port,
        settings.mcp_path,
    )
    serve(build_server(settings), settings)
