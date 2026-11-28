"""Cria a chave virtual do app no gateway. Idempotente; espera o gateway ate 60 s."""
import json
import os
import time
import urllib.error
import urllib.request

BASE = "http://gateway:4000"
MASTER = os.environ["LITELLM_MASTER_KEY"]
APP_KEY = os.environ["GATEWAY_APP_KEY"]
MODELS = ["classify", "suggest", "extract", "topics"]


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
        if exists(APP_KEY):
            print("chave ja existe")
        else:
            call("/key/generate", {"key": APP_KEY, "models": MODELS})
            print("chave criada")
        break
    except Exception as e:
        fatal = isinstance(e, urllib.error.HTTPError) and e.code < 500
        if fatal or time.time() > deadline:
            raise SystemExit(f"bootstrap falhou: {e} {getattr(e, 'read', lambda: b'')()[:300]}")
        time.sleep(2)
