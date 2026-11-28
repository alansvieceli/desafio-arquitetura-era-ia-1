# 0004. Resiliência no gateway: retry, timeout, fallback técnico e modelo fraco por feature

- Status: aceita
- Data: 2026-11-28
- Nível: solução

## Contexto

Na v1 os SDKs valiam o padrão: read timeout de 600 s e 2 retries. Com `timeout` no provider a v1 gastaria cerca de 900 s por chamada (3 x 300 s) contra os 30 s da borda; com `error_500` fazia 3 chamadas em 1,3 a 1,4 s e devolvia 500 (README, Dor 3).

Antes de decidir onde aceitar um modelo fraco, as tarefas foram chamadas nos dois tamanhos (script da seção Evidência, contra o provider em `localhost:8090`, nos tickets de `data/tickets.jsonl`):

| Tarefa | Saída large x mini observada |
|---|---|
| classify | 0 divergências em 5.000 tickets |
| suggest | mini mais curto (1.066 contra 2.424 caracteres no ticket TK-00042) |
| topics | idêntica nos 34 lotes de 150 tickets |
| extract | em 100 tickets, 17 `order_number` e 18 `product` diferentes; em 5.000, 717 (14,3 %) `order_number` diferentes e 953 `product` diferentes (o mini sempre devolve `product` nulo). TK-00002: large `#605065`, mini `#530720` (número da nota fiscal) |

## Opções consideradas

1. Retry e timeout na app; fallback no gateway.
2. Tudo no gateway (uma camada só), a app apenas impõe um prazo total.
3. Fallback com `mini` em todas as features, ou em nenhuma.

## Decisão

Opção 2 e política de modelo fraco por feature. Em `gateway/config.yaml`: `max_retries: 0` em cada deployment, `router_settings.num_retries: 1` (2 tentativas por destino), `retry_after: 1`, `disable_cooldowns: true` (grupos de 1 deployment; cooldown viraria "sem deployment" em vez de erro real), e `fallbacks` primário, alternativa, fraco (ADR 0002). Timeout por tentativa: `classify` e `extract` 4 s; `suggest` `stream_timeout` 4 s; `topics` 14 s. O SDK da app tem `max_retries=0`, para que o retry não se multiplique em duas camadas.

O backoff é de no mínimo 1 s e respeita `Retry-After`: com `error_500` as tentativas ficaram espaçadas de 1,2 a 1,5 s e com `429` e `Retry-After: 2` o espaço foi de 2,55 s.

Tentativas medidas por nível (primário / alternativa / fraco): alternativa responde 2/1/0; alternativa também falha 2/2/1; tudo falha 2/2/2; `extract` 2/2 e então falha, sem nível fraco.

### F1 classify: aceita modelo fraco

`gpt-fake-large`, `claude-fake-large`, `gpt-fake-mini`. A saída do mini é idêntica à do large (0 divergências em 5.000 tickets), então uma resposta do fraco não tem custo de qualidade para o cliente que espera na tela. Medido com `error_500` nos dois large: 200 por `gpt-fake-mini` (2 + 2 + 1 chamadas). Teste `test_ca17_f1_weak_model`.

### F2 suggest: aceita modelo fraco

`claude-fake-large`, `gpt-fake-large`, `claude-fake-mini`. O mini devolve texto válido, porém mais curto (1.066 contra 2.424 caracteres), e o atendente revisa e edita antes de enviar; uma resposta mais curta é melhor que nenhuma. Teste `test_ca17_f2_weak_model`. O fallback técnico só ocorre antes do primeiro trecho (ADR 0003).

### F3 topics: aceita modelo fraco

`claude-fake-large`, `gpt-fake-large`, `claude-fake-mini`. Saída idêntica nos 34 lotes; sem custo de qualidade. Teste `test_ca17_f3_weak_model`.

### F4 extract: não aceita modelo fraco, falha explícita

`gpt-fake-large`, `claude-fake-large`, nada depois. O mini erra o `order_number` em 14,3 % dos tickets (pega o número da nota fiscal, que tem o formato válido e passa na validação da app) e nunca devolve `product`; o resultado alimenta uma automação sem revisão humana, onde um campo errado gera troca errada. Sem nenhum large disponível a app responde `503 {"detail": "Serviço de IA indisponível"}`. Medido: 4 chamadas ao provider (2 + 2), nenhuma ao mini. Teste `test_ca17_f4_no_weak_model_is_503`.

### Limitações declaradas

- Pior caso F1/F4 com os dois providers em timeout: o gateway leva cerca de 18 s (2 x 4 s + 1 s + 2 x 4 s + 1 s) e a app desiste em 14 s com `503` (14,04 s medidos); o gateway segue tentando e as chamadas ficam no provider depois da desistência.
- `num_retries` também vale para timeout: um primário em timeout custa 2 tentativas (medido: 200 em 11,8 s e em 12,09 s com só o primário em timeout).
- Timeouts de `topics` revisados: 14 s por destino (maior lote normal 9,9 s), 45 s no cliente, job 50 s.
- Erro no meio do stream (F2) não faz fallback e termina em `event: error` com HTTP 200 (ADR 0003).

