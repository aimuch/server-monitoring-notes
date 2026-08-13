#!/usr/bin/env python3
"""告警报文接收器 —— 把收到的 POST 原样存下来，供验证时查看。

不是生产组件，纯粹是为了在**没有真实钉钉/飞书 token** 的情况下，
把 Alertmanager 和适配器实际发出去的报文抓下来看。

  POST /<任意路径>   记录一条，返回 {"ok":true}
  GET  /            列出收到的全部报文（JSON 数组，最新在最后）
  GET  /count       只返回条数
  DELETE /          清空
"""
import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RECEIVED = []


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = raw
        RECEIVED.append({
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "path": self.path,
            "content_type": self.headers.get("Content-Type"),
            "body": body,
        })
        self._send(200, {"ok": True, "count": len(RECEIVED)})

    def do_GET(self):
        if self.path.startswith("/count"):
            self._send(200, {"count": len(RECEIVED)})
        else:
            self._send(200, RECEIVED)

    def do_DELETE(self):
        RECEIVED.clear()
        self._send(200, {"ok": True, "count": 0})

    def log_message(self, fmt, *args):
        print(f"{self.command} {self.path}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
