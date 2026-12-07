"""Standalone browser preview of Research Lab. No strategy or trading modules."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit
import webbrowser

from dashboard.research_lab_data import ResearchLabData
from dashboard.research_lab_http import ResearchLabHTTP

FILES = {
    "/": "research-lab.html",
    "/research-lab": "research-lab.html",
    "/research-lab.html": "research-lab.html",
    "/research-lab.js": "research-lab.js",
    "/research-lab.css": "research-lab.css",
    "/common.js": "common.js",
    "/style.css": "style.css",
}
MIME = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
ROOT = Path(__file__).resolve().parent


def handler_for(lab):
    class Handler(BaseHTTPRequestHandler):
        def send(self, status, value, content_type="application/json"):
            data = (
                json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
                if content_type == "application/json" else value
            )
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            try:
                parsed = urlsplit(self.path)
                if lab.serve(self, parsed):
                    return
                asset = FILES.get(parsed.path)
                if asset:
                    path = ROOT / asset
                    if path.is_file():
                        self.send(200, path.read_bytes(), MIME[path.suffix])
                        return
                self.send(404, {"error": "Page indisponible dans cet aperçu."})
            except (BrokenPipeError, ConnectionResetError):
                return

        def log_message(self, *_):
            pass

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--open", action="store_true", help="open the preview in the default browser")
    parser.add_argument("--sample-dir", type=Path, help="directory containing sealed Kraken chunks")
    args = parser.parse_args()
    sample = (
        ResearchLabData({"kraken_sample": ("Kraken · capture publique de démonstration", args.sample_dir)})
        if args.sample_dir is not None else None
    )
    with ThreadingHTTPServer(
        ("127.0.0.1", args.port), handler_for(ResearchLabHTTP(sample, preview=True))
    ) as server:
        url = f"http://127.0.0.1:{server.server_port}/research-lab"
        print(f"NEO Research Lab : {url}", flush=True)
        if args.open:
            webbrowser.open_new_tab(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
