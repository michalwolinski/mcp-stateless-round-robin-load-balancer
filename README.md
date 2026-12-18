# MCP stateless behind a round-robin balancer: the lab

Scripts and raw results for [MCP Without Sessions: What 2026-07-28 Changes Behind a Round-Robin Load Balancer](https://wolinski.com/blog/mcp-stateless-round-robin-load-balancer.html)
by [Michał Woliński](https://wolinski.com).
Three replicas of a one-tool Python server behind HAProxy 3.0, once on the Python SDK `mcp` 1.30.0 (old protocol) and once
on 2.3.0 (2026-07-28 plus the old protocol on the same endpoint). A runner plays the client and writes every result to `runs/*.json`.

Requirements: Docker with Compose. The measurements in the article ran on Ubuntu 26.04.1 LTS.

```sh
docker build -t probe-v1 --build-arg MCP_VERSION=1.30.0 --build-arg SERVER=server_v1 .
docker build -t probe-v2 --build-arg MCP_VERSION=2.3.0  --build-arg SERVER=server_v2 .
docker build -t probe-client -f Dockerfile.client .
docker compose up -d      # nine servers, one stateless v2 server, HAProxy on 18080-18084 and 18404
./run_all.sh              # about five minutes, rewrites runs/*.json; the rolling restart restarts replicas
docker compose down
```

`./run_load.sh` repeats only the three rolling-restart runs (about two and a half minutes). Besides `runs/load-<stack>.json` it writes
`runs/load-<stack>-calls.json`: one row per call, `[start second, milliseconds, 1 if it worked, replica name or error]`.
`runs/prev-load/` holds the first load runs, made before the per-call log existed; the article uses the newer ones.

Ports: 18080 old protocol round-robin, 18081 2026-07-28 round-robin, 18082 old protocol with sticky routing,
18083 old protocol with `stateless_http=True`, 18084 the sticky configuration in front of the 2.3.0 servers.

## Layout

| Path | What it is |
|---|---|
| `server_v1.py`, `server_v2.py` | the server for SDK 1.30.0 (`whoami`, `ask`) and for 2.3.0 (also `start_job`/`job_status` with handles in memory or in a shared SQLite file) |
| `Dockerfile`, `Dockerfile.client`, `compose.yml` | the server image (SDK version as build argument), the client image, three replicas per stack |
| `haproxy.cfg` | the balancer: round-robin, sticky on `Mcp-Session-Id`, and the variants of the article |
| `run.py` | the runner: every scenario, the handle store and the rolling-restart load |
| `run_all.sh`, `run_load.sh` | rerun every scenario, or only the three rolling-restart runs |
| `runs/` | the raw output, one JSON file per scenario; `run_all.log` is the console log of the last full run |

License: MIT.
