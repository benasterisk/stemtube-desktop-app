#!/usr/bin/env python3
"""
Serve an update manifest and the files it lists from THIS checkout, so that an
update can be tried on an installed app before anything is pushed.

    # 1. a manifest whose file URLs point at this server instead of GitHub
    python tools/gen_manifest.py <base> <target> --out /tmp/manifest.json \
        --raw-base http://127.0.0.1:8766
    # 2. serve it
    python tools/serve_manifest.py /tmp/manifest.json
    # 3. start the installed app with
    STEMTUBE_UPDATE_MANIFEST_URL=http://127.0.0.1:8766/manifest.json

GET /manifest.json      -> the manifest file given on the command line
GET /<commit>/<path>    -> `git show <commit>:<path>` (what raw.githubusercontent
                           would return once that commit is pushed)

Local testing only: binds to 127.0.0.1. Standard library only.
"""

import argparse
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")


def main():
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("manifest")
    ap.add_argument("--port", type=int, default=8766)
    args = ap.parse_args()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, kind="application/octet-stream"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = unquote(self.path.split("?", 1)[0]).lstrip("/")
            if path == "manifest.json":
                with open(args.manifest, "rb") as f:
                    return self._send(200, f.read(), "application/json")
            commit, _, rel = path.partition("/")
            if not _COMMIT.match(commit) or not rel or ".." in rel.split("/"):
                return self._send(404, b"not found\n", "text/plain")
            r = subprocess.run(["git", "show", f"{commit}:{rel}"], capture_output=True)
            if r.returncode != 0:
                return self._send(404, b"not in that commit\n", "text/plain")
            self._send(200, r.stdout)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Serving {args.manifest} and this checkout's commits on "
          f"http://127.0.0.1:{args.port}/ (Ctrl+C to stop)")
    print(f"  STEMTUBE_UPDATE_MANIFEST_URL=http://127.0.0.1:{args.port}/manifest.json")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
