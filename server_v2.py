"""Modern server: mcp 2.x MCPServer (2026-07-28). Handles kept in memory or in a shared SQLite file."""
import os
import socket
import sqlite3
import uuid

from mcp.server import MCPServer
from mcp.server.mcpserver import AcceptedElicitation, Context
from pydantic import BaseModel

mcp = MCPServer("probe")
MEM: dict[str, tuple[str, int]] = {}
DB = "/data/jobs.db"


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(DB, timeout=10)
    con.execute("create table if not exists jobs(id text primary key, host text, n int)")
    return con


class Answer(BaseModel):
    ok: bool


@mcp.tool()
async def ask(ctx: Context) -> str:
    """Needs the client to answer a question (elicitation)."""
    try:
        result = await ctx.elicit("proceed?", Answer)
        return "elicited:accept" if isinstance(result, AcceptedElicitation) else "elicited:other"
    except Exception as exc:  # noqa: BLE001
        return f"ERR {type(exc).__name__}"


@mcp.tool()
def whoami() -> str:
    return socket.gethostname()


@mcp.tool()
def start_job(n: int, store: str = "mem") -> str:
    """Mint an explicit handle; the state behind it lives in `mem` (this process) or `db` (shared file)."""
    handle = uuid.uuid4().hex[:12]
    if store == "mem":
        MEM[handle] = (socket.gethostname(), n)
    else:
        with _db() as con:
            con.execute("insert into jobs values(?,?,?)", (handle, socket.gethostname(), n))
    return handle


@mcp.tool()
def job_status(handle: str, store: str = "mem") -> str:
    if store == "mem":
        row = MEM.get(handle)
    else:
        with _db() as con:
            row = con.execute("select host, n from jobs where id=?", (handle,)).fetchone()
    return "unknown handle" if row is None else f"started on {row[0]}, n={row[1]}"


app = mcp.streamable_http_app(host="0.0.0.0", stateless_http=os.environ.get("STATELESS") == "1")
