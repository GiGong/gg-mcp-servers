"""Serve a FastMCP server over Streamable HTTP with a /healthz route."""

from __future__ import annotations

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from .settings import ServerSettings


def serve(mcp: FastMCP, settings: ServerSettings) -> None:
    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_request: Request) -> JSONResponse:
        # Reachable without authentication from the public URL, so it reports
        # liveness only. Nothing about the server's configuration is public.
        return JSONResponse({"status": "ok"})

    mcp.run(
        transport="http",
        host=settings.host,
        port=settings.port,
        path=settings.mcp_path,
        # The banner goes straight to the console, and with log_config=None
        # uvicorn adds no handlers of its own: its startup and access lines then
        # go through setup_logging(), into LOG_FILE and through the masking.
        show_banner=False,
        uvicorn_config={"log_config": None},
    )
