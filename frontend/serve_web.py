"""Serve the local release without caching HTML or bootstrap entry points."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import argparse

DEFAULT_WEB = Path(__file__).resolve().parent / "build" / "web"


class ReleaseHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--directory", type=Path, default=DEFAULT_WEB)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), partial(ReleaseHandler, directory=str(args.directory.resolve())))
    print(f"Serving HTTP on 127.0.0.1 port {args.port}", flush=True)
    server.serve_forever()
