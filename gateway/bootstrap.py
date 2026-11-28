"""Cria as chaves virtuais (app, budget, rpm) no gateway. Idempotente; espera o gateway ate 60 s."""
import json
import os
import time
import urllib.error
import urllib.request

BASE = "http://gateway:4000"
MASTER = os.environ["LITELLM_MASTER_KEY"]
MODELS = ["classify", "suggest", "extract", "topics"]
# chave -> parametros extras (ADR 0005). App: teto mensal da politica corporativa (US$ 50 a cada 30 dias).
# budget/rpm: limites minusculos, so para o roteiro de governanca demonstrar as duas recusas.
KEYS = {
    os.environ["GATEWAY_APP_KEY"]: {"max_budget": 50, "budget_duration": "30d"},
    os.environ["GATEWAY_BUDGET_KEY"]: {"max_budget": 0.0001},
    os.environ["GATEWAY_RPM_KEY"]: {"rpm_limit": 1},
}


def call(path, body=None):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {MASTER}", "Content-Type": "application/json"},
    )
    return urllib.request.urlopen(req, timeout=10)


def exists(key):
    try:
        call(f"/key/info?key={key}")
        return True
    except urllib.error.HTTPError as e:
        if e.code in (404, 400):
            return False
        raise


deadline = time.time() + 60
while True:
    try:
        for key, extra in KEYS.items():
            if exists(key):
                print("chave ja existe", key[:10])
            else:
                call("/key/generate", {"key": key, "models": MODELS, **extra})
                print("chave criada", key[:10])
        break
    except Exception as e:
        fatal = isinstance(e, urllib.error.HTTPError) and e.code < 500
        if fatal or time.time() > deadline:
            raise SystemExit(f"bootstrap falhou: {e} {getattr(e, 'read', lambda: b'')()[:300]}")
        time.sleep(2)
