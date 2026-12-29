#!/usr/bin/env python3
"""Check the real libcurl adapter using a server bound only to the local machine."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import threading


class Server(ThreadingHTTPServer):
    request_queue_size = 64

    def handle_error(self, request, client_address):
        # The callback intentionally cancels a response in each thread.
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            super().handle_error(request, client_address)


class Echo(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        assert len(body) == 300019 and body[24] == 0
        assert self.headers["Git-Protocol"] == "version=2"
        assert self.headers["Content-Type"] == "application/x-git-upload-pack-request"
        assert self.headers["Accept"] == "application/x-git-upload-pack-result"
        self.send_response(500 if self.path == "/bad-status" else 200)
        kind = "text/plain" if self.path == "/bad-type" else "application/x-git-upload-pack-result"
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if self.path == "/partial":
            self.close_connection = True
            self.send_header("Connection", "close")
            body = body[:900]
        self.end_headers()
        self.wfile.write(body)


with Server(("127.0.0.1", 0), Echo) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        run = subprocess.run([Path(sys.argv[1]).resolve(), f"http://127.0.0.1:{server.server_port}"],
                             env={"NO_PROXY": "*", "TACHYON_TRACE": "1"}, timeout=45,
                             capture_output=True, text=True)
        assert run.returncode == 0, run.stderr[-1500:]
        traces = [json.loads(line) for line in run.stderr.splitlines()]
        assert len(traces) == 56 and all(t["command"] == "fetch" for t in traces)
        print("56 HTTP requests passed across eight threads, including cancellation and recovery.")
    finally:
        server.shutdown()
