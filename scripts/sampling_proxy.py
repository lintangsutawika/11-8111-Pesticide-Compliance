"""Tiny OpenAI-compatible proxy that sets the model's recommended sampling on every request.

Some harnesses cannot send all sampling parameters (pi sends none; OpenHands cannot send
presence_penalty and defaults to temperature 0). This proxy forwards every request to the
upstream endpoint and, for completion requests, overwrites the sampling fields in the JSON
body with the given values, so every harness runs with the same sampling. Responses
(including SSE streams) are passed through unchanged.

  python3 scripts/sampling_proxy.py --upstream https://host/v1 --port 18001 \
      --sampling '{"temperature":1.0,"top_p":0.95,"top_k":20,"min_p":0.0,"presence_penalty":1.5,"repetition_penalty":1.0}'

Clients then use base URL http://127.0.0.1:18001/v1 (same API key). Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
       "trailers", "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding"}


def make_handler(upstream: str, sampling: dict, counter: list):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):  # quiet
            pass

        def _forward(self, method: str):
            path = self.path
            if path.startswith("/v1"):
                path = path[3:]
            url = upstream + path
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else None
            if body and method == "POST" and path.rstrip("/").endswith("completions"):
                try:
                    req = json.loads(body)
                    req.update(sampling)
                    body = json.dumps(req).encode()
                    counter[0] += 1
                except json.JSONDecodeError:
                    pass
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            r = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                resp = urllib.request.urlopen(r, timeout=3600)
            except urllib.error.HTTPError as e:
                resp = e
            except Exception as e:  # upstream unreachable
                msg = json.dumps({"error": {"message": f"sampling proxy: {e}"}}).encode()
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
                return
            self.send_response(resp.status if hasattr(resp, "status") else resp.code)
            for k, v in resp.headers.items():
                if k.lower() not in HOP:
                    self.send_header(k, v)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                while True:
                    chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            self._forward("GET")

        def do_POST(self):
            self._forward("POST")

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--upstream", required=True, help="upstream base URL ending in /v1")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--sampling", required=True, help="JSON object of sampling fields to set")
    args = ap.parse_args()
    sampling = json.loads(args.sampling)
    counter = [0]
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.upstream.rstrip("/"), sampling, counter))
    srv.daemon_threads = True
    print(f"sampling proxy on 127.0.0.1:{args.port} -> {args.upstream} with {sampling}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
