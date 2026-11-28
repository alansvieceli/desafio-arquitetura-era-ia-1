"""Aceite da main: falhas injetadas em /admin, tudo observado pela borda.

CA-nn = n-ésimo critério de aceite do enunciado, na ordem em que aparecem (CA-16 a CA-24:
os dois últimos de "Gateway" e os sete de "Fluxos de chamada"). Stdlib. Cada teste começa e termina com /admin/reset (nenhuma falha vaza). Todo status
coletado passa por `http()`, que recusa 504 (CA-23).
"""
import json
import os
import time
import unittest
import urllib.error
import urllib.request

BASE = os.environ.get("HELPDESK_URL", "http://localhost:8000")
ADMIN = "http://localhost:8090"
TEXT = "Meu pedido #481516 não chegou e já passou do prazo, urgente"
TICKET = {"ticket_id": "TK-00042", "text": TEXT}
DAY = {"start": "2026-08-01", "end": "2026-08-01"}
UNAVAILABLE = {"detail": "Serviço de IA indisponível"}
GPT, CLAUDE = "gpt-fake-large", "claude-fake-large"
MINI = ("gpt-fake-mini", "claude-fake-mini")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def http(method, url, body=None, timeout=70):
    """-> (status, headers, corpo bytes, segundos). Nunca segue redirect."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    start = time.monotonic()
    try:
        with OPENER.open(req, timeout=timeout) as r:
            status, headers, raw = r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        with e:
            status, headers, raw = e.code, e.headers, e.read()
    assert status != 504, f"504 em {method} {url}"  # CA-23
    return status, headers, raw, time.monotonic() - start


def stream(path, body, timeout=70):
    """POST SSE lendo linha a linha -> (status, content-type, [(t, event, data)], total)."""
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    start = time.monotonic()
    events, event = [], "message"
    with OPENER.open(req, timeout=timeout) as r:
        assert r.status != 504
        for line in r:
            line = line.decode("utf-8").rstrip("\n")
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                events.append((time.monotonic() - start, event, json.loads(line[6:])))
                event = "message"
        return r.status, r.headers["Content-Type"], events, time.monotonic() - start


def silence(events):
    """Maior intervalo sem nenhum evento, contando a espera pelo primeiro (o que a borda corta em 30 s)."""
    times = [0.0] + [t for t, _, _ in events]
    return max(b - a for a, b in zip(times, times[1:]))


def chunks(events):
    return "".join(d["chunk"] for _, e, d in events if e == "message")


def fail(provider, mode, model=None):
    body = {"provider": provider, "mode": mode, **({"model": model} if model else {})}
    status, *_ = http("POST", ADMIN + "/admin/failures", body)
    assert status == 200, status


def calls():
    """Chamadas ao provider, da mais antiga para a mais nova: [(model, status), ...]."""
    _, _, raw, _ = http("GET", ADMIN + "/admin/calls?last=500")
    return [(c["model"], c["status"]) for c in reversed(json.loads(raw))]


def topics_calls():
    _, _, raw, _ = http("GET", ADMIN + "/admin/calls?last=200")
    return [c for c in json.loads(raw) if c["task"] == "topics"]


def job(body):
    """Cria o job F3 e faz polling até estado final -> (state, corpo, segundos desde o POST)."""
    start = time.monotonic()
    status, headers, raw, _ = http("POST", BASE + "/reports/topics", body)
    assert status == 202, status
    location = headers["Location"]
    while time.monotonic() - start < 90:
        status, headers, raw, _ = http("GET", BASE + location)
        if status == 303:
            status, _, raw, _ = http("GET", BASE + headers["Location"])
            return "done", json.loads(raw), time.monotonic() - start
        state = json.loads(raw)
        if state["state"] == "failed":
            return "failed", state, time.monotonic() - start
        time.sleep(1)
    raise AssertionError("job não terminou em 90 s")


class Acceptance(unittest.TestCase):
    def setUp(self):
        http("POST", ADMIN + "/admin/reset")

    def tearDown(self):
        http("POST", ADMIN + "/admin/reset")

    def f1(self):
        status, _, raw, secs = http("POST", BASE + "/tickets/classification", TICKET)
        return status, json.loads(raw), secs

    def f4(self):
        status, _, raw, secs = http("POST", BASE + "/tickets/extraction", TICKET)
        return status, json.loads(raw), secs

    # --- CA-16: 2 tentativas no primário, depois o outro provider ---
    def test_ca16_f1_retry_then_other_provider(self):
        fail("openai", "error_500")
        status, out, _ = self.f1()
        self.assertEqual((status, out["category"]), (200, "delivery"))
        self.assertEqual(calls(), [(GPT, 500), (GPT, 500), (CLAUDE, 200)])

    def test_ca16_f2_retry_then_other_provider(self):
        fail("anthropic", "error_500")
        status, _, events, _ = stream("/tickets/reply-suggestion", TICKET)
        self.assertEqual(status, 200)
        self.assertEqual(events[-1][1], "end")
        self.assertTrue(chunks(events))
        self.assertEqual(calls(), [(CLAUDE, 500), (CLAUDE, 500), (GPT, 200)])

    # --- CA-17: tabela de fallback por feature (os dois large derrubados por modelo) ---
    def down_large(self):
        fail("openai", "error_500", GPT)
        fail("anthropic", "error_500", CLAUDE)

    def test_ca17_f1_weak_model(self):
        self.down_large()
        status, out, _ = self.f1()
        self.assertEqual(status, 200)
        self.assertIn("category", out)
        self.assertEqual(calls()[-1], ("gpt-fake-mini", 200))

    def test_ca17_f2_weak_model(self):
        self.down_large()
        status, _, events, _ = stream("/tickets/reply-suggestion", TICKET)
        self.assertEqual((status, events[-1][1]), (200, "end"))
        self.assertTrue(chunks(events))
        self.assertEqual(calls()[-1], ("claude-fake-mini", 200))

    def test_ca17_f3_weak_model(self):
        self.down_large()
        state, out, _ = job(DAY)
        self.assertEqual(state, "done")
        self.assertEqual(out["total_tickets"], 137)
        self.assertIn(("claude-fake-mini", 200), calls())

    def test_ca17_f4_no_weak_model_is_503(self):
        self.down_large()
        status, out, secs = self.f4()
        self.assertEqual((status, out), (503, UNAVAILABLE))
        self.assertLess(secs, 15)
        self.assertFalse([m for m, _ in calls() if m in MINI])

    def test_ca17_f4_other_provider_when_primary_down(self):
        fail("openai", "error_500")
        status, out, _ = self.f4()
        self.assertEqual((status, out["order_number"]), (200, "#481516"))
        self.assertEqual(calls(), [(GPT, 500), (GPT, 500), (CLAUDE, 200)])

    def test_f1_both_timeout_is_503(self):
        fail("openai", "timeout")
        fail("anthropic", "timeout")
        status, out, secs = self.f1()
        self.assertEqual((status, out), (503, UNAVAILABLE))
        self.assertLessEqual(secs, 15)

    def test_ca17_f1_everything_down_is_503(self):
        fail("openai", "error_500")
        fail("anthropic", "error_500")
        status, out, _ = self.f1()
        self.assertEqual((status, out), (503, UNAVAILABLE))

    # --- CA-18: F1 síncrona rápida ---
    def test_ca18_f1_under_3s(self):
        status, _, secs = self.f1()
        self.assertEqual(status, 200)
        self.assertLessEqual(secs, 3)

    # --- CA-19: streaming de verdade ---
    def test_ca19_first_chunk_early(self):
        status, ctype, events, total = stream("/tickets/reply-suggestion", TICKET)
        self.assertEqual(status, 200)
        self.assertTrue(ctype.startswith("text/event-stream"), ctype)
        self.assertLessEqual(events[0][0], 1.5)
        self.assertLess(events[0][0], total / 2)
        self.assertEqual(events[-1][1:], ("end", {"ticket_id": "TK-00042"}))

    # --- CA-20: F3 assíncrona, 5000 tickets ---
    def test_ca20_month_report(self):
        month = {"start": "2026-08-01", "end": "2026-08-31"}
        status, headers, raw, secs = http("POST", BASE + "/reports/topics", month)
        self.assertEqual(status, 202)
        self.assertLessEqual(secs, 1)
        self.assertEqual(headers["Retry-After"], "5")
        location = headers["Location"]
        self.assertTrue(location.startswith("/reports/topics/status/"))
        status, _, raw, _ = http("GET", BASE + location)
        self.assertEqual(status, 200)
        self.assertIn(json.loads(raw)["state"], ("pending", "running"))
        job_id = location.rsplit("/", 1)[1]
        status, _, _, _ = http("GET", f"{BASE}/reports/topics/{job_id}")
        self.assertEqual(status, 409)  # resultado ainda não pronto
        for _ in range(90):
            status, headers, raw, _ = http("GET", BASE + location)
            if status == 303:
                break
            time.sleep(1)
        self.assertEqual(status, 303)
        status, _, raw, _ = http("GET", BASE + headers["Location"])
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["total_tickets"], 5000)
        done = [c for c in topics_calls() if c["status"] == 200]
        self.assertGreaterEqual(len(done), 34)

    def test_ca20_unknown_job_is_404(self):
        for path in ("/reports/topics/status/nao-existe", "/reports/topics/nao-existe"):
            self.assertEqual(http("GET", BASE + path)[0], 404)

    # --- CA-21: provider inteiro fora -> failed com reason, nunca preso em running ---
    def test_ca21_providers_down_job_fails(self):
        fail("openai", "error_500")
        fail("anthropic", "error_500")
        state, out, secs = job({"start": "2026-08-01", "end": "2026-08-31"})
        self.assertEqual(state, "failed")
        self.assertTrue(out["reason"])
        self.assertLessEqual(secs, 60)

    # --- CA-22: timeout no primário da F1 ---
    def test_ca22_f1_timeout_primary(self):
        fail("openai", "timeout")
        status, out, secs = self.f1()
        self.assertEqual((status, out["category"]), (200, "delivery"))
        self.assertLessEqual(secs, 15)

    # --- CA-24: erro no meio do stream vira evento, sem 504 ---
    def test_ca24_midstream_error_event(self):
        fail("anthropic", "midstream_error")
        status, ctype, events, _ = stream("/tickets/reply-suggestion", TICKET)
        self.assertEqual(status, 200)
        self.assertTrue(ctype.startswith("text/event-stream"), ctype)
        self.assertTrue(chunks(events))
        _, event, data = events[-1]
        self.assertEqual(event, "error")
        self.assertEqual(data["ticket_id"], "TK-00042")
        self.assertTrue(data["message"])
        self.assertNotIn(GPT, [m for m, _ in calls()])  # sem fallback mid-stream

    # --- timeout do provider: a F2 nunca fica 25 s sem enviar nada (a borda corta o silêncio aos 30 s,
    # não o tempo total); F3 sempre termina em <= 60 s ---
    def test_f2_anthropic_timeout_falls_back(self):
        fail("anthropic", "timeout")
        status, _, events, _ = stream("/tickets/reply-suggestion", TICKET)
        self.assertEqual((status, events[-1][1]), (200, "end"))
        self.assertTrue(chunks(events))
        self.assertLess(silence(events), 25)  # medido: 11,4 s até o 1º trecho
        self.assertIn((GPT, 200), calls())

    def test_f2_both_timeout_is_error_event(self):
        fail("anthropic", "timeout")
        fail("openai", "timeout")
        status, _, events, total = stream("/tickets/reply-suggestion", TICKET)
        self.assertEqual(status, 200)
        self.assertLess(total, 29)  # STREAM_TIMEOUT: erro como evento antes do corte do nginx
        self.assertEqual(events[-1][1], "error")
        self.assertEqual(events[-1][2]["ticket_id"], "TK-00042")

    def test_f3_anthropic_timeout_same_result(self):
        _, normal, _ = job(DAY)
        http("POST", ADMIN + "/admin/reset")
        fail("anthropic", "timeout")
        state, out, secs = job(DAY)
        self.assertEqual(state, "done")  # 14+1+14 s no topics + fallback cabem nos 45 s do cliente
        self.assertEqual(out, normal)
        self.assertLessEqual(secs, 60)

    def test_f3_both_timeout_fails_explicitly(self):
        fail("anthropic", "timeout")
        fail("openai", "timeout")
        state, out, secs = job(DAY)
        self.assertEqual(state, "failed")
        self.assertTrue(out["reason"])
        self.assertLessEqual(secs, 60)


if __name__ == "__main__":
    unittest.main()
