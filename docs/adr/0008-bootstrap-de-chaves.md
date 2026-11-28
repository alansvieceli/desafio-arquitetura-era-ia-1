# 0008. Criar as chaves virtuais com o serviço one-shot `gateway-init`

- Status: aceita
- Data: 2026-11-28
- Nível: software

## Contexto

O ambiente deve subir com um comando, sem passo manual, e as chaves virtuais (ADR 0005) só podem ser criadas por chamada à API do gateway já no ar, com a master key. As chaves têm valor fixo conhecido pelo `.env.example`, para que o roteiro e os testes as usem. Cada serviço extra do compose precisa de ADR que o justifique.

## Opções consideradas

1. Criar as chaves à mão com `curl` depois da subida.
2. Entrypoint customizado no `gateway`.
3. Serviço one-shot `gateway-init`, idempotente.
4. A app usar a master key.

## Decisão

Opção 3. `gateway-init` usa a mesma imagem do LiteLLM e executa `python /gateway/bootstrap.py` (só `urllib`, sem `.sh` sujeito a CRLF), com `restart: "no"` e `depends_on: gateway: service_healthy`. Para cada uma das 3 chaves, consulta `GET /key/info` e, se ausente, cria com `POST /key/generate` e `key` fixa; reexecutar não duplica. Espera o gateway por até 60 s e falha rápido em erro 4xx diferente de 404 e 400 para não mascarar configuração errada. O `app` depende de `gateway-init: service_completed_successfully`, o que também faz `docker compose up -d --build --wait` devolver 0 com um serviço one-shot. A opção 4 foi rejeitada porque violaria a governança do ADR 0005; a opção 2 acopla a criação ao processo do gateway.

## Consequências

Melhor: ambiente reproduzível, sem passo manual. Pior: um container que sai (status `exited 0`) no `docker compose ps`; o banco zerado exige nova execução do init (acontece em todo `up`). Vigiar: uma chave nova entra em `KEYS` de `bootstrap.py` e em `.env.example`.

## Evidência

- `docker compose config --services` lista `gateway-init`.
- `docker compose ps -a` mostra `gateway-init` com `Exited (0)`.
- `docker compose restart gateway-init` termina com código 0 e o log `chave ja existe` para cada chave.
