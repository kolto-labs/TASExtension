"""Optional single-session HTTPS transport for the live editor."""
from __future__ import annotations

import json
import os
import secrets
import ssl
import sysconfig
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .libtas_live import atomic
from .libtas_session import read_manifest
from .supervisor import TelosError

PAGE = b"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Stasis | Live control</title><link rel="stylesheet" href="/style.css">
<script type="module" src="/live.js"></script></head>
<body><main class="remote-login">
<h1>Stasis / Live control</h1>
<p>Connect to this private libTAS session. Watch gameplay on the Wine display.</p>
<label>Session token <input type="password" id="remote-token" autocomplete="off"></label>
<button type="button" id="open-live">Connect</button>
</main></body></html>"""


def assets():
    checkout = Path(__file__).resolve().parents[2] / "demo/public"
    installed = Path(sysconfig.get_path("data")) / "share/stasis"
    root = checkout if (checkout/"js/live.js").is_file() else installed
    return {"/": ("text/html", PAGE),
            "/style.css": ("text/css", (root/"style.css").read_bytes()),
            "/live.js": ("text/javascript", (root/"js/live.js").read_bytes())}


def read_control(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as src:
        data = src.read(limit+1)
    if len(data) > limit:
        raise ValueError("oversized controller record")
    return json.loads(data)


def handler(control, token):
    public = assets()
    lock = threading.Lock()
    accepted = -1

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def reply(self, code, data=b"", mime="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", mime if mime=="image/png" else mime+"; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self'; style-src 'self'; "
                             "connect-src 'self'; img-src blob:; frame-ancestors 'none'; base-uri 'none'")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            value = self.headers.get("Authorization","").encode("latin1")
            return secrets.compare_digest(value, b"Bearer "+token)

        def do_GET(self):
            if self.path in public:
                mime, data = public[self.path]
                return self.reply(200, data, mime)
            if self.path == "/display":
                if not self.authorized():
                    return self.reply(401)
                try:
                    with os.fdopen(os.open(control/"display.png",os.O_RDONLY|os.O_NOFOLLOW),"rb") as f:
                        data = f.read(16*1024*1024+1)
                    if len(data)>16*1024*1024 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                        return self.reply(503)
                    return self.reply(200,data,"image/png")
                except OSError:
                    return self.reply(503)
            if self.path != "/status":
                return self.reply(404)
            if not self.authorized():
                return self.reply(401)
            try:
                view = read_control(control/"status.json", 65536)
            except (OSError, ValueError):
                return self.reply(503)
            self.reply(200, json.dumps(view).encode())

        def do_POST(self):
            nonlocal accepted
            if self.path != "/command":
                return self.reply(404)
            if not self.authorized():
                return self.reply(401)
            if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
                return self.reply(415)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2048:
                    return self.reply(413)
                cmd = json.loads(self.rfile.read(size))
                if (not isinstance(cmd,dict) or type(cmd.get("id")) is not int
                        or cmd.get("op") not in ("pause","play","step","seek","move","undo","redo","pointer","press","release","wheel","stop","record","save","hold","lift","motion","finish","until","focus","restart")
                        or not all(type(v) in (str,int) for v in cmd.values())):
                    return self.reply(400)
                data = json.dumps(cmd)
                if len(data) > 2048:
                    return self.reply(413)
                with lock:
                    view = read_control(control/"status.json",65536)
                    if (view.get("state") not in ("playing","held") or view["busy"]
                            or cmd["id"] != view["id"]+1 or cmd["id"] <= accepted):
                        return self.reply(409)
                    atomic(control/"command.json",data)
                    accepted = cmd["id"]
            except (ValueError, KeyError, TypeError):
                return self.reply(400)
            except OSError:
                return self.reply(503)
            self.reply(202, b'{"queued":true}')

    return Handler


def serve(ctx, args):
    session = args.source.resolve(strict=True)
    manifest = read_manifest(session)
    control = session/"control"
    if (manifest.get("replay") or not manifest.get("live") or manifest.get("status") != "running"
            or not control.is_dir() or control.is_symlink()):
        raise TelosError("select a running live session")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(args.cert, args.key)
    token = secrets.token_urlsafe(32)
    with ThreadingHTTPServer((args.bind,args.port), handler(control,token.encode())) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        # Keep the capability out of URLs, process arguments, browser storage and logs.
        fd = os.open(args.token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd,"w") as f:
            f.write(token+"\n")
        print(f"Stasis HTTPS controller on {args.bind} port {server.server_port}. "
              f"Private session token saved in {args.token_file}",flush=True)
        server.timeout = 1
        while True:
            try:
                if read_control(control/"status.json",65536).get("state")=="closed":
                    break
            except FileNotFoundError:
                if read_manifest(session).get("status")!="running":
                    break
            server.handle_request()
    return 0
