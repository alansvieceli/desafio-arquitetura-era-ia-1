# 0005. Governar o acesso aos providers por chaves virtuais, orçamento e limite no gateway

- Status: aceita
- Data: 2026-11-28
- Nível: corporativa

## Contexto

Na v1 as chaves reais dos providers estavam na app e qualquer chamada saía sem teto de gasto ou de taxa. A política da organização é que os providers só são alcançados por um gateway self-hosted, que toda chamada leve uma chave do gateway e que cada chave tenha orçamento e limite próprios. O LiteLLM só calcula custo se cada deployment tiver preço por token: sem eles o gasto é 0 e o orçamento nunca estoura. Custo de uma F1 normal: 19 x 2,5e-6 + 11 x 1e-5 = US$ 0,0001575 (preços do provider; o roteiro de governança usa um texto mais curto, sem "urgente", e gasta US$ 0,0001375).

## Opções consideradas

1. A app usa a master key do gateway.
2. Uma chave virtual só, com orçamento e limite.
3. Uma chave sem limites para a app e chaves separadas, com orçamento e com limite de taxa, para demonstrar a governança.

## Decisão

Opção 3, criadas por `gateway/bootstrap.py` (ADR 0008) a partir de `.env`:

| Chave | Limite | Uso |
|---|---|---|
| `GATEWAY_APP_KEY` | nenhum | única que a app recebe (`GATEWAY_API_KEY`) |
| `GATEWAY_BUDGET_KEY` | `max_budget` 0,0001 | demonstração de orçamento |
| `GATEWAY_RPM_KEY` | `rpm_limit` 1 | demonstração de limite de taxa |

Todas as chaves virtuais têm 16 caracteres ou mais (o LiteLLM recusa menos) e só listam as 4 capacidades. A master key fica fora da app. Os preços por token (tabela do provider) estão em cada deployment de `gateway/config.yaml`. Separar as chaves evita estrangular a F3, que faz 34 chamadas por relatório. O orçamento de 0,0001 é menor que o custo de uma F1 (0,0001575), então a segunda chamada é recusada.

Limitações declaradas:

- A contabilização do gasto é assíncrona: o `spend` da chave sobe depois de cerca de 2 a 8 s (medidas: 4,2 a 4,7 s, 2 s e 5 s; já visto até 12 s). Chamadas dentro dessa janela ainda passam.
- O roteiro de orçamento roda uma vez por banco, porque o gasto persiste em `gateway-db`; repetir exige `docker compose down -v`.

## Consequências

Melhor: nenhuma chave de provider fora do gateway (o `compose.yaml` dá ao `app` só `GATEWAY_URL` e `GATEWAY_API_KEY`), consumo auditável por chave. Pior: o orçamento é aplicado com atraso e o preço está duplicado por deployment. Vigiar: se um preço mudar no provider, atualizar `config.yaml`.

## Evidência

- `sh gateway/roteiro-governanca.sh` (depois de `docker compose down -v && docker compose up -d --build --wait`): chave budget 200 e depois 429 `budget_exceeded` com `/admin/calls` 0 para 1; chave rpm 200 e depois 429, `/admin/calls` 0 para 1; `key/info` da chave budget com `spend` 0.0001375; 10 F1 pela borda com a chave do app, 10 x 200.
- `awk` das chaves do `.env.example` com menos de 16 caracteres não retorna nada.
- `grep -rn "FAKE_" app/` não retorna nada (a app não recebe chaves de provider).
