"""Zero-dependency MCP stdio bridge forwarding JSON-RPC calls to LiveDebug's local HTTP bridge."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

from .ai_bridge import AI_BRIDGE_DEFAULT_PORT, AI_TOOL_SPECS, MCP_PROTOCOL_VERSION


def _http_post_json(url: str, payload: dict, timeout: float = 10.0) -> dict:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body or "{}")


def _http_get_json(url: str, timeout: float = 3.0) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body or "{}")


def _read_next_message(stream) -> tuple[dict | None, bool]:
    """Read one JSON-RPC message supporting both NDJSON and Content-Length LSP framing."""
    while True:
        line = stream.readline()
        if not line:
            return None, False
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith("content-length:"):
            try:
                length = int(stripped.split(":", 1)[1].strip())
            except ValueError:
                return None, True
            while True:
                hdr = stream.readline()
                if not hdr or not hdr.strip():
                    break
            body = stream.read(length)
            if not body:
                return None, False
            return json.loads(body), True
        return json.loads(stripped), False


def _write_response(stream, payload: dict, framed: bool) -> None:
    txt = json.dumps(payload, ensure_ascii=False)
    if framed:
        raw = txt.encode("utf-8")
        stream.write(f"Content-Length: {len(raw)}\r\n\r\n")
        stream.write(txt)
    else:
        stream.write(txt + "\n")
    stream.flush()


def handle_stdio_request(req: dict, base_url: str) -> dict | None:
    """Process one MCP JSON-RPC request via LiveDebug's HTTP bridge with graceful offline fallback."""
    method = str(req.get("method", "") or "")
    req_id = req.get("id")
    if req_id is None or method.startswith("notifications/"):
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "live-debug-mcp", "version": "0.2.2"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        try:
            schema = _http_get_json(f"{base_url.rstrip('/')}/schema", timeout=2.0)
            tools = [
                {
                    "name": t["name"],
                    "description": t["description"],
                    "inputSchema": t["inputSchema"],
                }
                for t in schema.get("tools", [])
            ]
            if tools:
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}
        except Exception:  # noqa: BLE001
            pass
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": s["name"],
                        "description": s["description"],
                        "inputSchema": s["inputSchema"],
                    }
                    for s in AI_TOOL_SPECS
                ]
            },
        }

    if method == "tools/call":
        try:
            return _http_post_json(f"{base_url.rstrip('/')}/mcp", req, timeout=15.0)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": body or str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }
        except Exception as exc:  # noqa: BLE001
            msg = (
                f"无法连接 LiveDebug 本地 AI 网桥 ({base_url})：{exc}。"
                "请确认已打开 LiveDebug 并点击「AI 接口 -> 启动 AI 网桥」。"
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": msg}, ensure_ascii=False)}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LiveDebug MCP stdio server")
    parser.add_argument(
        "--url",
        default=f"http://127.0.0.1:{AI_BRIDGE_DEFAULT_PORT}",
        help="LiveDebug local HTTP bridge URL",
    )
    args = parser.parse_args(argv)
    base_url = str(args.url).rstrip("/")

    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    while True:
        try:
            req, framed = _read_next_message(sys.stdin)
        except Exception:  # noqa: BLE001
            break
        if req is None:
            break
        resp = handle_stdio_request(req, base_url)
        if resp is not None:
            _write_response(sys.stdout, resp, framed=framed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
