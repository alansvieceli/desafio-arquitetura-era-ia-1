"""Suíte de caracterização da v1: fala só com a borda; admin só para reset."""
import json
import os
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BASE = os.environ.get("HELPDESK_URL", "http://localhost:8000")
ADMIN = "http://localhost:8090"
EXPECTED = Path(__file__).parent / "expected"
TIMEOUT = 25

TEXT_42 = "Meu pedido #481516 não chegou e já passou do prazo, urgente"
TEXT_02 = "Tenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065."


def call(method, url, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get_no_redirect(url):
    """GET sem seguir redirect: devolve (status, headers, corpo)."""
    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=TIMEOUT) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.headers, e.read()


def sse_events(raw):
    """Texto SSE -> lista de (event, data); evento sem `event:` é 'message'."""
    events = []
    for block in raw.decode("utf-8").split("\n\n"):
        if block.strip():
            fields = dict(line.split(": ", 1) for line in block.splitlines())
            events.append((fields.get("event", "message"), json.loads(fields["data"])))
    return events


def fixture(name):
    return json.loads((EXPECTED / name).read_text(encoding="utf-8"))


class Features(unittest.TestCase):
    def setUp(self):
        status, _ = call("POST", ADMIN + "/admin/reset")
        self.assertEqual(status, 200)

    def post(self, path, body):
        status, raw = call("POST", BASE + path, body)
        return status, json.loads(raw)

    def assert_422(self, path, body, loc, typ):
        status, out = self.post(path, body)
        self.assertEqual(status, 422)
        self.assertEqual([(d["loc"], d["type"]) for d in out["detail"]], [(loc, typ)])

    def test_health(self):
        status, raw = call("GET", BASE + "/health")
        self.assertEqual((status, json.loads(raw)), (200, {"status": "ok"}))

    def test_f1_classification(self):
        status, out = self.post("/tickets/classification", {"ticket_id": "TK-00042", "text": TEXT_42})
        self.assertEqual(status, 200)
        self.assertEqual(out, fixture("f1_tk00042.json"))

    def test_f2_reply_suggestion(self):
        status, raw = call("POST", BASE + "/tickets/reply-suggestion",
                           {"ticket_id": "TK-00042", "text": TEXT_42})
        self.assertEqual(status, 200)
        events = sse_events(raw)
        self.assertEqual(events[-1], ("end", {"ticket_id": "TK-00042"}))
        self.assertEqual("".join(d["chunk"] for e, d in events[:-1]), fixture("f2_tk00042.json")["suggestion"])

    def test_f3_topics_one_day(self):
        status, out = self.post("/reports/topics", {"start": "2026-08-01", "end": "2026-08-01"})
        self.assertEqual(status, 202)
        location = f"/reports/topics/status/{out['id']}"
        for _ in range(40):
            status, headers, _ = get_no_redirect(BASE + location)
            if status == 303:
                break
            self.assertEqual(status, 200)
            time.sleep(1)
        self.assertEqual(status, 303)
        status, _, raw = get_no_redirect(BASE + headers["Location"])
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), fixture("f3_2026-08-01.json"))

    def test_f4_extraction_tk00042(self):
        status, out = self.post("/tickets/extraction", {"ticket_id": "TK-00042", "text": TEXT_42})
        self.assertEqual(status, 200)
        self.assertEqual(out, fixture("f4_tk00042.json"))

    def test_f4_extraction_tk00002(self):
        status, out = self.post("/tickets/extraction", {"ticket_id": "TK-00002", "text": TEXT_02})
        self.assertEqual(status, 200)
        self.assertEqual(out, fixture("f4_tk00002.json"))

    def test_f1_missing_text(self):
        self.assert_422("/tickets/classification", {"ticket_id": "TK-00042"}, ["body", "text"], "missing")

    def test_f2_empty_text(self):
        self.assert_422("/tickets/reply-suggestion", {"ticket_id": "TK-00042", "text": ""},
                        ["body", "text"], "string_too_short")

    def test_f4_missing_ticket_id(self):
        self.assert_422("/tickets/extraction", {"text": TEXT_42}, ["body", "ticket_id"], "missing")

    def test_f3_start_after_end(self):
        status, out = self.post("/reports/topics", {"start": "2026-08-02", "end": "2026-08-01"})
        self.assertEqual(status, 422)
        self.assertEqual(out, {"detail": "A data inicial é posterior à data final"})


if __name__ == "__main__":
    unittest.main()