## Consequências

Melhor: um único lugar define tentativas e prazos, e a conta é rastreável. Conta: 2 x 4 s + 1 s + 1,08 s dá cerca de 10,1 s; medido: 11,8 a 12,3 s (F1 com o primário em timeout), diferença de cerca de 2 s não investigada (overhead do LiteLLM). Contra o critério do enunciado (resposta ou erro explícito em até 15 s) e o teto de 14 s da app, a margem real é de cerca de 2,7 s, não de 5 s. O pior caso de cerca de 18 s é conta, nunca medido; só os 14,04 s da app foram. Pior: o timeout de 4 s é apertado para a F1 se o provider ficar lento sem falhar (cai no alternativo); o gateway continua gastando depois que a app desiste. Vigiar: qualquer mudança em `timeout` deve respeitar a ordem gateway por destino, cliente (14, 25, 45 s), job 50 s, borda 30 s.

## Evidência

- `grep -nE "num_retries|retry_after|disable_cooldowns|fallbacks" gateway/config.yaml`.
- `curl -s -X POST localhost:8090/admin/reset`, injetar `error_500` no provider (ver `provider-fake/README.md`), chamar F1 pela borda e ler `curl -s 'localhost:8090/admin/calls?last=10'`: 2 chamadas ao primário com intervalo de 1 s ou mais e a resposta do alternativo.
- `python3 -m unittest tests.acceptance.test_acceptance -v` (`test_ca16_*`, `test_ca17_*`, `test_ca22_f1_timeout_primary`, `test_f2_*`, `test_f3_*`).
- Large contra mini (tabela do Contexto): com a stack no ar, salvar o script abaixo como `cmp.py` na raiz do repositório e rodar `python3 cmp.py classify 5000`, `python3 cmp.py extract 100`, `python3 cmp.py extract 5000`, `python3 cmp.py suggest 0` e `python3 cmp.py topics 0` (chama o provider direto, 40 threads; o de 5.000 leva cerca de 3 min). Saídas desta execução (2026-11-28): `divergentes: 0 de 5000`; `order_number diferentes: 717 de 5000` e `product diferentes: 953 de 5000`; em 100 tickets 17 e 18; `caracteres large/mini: 2424 1066`; `lotes identicos: 34 de 34`. Terminar com `curl -s -X POST localhost:8090/admin/reset`.

```python
import json, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
task, n = sys.argv[1], int(sys.argv[2])  # classify|extract (n tickets), suggest|topics (n ignorado)
def post(url, headers, body):
    r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    return json.load(urllib.request.urlopen(r, timeout=120))
def call(model, content):
    if model.startswith("gpt"):
        b = {"model": model, "messages": [{"role": "user", "content": content}]}
        return post("http://localhost:8090/openai/v1/chat/completions", {"Authorization": "Bearer sk-fake-openai-0001"}, b)["choices"][0]["message"]["content"]
    b = {"model": model, "max_tokens": 4000, "messages": [{"role": "user", "content": content}]}
    return post("http://localhost:8090/anthropic/v1/messages", {"x-api-key": "sk-ant-fake-0001", "anthropic-version": "2023-06-01"}, b)["content"][0]["text"]
tk = [json.loads(l) for l in open("data/tickets.jsonl")]
if task in ("classify", "extract"):
    def par(t): return [call(m, f"TASK: {task}\n{t['text']}") for m in ("gpt-fake-large", "gpt-fake-mini")]
    with ThreadPoolExecutor(40) as ex: out = list(ex.map(par, tk[:n]))
    if task == "classify": print("divergentes:", sum(a != b for a, b in out), "de", n)
    else:
        A = [json.loads(a) for a, _ in out]; B = [json.loads(b) for _, b in out]
        for k in ("order_number", "product"): print(k, "diferentes:", sum(a[k] != b[k] for a, b in zip(A, B)), "de", n)
        print("TK-00002:", A[1], B[1])
elif task == "suggest":
    t = "TASK: suggest\nMeu pedido #481516 não chegou e já passou do prazo, urgente"
    print("caracteres large/mini:", len(call("claude-fake-large", t)), len(call("claude-fake-mini", t)))
else:
    lots = ["TASK: topics\n" + "\n".join(f"[{x['id']}] {x['text']}" for x in tk[i:i + 150]) for i in range(0, len(tk), 150)]
    with ThreadPoolExecutor(34) as ex:
        L = list(ex.map(lambda c: call("claude-fake-large", c), lots)); M = list(ex.map(lambda c: call("claude-fake-mini", c), lots))
    print("lotes identicos:", sum(json.loads(x) == json.loads(y) for x, y in zip(L, M)), "de", len(lots))
```
