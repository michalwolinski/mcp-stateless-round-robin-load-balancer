"""Legacy server: mcp 1.x FastMCP. STATELESS=1 turns on stateless_http."""
import os
import socket

from mcp.server.fastmcp import Context, FastMCP
from pydantic import BaseModel

mcp = FastMCP("probe", host="0.0.0.0", stateless_http=os.environ.get("STATELESS") == "1")


class Answer(BaseModel):
    ok: bool


@mcp.tool()
def whoami() -> str:
    return socket.gethostname()


@mcp.tool()
async def ask(ctx: Context) -> str:
    """Needs a server-to-client request (elicitation)."""
    try:
        result = await ctx.elicit("proceed?", Answer)
        return "elicited:accept" if result.action == "accept" else "elicited:other"
    except Exception as exc:  # noqa: BLE001
        return f"ERR {type(exc).__name__}"


app = mcp.streamable_http_app()
