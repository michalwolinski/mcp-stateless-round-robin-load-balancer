"""Scenario runner. Usage: python run.py s1 s2 s3 s4   (runs inside the compose network)."""
import asyncio
import json
import sys
import time
import uuid

import httpx

LB = "http://lb"
ACC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
LEGACY_VER = "2025-11-25"
MODERN_VER = "2026-07-28"
PORTS = {"legacy_rr": 8080, "modern_rr": 8081, "legacy_sticky": 8082, "legacy_stateless": 8083, "modern_sticky": 8084}
LAST_ERROR_BODY: list[str] = []


def body_json(resp: httpx.Response) -> dict:
    text = resp.text
    if "data:" in text and not text.lstrip().startswith("{"):
        for line in text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:])
    try:
        return json.loads(text)
    except ValueError:
        return {}


def tool_text(msg: dict) -> str | None:
    try:
        return msg["result"]["content"][0]["text"]
    except (KeyError, IndexError, TypeError):
        return None


def legacy_init(c: httpx.Client, url: str) -> str | None:
    r = c.post(url, headers=ACC, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": LEGACY_VER, "capabilities": {}, "clientInfo": {"name": "probe", "version": "1"}}})
    if r.status_code != 200:
        raise RuntimeError(f"initialize -> {r.status_code}")
    sid = r.headers.get("mcp-session-id")
    h = dict(ACC, **({"Mcp-Session-Id": sid} if sid else {}))
    c.post(url, headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    return sid


def legacy_call(c, url, sid, name, args=None, i=2):
    h = dict(ACC, **{"MCP-Protocol-Version": LEGACY_VER})
    if sid:
        h["Mcp-Session-Id"] = sid
    r = c.post(url, headers=h, json={"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                     "params": {"name": name, "arguments": args or {}}})
    if r.status_code != 200 and not LAST_ERROR_BODY:
        LAST_ERROR_BODY.append(r.text.strip()[:200])
    return r.status_code, tool_text(body_json(r))


def modern_call(c, url, name, args=None, i=1):
    h = dict(ACC, **{"MCP-Protocol-Version": MODERN_VER, "Mcp-Method": "tools/call", "Mcp-Name": name})
    r = c.post(url, headers=h, json={"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {
        "name": name, "arguments": args or {},
        "_meta": {"io.modelcontextprotocol/protocolVersion": MODERN_VER,
                  "io.modelcontextprotocol/clientCapabilities": {}}}})
    return r.status_code, tool_text(body_json(r))


def s1_s2(clients=100, calls=10):
    out = {}
    for stack in ("legacy_rr", "modern_rr", "legacy_sticky", "legacy_stateless"):
        url = f"{LB}:{PORTS[stack]}/mcp"
        ok = fail = full = 0
        codes: dict[str, int] = {}
        hosts: dict[str, int] = {}
        with httpx.Client(timeout=10) as c:
            for _ in range(clients):
                sid = legacy_init(c, url) if stack.startswith("legacy") else None
                good = 0
                for i in range(calls):
                    st, txt = (legacy_call(c, url, sid, "whoami", i=i + 2) if stack.startswith("legacy")
                               else modern_call(c, url, "whoami", i=i + 1))
                    codes[str(st)] = codes.get(str(st), 0) + 1
                    if st == 200 and txt:
                        ok += 1
                        good += 1
                        hosts[txt] = hosts.get(txt, 0) + 1
                    else:
                        fail += 1
                full += good == calls
        out[stack] = {"clients": clients, "calls_per_client": calls, "calls_ok": ok, "calls_failed": fail,
                      "clients_all_ok": full, "http_codes": codes, "answered_by": hosts}
    with httpx.Client(timeout=8) as c:
        sid = legacy_init(c, f"{LB}:{PORTS['legacy_stateless']}/mcp")
        out["legacy_stateless_session_id_issued"] = sid is not None
    out["sample_404_body"] = LAST_ERROR_BODY[0] if LAST_ERROR_BODY else None
    return out


def s6(clients=100, calls=10):
    """A pre-2026 client (initialize + session) talking to the upgraded server behind plain round-robin."""
    url = f"{LB}:{PORTS['modern_rr']}/mcp"
    ok = fail = full = 0
    codes: dict[str, int] = {}
    issued = 0
    with httpx.Client(timeout=10) as c:
        for _ in range(clients):
            sid = legacy_init(c, url)
            issued += sid is not None
            good = 0
            for i in range(calls):
                st, txt = legacy_call(c, url, sid, "whoami", i=i + 2)
                codes[str(st)] = codes.get(str(st), 0) + 1
                if st == 200 and txt:
                    ok += 1
                    good += 1
                else:
                    fail += 1
            full += good == calls
    return {"clients": clients, "calls_per_client": calls, "session_ids_issued": issued, "calls_ok": ok,
            "calls_failed": fail, "clients_all_ok": full, "http_codes": codes}


def s1c(clients=300, calls=10, workers=8):
    """The same old-protocol round-robin test with concurrent clients, so requests of different clients interleave."""
    from concurrent.futures import ThreadPoolExecutor
    url = f"{LB}:{PORTS['legacy_rr']}/mcp"

    def one(_):
        with httpx.Client(timeout=10) as c:
            sid = legacy_init(c, url)
            return sum(1 for i in range(calls) if legacy_call(c, url, sid, "whoami", i=i + 2)[0] == 200)

    with ThreadPoolExecutor(workers) as ex:
        per_client = list(ex.map(one, range(clients)))
    return {"clients": clients, "calls_per_client": calls, "workers": workers, "calls_ok": sum(per_client),
            "calls_failed": clients * calls - sum(per_client), "clients_all_ok": sum(1 for x in per_client if x == calls)}


async def _ask(url, mode, with_callback=True):
    from mcp import Client
    import mcp.types as types

    async def cb(context, params):
        return types.ElicitResult(action="accept", content={"ok": True})

    t0 = time.perf_counter()
    try:
        async def go():
            kw = {"elicitation_callback": cb} if with_callback else {}
            async with Client(url, mode=mode, **kw) as client:
                res = await client.call_tool("ask", {})
                return str(client.protocol_version), res.content[0].text
        proto, text = await asyncio.wait_for(go(), 15)
        return {"protocol": proto, "text": text, "seconds": round(time.perf_counter() - t0, 1)}
    except asyncio.TimeoutError:
        return {"protocol": None, "text": "no answer within 15 s", "seconds": round(time.perf_counter() - t0, 1)}
    except Exception as exc:  # noqa: BLE001
        return {"protocol": None, "text": f"{type(exc).__name__}: {str(exc)[:120]}", "seconds": round(time.perf_counter() - t0, 1)}


def s7():
    """A tool that needs the client to answer a question, with a real SDK client that answers it. Direct to one container, no balancer."""
    targets = [("v1 stateful (control)", "http://v1a:8000/mcp", "legacy"),
               ("v1 stateless_http", "http://v1sa:8000/mcp", "legacy"),
               ("v2 old client, stateful (control)", "http://v2a:8000/mcp", "legacy"),
               ("v2 old client, stateless_http", "http://v2s:8000/mcp", "legacy"),
               ("v2 new client", "http://v2a:8000/mcp", "auto")]
    return {name: asyncio.run(_ask(url, mode)) for name, url, mode in targets}


def s8(clients=200, calls=10, workers=8):
    """One balancer config (stick on Mcp-Session-Id) in front of the upgraded servers, old and new clients at the same time."""
    from concurrent.futures import ThreadPoolExecutor
    url = f"{LB}:{PORTS['modern_sticky']}/mcp"

    def old(_):
        with httpx.Client(timeout=10) as c:
            sid = legacy_init(c, url)
            return sum(1 for i in range(calls) if legacy_call(c, url, sid, "whoami", i=i + 2)[0] == 200)

    def new(_):
        with httpx.Client(timeout=10) as c:
            return sum(1 for i in range(calls) if modern_call(c, url, "whoami", i=i + 1)[0] == 200)

    jobs = [("old", i) for i in range(clients)] + [("new", i) for i in range(clients)]
    import random
    random.Random(1).shuffle(jobs)
    with ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(lambda j: (j[0], (old if j[0] == "old" else new)(j[1])), jobs))
    out = {"workers": workers, "calls_per_client": calls}
    for kind in ("old", "new"):
        got = [x for k, x in results if k == kind]
        out[kind] = {"clients": len(got), "calls_ok": sum(got), "calls_failed": len(got) * calls - sum(got)}
    return out


def frontend_req_tot(names: list[str]) -> dict[str, int]:
    r = httpx.get(f"{LB}:8404/stats;csv", timeout=5).text.splitlines()
    head = r[0].lstrip("# ").split(",")
    pi, si, ti = head.index("pxname"), head.index("svname"), head.index("req_tot")
    res = {}
    for line in r[1:]:
        f = line.split(",")
        if len(f) > ti and f[si] == "FRONTEND" and f[pi] in names:
            res[f[pi]] = int(f[ti] or 0)
    return res


SEQ: list[str] = []


def _patch_httpx2():
    import httpx2
    orig = httpx2.AsyncClient.send

    async def send(self, request, *a, **kw):
        label = request.method
        if request.content:
            try:
                label += " " + json.loads(request.content).get("method", "?")
            except ValueError:
                pass
        SEQ.append(label)
        return await orig(self, request, *a, **kw)

    httpx2.AsyncClient.send = send


async def _one(url, mode):
    from mcp import Client
    t0 = time.perf_counter()
    async with Client(url, mode=mode) as client:
        t_connected = time.perf_counter()
        res = await client.call_tool("whoami", {})
        t_called = time.perf_counter()
        proto = client.protocol_version
    return {"protocol": str(proto), "connect_ms": round((t_connected - t0) * 1000, 1),
            "first_call_ms": round((t_called - t0) * 1000, 1), "answer": str(res.content[0].text)}


def s3():
    out = {}
    cases = [("legacy_sticky", "legacy", "f_legacy_sticky"), ("legacy_sticky", "auto", "f_legacy_sticky"),
             ("modern_rr", "auto", "f_modern_rr"),
             ("modern_rr", "2026-07-28", "f_modern_rr")]
    _patch_httpx2()
    for stack, mode, fe in cases:
        SEQ.clear()
        before = frontend_req_tot([fe])[fe]
        runs = [asyncio.run(_one(f"{LB}:{PORTS[stack]}/mcp", mode)) for _ in range(20)]
        after = frontend_req_tot([fe])[fe]
        runs_ms = sorted(r["first_call_ms"] for r in runs)
        out[f"{stack}/{mode}"] = {"protocol": runs[0]["protocol"], "http_requests_per_connection": (after - before) / 20,
                                  "request_sequence": SEQ[: len(SEQ) // 20],
                                  "first_call_median_ms": runs_ms[len(runs_ms) // 2], "first_call_ms_all": runs_ms}
    return out


def s4(n=300, workers=8):
    """Concurrent clients, so round-robin interleaves; one sequential client would always hop to the next replica."""
    from concurrent.futures import ThreadPoolExecutor
    url = f"{LB}:{PORTS['modern_rr']}/mcp"
    out = {}

    def one(store):
        with httpx.Client(timeout=10) as c:
            st, h = modern_call(c, url, "start_job", {"n": 3, "store": store})
            st2, txt = modern_call(c, url, "job_status", {"handle": h, "store": store})
            return bool(txt and txt.startswith("started on"))

    for store in ("mem", "db"):
        with ThreadPoolExecutor(workers) as ex:
            found = sum(ex.map(one, [store] * n))
        out[store] = {"handles": n, "found_on_next_call": found, "workers": workers}
    with httpx.Client(timeout=10) as c:  # single sequential client, for contrast
        found = 0
        for _ in range(60):
            st, h = modern_call(c, url, "start_job", {"n": 3, "store": "mem"})
            st2, txt = modern_call(c, url, "job_status", {"handle": h, "store": "mem"})
            found += bool(txt and txt.startswith("started on"))
        out["mem_sequential_client"] = {"handles": 60, "found_on_next_call": found}
    return out


def load(stack: str, seconds: int, workers: int = 12):
    import threading
    url = f"{LB}:{PORTS[stack]}/mcp"
    legacy = stack.startswith("legacy")
    stop = time.time() + seconds
    stats = {"calls": 0, "ok": 0, "failed": 0, "sessions_started": 0, "sessions_lost": 0, "init_failed": 0,
             "errors": {}}
    lock = threading.Lock()
    timeline: list[tuple[float, bool]] = []
    log: list[list] = []  # one row per call: start second, milliseconds, 1 if it worked, replica name or error
    t0 = time.time()

    def bump(key, n=1):
        with lock:
            stats[key] += n

    def worker():
        sid = None
        ready = False
        with httpx.Client(timeout=5) as c:
            while time.time() < stop:
                started = time.time()
                clock = time.perf_counter()
                txt = None
                try:
                    if legacy and not ready:
                        sid = legacy_init(c, url)  # stays None on a stateless server: no session id is issued
                        ready = True
                        bump("sessions_started")
                    st, txt = (legacy_call(c, url, sid, "whoami") if legacy else modern_call(c, url, "whoami"))
                    good = st == 200 and bool(txt)
                except Exception as exc:  # noqa: BLE001
                    good, st = False, type(exc).__name__
                    ready = False
                elapsed_ms = (time.perf_counter() - clock) * 1000
                with lock:
                    stats["calls"] += 1
                    timeline.append((time.time() - t0, good))
                    log.append([round(started - t0, 3), round(elapsed_ms, 2), int(good), txt if good else str(st)])
                    if good:
                        stats["ok"] += 1
                    else:
                        stats["failed"] += 1
                        stats["errors"][str(st)] = stats["errors"].get(str(st), 0) + 1
                if not good and legacy and st == 404:
                    bump("sessions_lost")
                    ready = False
                time.sleep(0.02)

    ts = [threading.Thread(target=worker) for _ in range(workers)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    per_s: dict[int, list[int]] = {}
    for t, g in timeline:
        a = per_s.setdefault(int(t), [0, 0])
        a[0] += 1
        a[1] += g
    stats["per_second"] = [[s, v[0], v[1]] for s, v in sorted(per_s.items())]
    stats["call_log"] = sorted(log)
    return stats


if __name__ == "__main__":
    which = sys.argv[1]
    if which == "s1s2":
        res = s1_s2()
    elif which == "s3":
        res = s3()
    elif which == "s7":
        res = s7()
    elif which == "s8":
        res = s8()
    elif which == "s1c":
        res = s1c()
    elif which == "s6":
        res = s6()
    elif which == "s4":
        res = s4()
    elif which == "load":
        res = load(sys.argv[2], int(sys.argv[3]))
    else:
        raise SystemExit("unknown scenario")
    import os
    suffix = ("-" + sys.argv[2] if which == "load" else "") + (f"-rtt{os.environ['RTT_MS']}" if os.environ.get("RTT_MS") else "")
    calls = res.pop("call_log", None)
    json.dump(res, open(f"/lab/runs/{which}{suffix}.json", "w"), indent=1)
    if calls is not None:  # compact: tens of thousands of rows, [start s, ms, worked, replica or error]
        json.dump(calls, open(f"/lab/runs/{which}{suffix}-calls.json", "w"), separators=(",", ":"))
    print(json.dumps({k: v for k, v in res.items() if k != "per_second"}, indent=1)[:3500])
