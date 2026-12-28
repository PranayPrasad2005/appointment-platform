"""What n8n finds at http://internal-api:8001 during the check (run.py).

Passes each request to the real internal API, remembers it, and spoils some of the
answers. The faults, by kind:

  reminder        the first item sent is answered 503, once
  review_request  the first item sent is answered 500, every time
  no_show         the due list takes 8 s to arrive, longer than the time between two runs
  daily_summary   the first 5 items sent get no answer: a timeout, then closed connections
  any             after /wrong-credential/<kind>: its calls carry another token

Port 8002, only on this container's loopback, is for run.py:
GET /requests, POST /wrong-credential/<kind>, POST /right-credential/<kind>.
"""
import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

lock = threading.Lock()
requests: list[dict] = []
wrong_credential: set[str] = set()
chosen: dict[str, str] = {}
NO_ANSWERS = 5
TIMEOUT = 10  # of the workflows' HTTP nodes


def fault(entry: dict) -> str | None:
    """Called with the lock held, with the request already in the list."""
    kind, what = entry["kind"], entry["what"]
    if what == "due":
        return "slow" if kind == "no_show" else None
    if what != "messages":
        return None
    first = chosen.setdefault(kind, entry["item"]) == entry["item"]
    before = sum(r["kind"] == kind and r["what"] == what for r in requests) - 1
    if kind == "reminder" and before == 0:
        return "503"
    if kind == "review_request" and first:
        return "500"
    if kind == "daily_summary" and before < NO_ANSWERS:
        return "timeout" if before == 0 else "closed"
    return None


class Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.handle_it()

    do_POST = do_GET

    def handle_it(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = urlsplit(self.path).path
        parts = path.strip("/").split("/")
        if parts[:2] != ["internal", "automation"]:
            return self.answer(*self.forward(body, self.headers.get("Authorization")))
        data = json.loads(body) if body else {}
        entry = {
            "at": time.time(), "what": parts[2], "kind": data.get("kind") or parts[-1], "query": urlsplit(self.path).query,
            "item": data.get("booking_id") or data.get("tenant_id"), "workflow": data.get("workflow_id"), "status": None,
        }
        if entry["what"] == "check-report":  # from the check's own workflow (run.py)
            entry["body"] = data
        with lock:
            requests.append(entry)
            spoiled = fault(entry)
            wrong = entry["kind"] in wrong_credential
        if spoiled in ("timeout", "closed"):
            entry["status"] = spoiled
            time.sleep(TIMEOUT + 1 if spoiled == "timeout" else 0)
            self.close_connection = True
            return None
        if spoiled in ("503", "500"):
            entry["status"] = int(spoiled)
            return self.answer(int(spoiled), b"Internal Server Error", "text/plain")
        status, answer, content_type = self.forward(body, "Bearer wrong" if wrong else self.headers.get("Authorization"))
        entry["status"] = status
        if status == 200:
            answered = json.loads(answer)
            entry["answer"] = len(answered["items"]) if "items" in answered else [answered["status"], answered.get("reason")]
        if spoiled == "slow":  # the list is already made: two runs hold the same items
            time.sleep(8)
        return self.answer(status, answer, content_type)

    def forward(self, body, authorization):
        upstream = http.client.HTTPConnection("backend-internal", 8001, timeout=30)
        headers = {"Content-Type": self.headers.get("Content-Type") or "application/json"}
        if authorization:
            headers["Authorization"] = authorization
        upstream.request(self.command, self.path, body, headers)
        response = upstream.getresponse()
        return response.status, response.read(), response.getheader("Content-Type")

    def answer(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Control(Gate):
    def handle_it(self):
        _, action, *kind = self.path.split("/")
        with lock:
            if action == "wrong-credential":
                wrong_credential.add(kind[0])
            elif action == "right-credential":
                wrong_credential.discard(kind[0])
            body = json.dumps(requests).encode()
        self.answer(200, body, "application/json")


if __name__ == "__main__":
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 8002), Control).serve_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8001), Gate).serve_forever()
