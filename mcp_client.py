"""Zero-dependency Outbound MCP Client for Fairybread (Phase 2).

Connects Fairybread directly to external stdio or Streamable HTTP/SSE MCP
tool servers, caches discovered tool schemas, and executes `[MCP_CALL]`
requests locally on the user's machine.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from typing import Any
from urllib import error as urllib_error
from urllib import request as urllib_request
from uuid import uuid4


_MCP_LOCK = threading.RLock()


def default_mcp_servers_path() -> Path:
    base = (os.environ.get("LOCALAPPDATA") or "").strip()
    if base:
        return Path(base) / "Palace" / "mcp_servers.json"
    return Path.home() / ".palace" / "mcp_servers.json"


def _normalize_server(raw: dict[str, Any]) -> dict[str, Any]:
    transport = str(raw.get("transport") or "stdio").strip().lower()
    if transport not in {"stdio", "http"}:
        transport = "stdio"

    raw_args = raw.get("args")
    if isinstance(raw_args, list):
        args_list = [str(a) for a in raw_args if str(a).strip()]
    elif isinstance(raw_args, str):
        args_list = [a for a in raw_args.split() if a.strip()]
    else:
        args_list = []

    raw_env = raw.get("env")
    env_dict: dict[str, str] = {}
    if isinstance(raw_env, dict):
        env_dict = {str(k): str(v) for k, v in raw_env.items() if str(k).strip()}

    raw_headers = raw.get("headers")
    headers_dict: dict[str, str] = {}
    if isinstance(raw_headers, dict):
        headers_dict = {str(k): str(v) for k, v in raw_headers.items() if str(k).strip()}

    raw_tools = raw.get("cached_tools")
    tools_list: list[dict[str, Any]] = []
    if isinstance(raw_tools, list):
        for t in raw_tools:
            if isinstance(t, dict) and str(t.get("name") or "").strip():
                tools_list.append(
                    {
                        "name": str(t["name"]).strip(),
                        "description": str(t.get("description") or "").strip(),
                        "inputSchema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {},
                    }
                )

    status = str(raw.get("last_status") or "never").strip().lower()
    if status not in {"never", "ok", "error"}:
        status = "never"

    return {
        "id": str(raw.get("id") or uuid4().hex).strip() or uuid4().hex,
        "name": str(raw.get("name") or "MCP Server").strip() or "MCP Server",
        "transport": transport,
        "command": str(raw.get("command") or "").strip(),
        "args": args_list,
        "env": env_dict,
        "url": str(raw.get("url") or "").strip(),
        "headers": headers_dict,
        "enabled": bool(raw.get("enabled", True)),
        "cached_tools": tools_list,
        "last_status": status,
        "last_error": str(raw.get("last_error") or "").strip(),
        "last_tested_at": str(raw.get("last_tested_at") or "").strip(),
    }


def load_mcp_servers(path: Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else default_mcp_servers_path()
    with _MCP_LOCK:
        if not target.exists():
            return []
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            return []
        items = raw.get("servers", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        return [_normalize_server(item) for item in items if isinstance(item, dict)]


def save_mcp_servers(servers: list[dict[str, Any]], path: Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else default_mcp_servers_path()
    normalized = [_normalize_server(s) for s in servers if isinstance(s, dict)]
    with _MCP_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + f".tmp_{os.getpid()}_{threading.get_ident()}")
        tmp.write_text(json.dumps({"version": 1, "servers": normalized}, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    return normalized


def upsert_mcp_server(server_data: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    with _MCP_LOCK:
        servers = load_mcp_servers(path)
        sid = str(server_data.get("id") or "").strip()
        existing = next((s for s in servers if s["id"] == sid), None) if sid else None
        merged = dict(existing or {})
        merged.update(server_data)
        if not sid:
            merged["id"] = uuid4().hex
        norm = _normalize_server(merged)
        if existing is not None:
            servers = [norm if s["id"] == norm["id"] else s for s in servers]
        else:
            servers.append(norm)
        save_mcp_servers(servers, path)
        return norm


def set_mcp_server_enabled(server_id: str, enabled: bool, path: Path | None = None) -> dict[str, Any] | None:
    with _MCP_LOCK:
        servers = load_mcp_servers(path)
        updated: dict[str, Any] | None = None
        for s in servers:
            if s["id"] == server_id:
                s["enabled"] = bool(enabled)
                updated = dict(s)
                break
        if updated is not None:
            save_mcp_servers(servers, path)
        return updated


def delete_mcp_server(server_id: str, path: Path | None = None) -> bool:
    with _MCP_LOCK:
        servers = load_mcp_servers(path)
        new_servers = [s for s in servers if s["id"] != server_id]
        if len(new_servers) == len(servers):
            return False
        save_mcp_servers(new_servers, path)
        return True


def list_enabled_mcp_servers(path: Path | None = None) -> list[dict[str, Any]]:
    return [s for s in load_mcp_servers(path) if s.get("enabled")]


def _find_server(server_ref: str, path: Path | None = None) -> dict[str, Any] | None:
    ref = str(server_ref or "").strip()
    if not ref:
        return None
    ref_cf = ref.casefold()
    servers = load_mcp_servers(path)
    for s in servers:
        if s["id"] == ref:
            return s
    for s in servers:
        if s["name"].casefold() == ref_cf:
            return s
    for s in servers:
        if ref_cf in s["name"].casefold():
            return s
    return None


def _start_stdout_reader(pipe) -> queue.Queue[str | None]:
    q: queue.Queue[str | None] = queue.Queue()

    def _reader():
        try:
            for line in iter(pipe.readline, ""):
                q.put(line)
        except Exception:
            pass
        finally:
            q.put(None)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    return q


def _read_rpc_response(
    q: queue.Queue[str | None],
    expected_id: int,
    deadline: float,
) -> dict[str, Any]:
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"MCP stdio server timed out waiting for response id={expected_id}")
        try:
            line = q.get(timeout=min(remaining, 0.5))
        except queue.Empty:
            continue
        if line is None:
            raise RuntimeError("MCP stdio server closed stdout unexpectedly")
        stripped = line.strip()
        if not stripped:
            continue
        try:
            msg = json.loads(stripped)
        except ValueError:
            # Ignore non-JSON banner lines written to stdout before JSON-RPC frames
            continue
        if not isinstance(msg, dict):
            continue
        if msg.get("id") == expected_id:
            return msg


def _stdio_rpc_session(
    command: str,
    args: list[str],
    env: dict[str, str],
    calls: list[tuple[str, dict[str, Any]]],
    *,
    timeout: float = 12.0,
) -> list[dict[str, Any]]:
    if not command:
        raise ValueError("MCP stdio server command is empty")

    merged_env = os.environ.copy()
    merged_env.update(env or {})
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    proc = subprocess.Popen(
        [command, *(args or [])],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=merged_env,
        bufsize=1,
        **kwargs,
    )
    assert proc.stdin is not None and proc.stdout is not None
    q = _start_stdout_reader(proc.stdout)
    deadline = time.monotonic() + max(1.0, float(timeout))
    results: list[dict[str, Any]] = []

    try:
        def _send(payload: dict[str, Any]) -> None:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()

        # 1. initialize handshake
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "Fairybread", "version": "0.96d"},
                },
            }
        )
        init_resp = _read_rpc_response(q, 1, deadline)
        if "error" in init_resp and init_resp["error"]:
            raise RuntimeError(f"MCP initialize failed: {init_resp['error']}")

        # 2. initialized notification
        _send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        # 3. execute requested calls
        req_id = 2
        for method, params in calls:
            _send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            resp = _read_rpc_response(q, req_id, deadline)
            results.append(resp)
            req_id += 1
        return results
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _parse_sse_or_json(body: str, expected_id: int | None = None) -> dict[str, Any]:
    txt = (body or "").strip()
    if not txt:
        raise RuntimeError("Empty response from HTTP/SSE MCP server")
    if txt.startswith("{") or txt.startswith("["):
        data = json.loads(txt)
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and (expected_id is None or item.get("id") == expected_id):
                    return item
            if data and isinstance(data[0], dict):
                return data[0]
        if isinstance(data, dict):
            return data

    # SSE event stream framing (`data: {...}`)
    last_obj: dict[str, Any] | None = None
    for raw_line in txt.splitlines():
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        payload_s = line[5:].strip()
        if not payload_s or payload_s == "[DONE]":
            continue
        try:
            obj = json.loads(payload_s)
        except ValueError:
            continue
        if isinstance(obj, dict):
            last_obj = obj
            if expected_id is not None and obj.get("id") == expected_id:
                return obj
    if last_obj is not None:
        return last_obj
    raise RuntimeError("Could not parse JSON-RPC frame from HTTP/SSE MCP server response")


def _http_post_jsonrpc(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    timeout: float = 12.0,
) -> tuple[dict[str, Any] | None, str]:
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    req_headers.update(headers or {})
    data = json.dumps(payload).encode("utf-8")
    req = urllib_request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urllib_request.urlopen(req, timeout=timeout) as resp:
            sess_hdr = str(resp.headers.get("Mcp-Session-Id") or "").strip()
            body = resp.read().decode("utf-8", errors="replace")
            if payload.get("id") is None:
                return None, sess_hdr
            parsed = _parse_sse_or_json(body, expected_id=payload.get("id"))
            return parsed, sess_hdr
    except urllib_error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {exc.code} from MCP endpoint: {err_body or exc.reason}") from exc
    except urllib_error.URLError as exc:
        raise RuntimeError(f"Connection failed for MCP endpoint {url}: {exc.reason}") from exc


def _http_rpc_session(
    url: str,
    headers: dict[str, str],
    calls: list[tuple[str, dict[str, Any]]],
    *,
    timeout: float = 12.0,
) -> list[dict[str, Any]]:
    if not url:
        raise ValueError("MCP HTTP/SSE URL is empty")
    active_headers = dict(headers or {})
    init_resp, sess_id = _http_post_jsonrpc(
        url,
        active_headers,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "Fairybread", "version": "0.96d"},
            },
        },
        timeout=timeout,
    )
    if init_resp and init_resp.get("error"):
        raise RuntimeError(f"MCP initialize failed: {init_resp['error']}")
    if sess_id:
        active_headers["Mcp-Session-Id"] = sess_id
    try:
        _http_post_jsonrpc(
            url,
            active_headers,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            timeout=timeout,
        )
    except Exception:
        # Some stateless HTTP MCP endpoints return 204/405 for notifications
        pass

    results: list[dict[str, Any]] = []
    req_id = 2
    for method, params in calls:
        resp, _ = _http_post_jsonrpc(
            url,
            active_headers,
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
            timeout=timeout,
        )
        results.append(resp or {})
        req_id += 1
    return results


def _run_server_calls(
    server: dict[str, Any],
    calls: list[tuple[str, dict[str, Any]]],
    *,
    timeout: float = 12.0,
) -> list[dict[str, Any]]:
    if server.get("transport") == "http":
        return _http_rpc_session(
            server.get("url") or "",
            server.get("headers") or {},
            calls,
            timeout=timeout,
        )
    return _stdio_rpc_session(
        server.get("command") or "",
        server.get("args") or [],
        server.get("env") or {},
        calls,
        timeout=timeout,
    )


def test_and_discover_mcp_server(
    server_id: str,
    path: Path | None = None,
    *,
    timeout: float = 12.0,
) -> dict[str, Any]:
    server = _find_server(server_id, path=path)
    if server is None:
        return {"ok": False, "tools": [], "error": f"Unknown MCP server: {server_id}", "server": None}

    now_iso = datetime.now().replace(microsecond=0).isoformat()
    try:
        resps = _run_server_calls(server, [("tools/list", {})], timeout=timeout)
        first = resps[0] if resps else {}
        if first.get("error"):
            raise RuntimeError(str(first["error"]))
        result_obj = first.get("result") if isinstance(first.get("result"), dict) else {}
        raw_tools = result_obj.get("tools") if isinstance(result_obj.get("tools"), list) else []
        cleaned_tools = [
            {
                "name": str(t.get("name") or "").strip(),
                "description": str(t.get("description") or "").strip(),
                "inputSchema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {},
            }
            for t in raw_tools
            if isinstance(t, dict) and str(t.get("name") or "").strip()
        ]
        updated = upsert_mcp_server(
            {
                **server,
                "cached_tools": cleaned_tools,
                "last_status": "ok",
                "last_error": "",
                "last_tested_at": now_iso,
            },
            path=path,
        )
        return {"ok": True, "tools": cleaned_tools, "error": "", "server": updated}
    except Exception as exc:
        err_s = str(exc) or type(exc).__name__
        updated = upsert_mcp_server(
            {
                **server,
                "last_status": "error",
                "last_error": err_s[:400],
                "last_tested_at": now_iso,
            },
            path=path,
        )
        return {"ok": False, "tools": server.get("cached_tools") or [], "error": err_s, "server": updated}


def _flatten_mcp_content(result_obj: Any) -> str:
    if not isinstance(result_obj, dict):
        return str(result_obj or "")
    blocks = result_obj.get("content")
    if isinstance(blocks, list) and blocks:
        parts: list[str] = []
        for blk in blocks:
            if isinstance(blk, dict):
                if isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
                else:
                    parts.append(json.dumps(blk, ensure_ascii=False))
            else:
                parts.append(str(blk))
        return "\n".join(parts)
    if "structuredContent" in result_obj:
        return json.dumps(result_obj["structuredContent"], ensure_ascii=False)
    return json.dumps(result_obj, ensure_ascii=False)


def call_mcp_tool(
    server_ref: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    path: Path | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    server = _find_server(server_ref, path=path)
    if server is None:
        return {
            "ok": False,
            "server": server_ref,
            "tool": tool_name,
            "text": "",
            "raw": None,
            "error": f"Unknown MCP server: {server_ref!r}",
        }
    if not server.get("enabled", True):
        return {
            "ok": False,
            "server": server["name"],
            "tool": tool_name,
            "text": "",
            "raw": None,
            "error": f"MCP server {server['name']!r} is disabled in Plugins.",
        }
    tname = str(tool_name or "").strip()
    if not tname:
        return {
            "ok": False,
            "server": server["name"],
            "tool": "",
            "text": "",
            "raw": None,
            "error": "Missing MCP tool name.",
        }
    args_dict = dict(arguments or {}) if isinstance(arguments, dict) else {}
    try:
        resps = _run_server_calls(
            server,
            [("tools/call", {"name": tname, "arguments": args_dict})],
            timeout=timeout,
        )
        first = resps[0] if resps else {}
        if first.get("error"):
            return {
                "ok": False,
                "server": server["name"],
                "tool": tname,
                "text": "",
                "raw": first,
                "error": str(first["error"]),
            }
        res_obj = first.get("result")
        is_err = bool(isinstance(res_obj, dict) and res_obj.get("isError"))
        txt = _flatten_mcp_content(res_obj)
        return {
            "ok": not is_err,
            "server": server["name"],
            "tool": tname,
            "text": txt,
            "raw": res_obj,
            "error": txt[:400] if is_err else "",
        }
    except Exception as exc:
        return {
            "ok": False,
            "server": server["name"],
            "tool": tname,
            "text": "",
            "raw": None,
            "error": str(exc) or type(exc).__name__,
        }


def format_mcp_servers_for_prompt(path: Path | None = None) -> str:
    enabled = list_enabled_mcp_servers(path=path)
    if not enabled:
        return ""
    lines = [
        "[OUTBOUND MCP TOOL SERVERS CONNECTED TO FAIRYBLUE / FAIRYBREAD]:",
        'Call any tool below using: [MCP_CALL server="<server_name>" tool="<tool_name>" args=\'{"param":"value"}\']',
    ]
    for s in enabled:
        name = s["name"]
        transport = s["transport"]
        tools = s.get("cached_tools") or []
        if tools:
            tool_summaries = []
            for t in tools[:25]:
                desc = t.get("description") or ""
                if len(desc) > 90:
                    desc = desc[:89] + "…"
                tool_summaries.append(f"{t['name']}" + (f" ({desc})" if desc else ""))
            lines.append(f"- {name} [{transport}]: " + "; ".join(tool_summaries))
        else:
            lines.append(f"- {name} [{transport}]: (no cached tools yet; click Discover Tools in Plugins or try calling known tools)")
    return "\n".join(lines)
