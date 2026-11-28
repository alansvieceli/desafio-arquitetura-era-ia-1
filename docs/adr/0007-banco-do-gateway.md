# 0007. Adicionar `gateway-db` (Postgres) para o estado do gateway

- Status: aceita
- Data: 2026-11-28
- Nível: solução

## Contexto

O enunciado exige chaves virtuais, orçamento por chave e limite de taxa no gateway. No LiteLLM, chaves virtuais e o gasto acumulado por chave só existem com um banco (`general_settings.database_url`). Cada serviço do compose além de `provider-fake`, `edge`, `app` e `gateway` precisa de um ADR que o justifique a partir de um requisito.

## Opções consideradas

1. Sem banco: só a master key, sem chaves virtuais nem orçamento.
2. SQLite.
3. `postgres:16-alpine` como serviço `gateway-db`.

## Decisão

Opção 3. O requisito de chaves, orçamento e limite (ADR 0005) não se cumpre sem banco, e o LiteLLM não usa SQLite para esse estado. `gateway-db` usa `postgres:16-alpine` com `pg_isready` no healthcheck; o `gateway` só sobe depois dele saudável (`depends_on: condition: service_healthy`). Sem volume nomeado, então `docker compose down -v` zera chaves e gasto, e o `gateway-init` as recria (ADR 0008). Credenciais `litellm/litellm` são de laboratório e não têm porta publicada.

## Consequências

Melhor: orçamento e chaves funcionam e o gasto sobrevive ao restart do gateway. Pior: um serviço a mais; o gasto da chave budget persiste enquanto o banco existir, por isso o roteiro de governança roda uma vez por banco. Vigiar: a contabilização do gasto no banco é assíncrona (cerca de 2 a 8 s, ADR 0005).

## Evidência

- `docker compose config --services` lista `gateway-db`.
- `docker compose ps` mostra `gateway-db` saudável antes do `gateway`.
- `curl -s 'localhost:4000/key/info?key=sk-gw-budget-00000001' -H 'Authorization: Bearer sk-gw-master-0001'` devolve a chave e o `spend`, lidos do banco.
