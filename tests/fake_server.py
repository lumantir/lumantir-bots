"""A fake Lumantir MCP endpoint for the tests: same wire format, synthetic data."""
from __future__ import annotations

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIX = json.loads((Path(__file__).parent / "fixtures.json").read_text(encoding="utf-8"))
KEY = "lum_test_key"
PAID = {"air_traffic", "vessels", "tension"}
LEVELS = ["verde", "amarelo", "laranja", "vermelho"]  # as the answers carry them
LEVELS_EN = ["green", "yellow", "orange", "red"]  # as the client sends them


class FakeServer:
    """`plan="entry"` refuses the paid tools. `events` can be changed by a test. `fail` = "day" | "429" | None."""

    def __init__(self, plan: str = "entry", sse: bool = False):
        self.plan, self.sse, self.calls, self.fail = plan, sse, [], None
        self.events = copy.deepcopy(FIX["events"]["eventos"])
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.calls.append({"headers": dict(self.headers), "body": body})
                if self.headers.get("Authorization") != f"Bearer {KEY}":
                    return self._send(401, {"error": "invalid_token"})
                if outer.fail == "429":
                    return self._send(429, {"error": "too_many"}, {"Retry-After": "30"})
                name = body["params"]["name"]
                args = body["params"].get("arguments") or {}
                self._send(200, {"jsonrpc": "2.0", "id": body.get("id"), "result": outer.answer(name, args)})

            def _send(self, status, obj, extra=None):
                if outer.sse and status == 200:
                    raw = ("event: message\ndata: " + json.dumps(obj) + "\n\n").encode()
                    ctype = "text/event-stream"
                else:
                    raw, ctype = json.dumps(obj).encode(), "application/json"
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def answer(self, name: str, args: dict) -> dict:
        def err(t):
            return {"content": [{"type": "text", "text": t}], "isError": True}
        if self.fail == "day":
            return err("This key has used today's requests (50). The limit resets at midnight UTC.")
        if name == "what_if":
            return err("Unknown tool: what_if")
        if name in PAID and self.plan == "entry":
            return err(f"The `{name}` tool requires a paid plan (Agents or MCP Business). See plans at https://lumantir.com/en/agent/")
        key = name
        if name == "wars" and args.get("country"):
            key = "wars_country" if args["country"].lower() in ("taiwan", "twn") else "wars_none"
        if name == "markets" and args.get("query") and args["query"].lower() not in ("gold", "oil"):
            key = "markets_empty"
        if name == "forecasts" and args.get("query") and args["query"].lower() not in ("oil", "strait", "shipping"):
            key = "forecasts_empty"
        if key not in FIX:  # old or misspelled names fail loudly
            return err(f"Unknown tool: {name}")
        data = copy.deepcopy(FIX[key])
        if name == "events":
            items = list(self.events)
            if args.get("level") in LEVELS_EN:
                floor = LEVELS_EN.index(args["level"])
                items = [e for e in items if e.get("nivel") in LEVELS and LEVELS.index(e["nivel"]) >= floor]
            items = items[: int(args.get("limit") or 10)]
            data.update(eventos=items, total=len(items))
        data["licenca"] = {"ref": "test"}
        return {"content": [{"type": "text", "text": json.dumps(data)}], "isError": False}

    def tools(self) -> list[str]:
        return [c["body"]["params"]["name"] for c in self.calls]

    def args(self, tool: str) -> list[dict]:
        return [c["body"]["params"].get("arguments") or {} for c in self.calls if c["body"]["params"]["name"] == tool]

    def close(self):
        self.httpd.shutdown()
