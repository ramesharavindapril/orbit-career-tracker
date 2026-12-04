"""Serve the tracker board and persist status changes to tasks.json.

  python tracker/serve.py            # http://127.0.0.1:8777
"""
import json
import pathlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).parent
F = HERE / "tasks.json"
STATUSES = {"todo", "doing", "blocked", "done"}


class H(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(HERE), **kw)

    def do_POST(self):
        if self.path != "/api/set":
            self.send_error(404)
            return
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        key, status = body.get("key"), body.get("status")
        d = json.loads(F.read_text())
        ok = False
        if status in STATUSES:
            for t in d["tasks"]:
                if t["key"] == key:
                    t["status"] = status
                    if body.get("notes") is not None:
                        t["notes"] = body["notes"]
                    ok = True
        if ok:
            F.write_text(json.dumps(d, indent=2))
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": ok}).encode())


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8777), H).serve_forever()
