# 0001. Colocar um AI Gateway LiteLLM self-hosted entre a app e os providers

- Status: aceita
- Data: 2026-11-28
- Nível: solução

## Contexto

Na v1 a app chamava `openai` e `anthropic` direto, com os SDKs nos padrões: timeout de leitura 600 s e 2 retries (medido em `docker compose exec app`: `Timeout(connect=5.0, read=600, ...) 2` nos dois SDKs). Modelo físico, chave e retry estavam em `config.py`/`llm.py`; trocar um modelo exigia editar código e rebuild (Dor 4 do README). O enunciado exige um gateway self-hosted (SaaS não vale) com chaves virtuais, orçamento, limite, retry, timeout e fallback, e permite que cada mecanismo more no gateway ou na app, desde que o ADR diga onde.

## Opções consideradas

1. LiteLLM Proxy `ghcr.io/berriai/litellm:v1.102.1` (versão que o provider simulado documenta).
2. Outro gateway self-hosted (Portkey, Kong AI).
3. Gateway próprio em FastAPI.

## Decisão

Opção 1, serviço `gateway` no compose, com a config montada por volume (`gateway/config.yaml`): trocar modelo = editar o arquivo e `docker compose restart gateway`, sem rebuild. A app fala só com `http://gateway:4000/v1` pelo SDK `openai` (`max_retries=0`), via `gateway_client.py`, único componente que importa SDK (ADR 0006). O gateway fica entre a app e o provider simulado; a borda e o provider não mudam. Gateway próprio seria código sem requisito que o peça.

Onde mora cada mecanismo:

| Mecanismo | Onde | Arquivo |
|---|---|---|
| Mapeamento capacidade para modelo físico | gateway | `gateway/config.yaml` `model_list` (ADR 0002) |
| Retry, timeout por tentativa, fallback técnico e com modelo fraco | gateway | `router_settings`, `timeout`/`stream_timeout` (ADR 0004) |
| Chaves virtuais, orçamento, limite, preço | gateway | `gateway/bootstrap.py`, `input/output_cost_per_token` (ADR 0005) |
| Prazo total do cliente (14 s F1/F4, 25 s F2, 45 s F3, job 50 s), `503`, `event: error`, 202 e jobs | app | `gateway_client.py`, `main.py`, `report.py` (ADR 0003) |

Limitações encontradas no LiteLLM (e como a app as trata):

- `num_retries` vale também para timeout: um destino em timeout custa 2 tentativas. Aceito; entra na conta do ADR 0004.
- Erro no meio de um stream chega como `data: {"error": ...}` com HTTP 200 e não aciona fallback. A app detecta (o SDK levanta erro) e converte em `event: error` (ADR 0003, F2).
- O corpo de erro do gateway expõe nomes de grupos e fallbacks; a app nunca o repassa e devolve `{"detail": "Serviço de IA indisponível"}`.
- Com `disable_cooldowns: true` (grupos de 1 deployment) o gateway segue tentando o fallback depois que a app desistiu (ADR 0004).

## Consequências

Melhor: a app não conhece provider, chave de provider nem modelo físico; trocar modelo ou provider é configuração. Pior: mais dois serviços de infraestrutura (banco e init; ADR 0007 e 0008), um salto de rede a mais (F1 normal mediu 1,10 s pela borda, contra 1,08 s da conta pura do provider) e dependência do comportamento de uma versão específica do LiteLLM. Vigiar: a versão da imagem está fixada; atualizar exige repetir `tests/acceptance`.

## Evidência

- `grep -n "image: ghcr.io/berriai/litellm" compose.yaml` mostra `v1.102.1`.
- `grep -rlE "^\s*(import|from)\s+(openai|httpx|anthropic)" app/helpdesk` retorna só `gateway_client.py`.
- Toda chamada da app aparece em `curl -s 'localhost:8090/admin/calls?last=5'` com o modelo físico escolhido pelo gateway.
- `python3 -m unittest discover -s tests/acceptance -v` (20 testes; última execução registrada: 279 s).
