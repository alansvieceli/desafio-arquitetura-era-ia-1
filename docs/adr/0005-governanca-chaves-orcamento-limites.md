# 0005. Política de uso de IA: providers aceitos, acesso só pelo gateway e teto mensal por aplicação

- Status: aceita
- Data: 2026-11-28
- Nível: corporativa

## Contexto

Na v1 as chaves reais dos providers estavam na app e qualquer chamada saía sem teto de gasto ou de taxa: quem paga a conta não tinha como limitar nem atribuir o consumo (a Dor 1 do README mostra 34 chamadas pagas, cerca de US$ 0,85, por um relatório que ninguém recebeu). Esta decisão é da organização, não de um time: vale para qualquer aplicação que use IA, e quem participa dela é quem responde por contrato com fornecedor e por orçamento.

O LiteLLM só calcula custo se cada deployment tiver preço por token: sem eles o gasto é 0 e nenhum orçamento estoura. Custo de uma F1 normal: 19 x 2,5e-6 + 11 x 1e-5 = US$ 0,0001575 (preços do provider; o roteiro de governança usa um texto mais curto, sem "urgente", e gasta US$ 0,0001375). Um relatório do mês custa cerca de US$ 0,85.

## Opções consideradas

1. Cada time contrata e guarda as chaves do provider que preferir (a v1).
2. Acesso só pelo gateway, com uma chave virtual única e sem teto (ou a master key).
3. Acesso só pelo gateway, uma chave virtual por aplicação com teto mensal de gasto, e limite de taxa onde o uso justificar.

## Decisão

Opção 3. A política:

1. **Providers aceitos**: só os contratados pela empresa, hoje `openai` e `anthropic` (aqui, os dois do provider simulado). Incluir outro é mudança desta política, não de configuração de um time.
2. **Acesso só pelo gateway self-hosted**: as chaves dos providers existem apenas no serviço `gateway`. Nenhuma aplicação as recebe.
3. **Uma chave virtual por aplicação, com teto mensal de gasto**: o helpdesk tem US$ 50 a cada 30 dias. Estourou, o gateway recusa com `429` antes de chamar o provider, e aumentar o teto é decisão de quem responde pelo orçamento.
4. **Limite de taxa por chave quando o uso justificar**: o helpdesk não tem, porque a F3 dispara 34 chamadas em paralelo por relatório e um limite por minuto a estrangularia; o teto mensal já limita o gasto.

Implementação, por `gateway/bootstrap.py` (ADR 0008) a partir de `.env`:

| Chave | Limite | Uso |
|---|---|---|
| `GATEWAY_APP_KEY` | `max_budget` 50, `budget_duration` 30d | a chave do helpdesk, única que a app recebe (`GATEWAY_API_KEY`) |
| `GATEWAY_BUDGET_KEY` | `max_budget` 0,0001 | demonstra a recusa por orçamento em uma chamada (o teto real levaria milhares) |
| `GATEWAY_RPM_KEY` | `rpm_limit` 1 | demonstra a recusa por limite de taxa |

Todas as chaves virtuais têm 16 caracteres ou mais (o LiteLLM recusa menos) e só listam as 4 capacidades. A master key fica fora da app. Os preços por token (tabela do provider) estão em cada deployment de `gateway/config.yaml`. As duas chaves de demonstração usam o mesmo mecanismo do teto do helpdesk, com valores minúsculos para que a recusa apareça em segundos: o orçamento de 0,0001 é menor que o custo de uma F1 (0,0001575), então a segunda chamada é recusada. O teto de US$ 50 cobre cerca de 58 relatórios do mês ou 300 mil classificações.

Limitações declaradas:

- A contabilização do gasto é assíncrona: o `spend` da chave sobe depois de cerca de 2 a 8 s (medidas: 4,2 a 4,7 s, 2 s e 5 s; já visto até 12 s). Chamadas dentro dessa janela ainda passam.
- O teto mensal do helpdesk não é demonstrado estourando (custaria 58 relatórios); o que se demonstra é que ele está aplicado (`key/info` da chave) e que o mesmo mecanismo recusa (chave de orçamento).
- O `gateway-init` não altera chave que já existe: mudar o teto exige recriar o banco (`docker compose down -v`) ou chamar `key/update`.
- O roteiro de orçamento roda uma vez por banco, porque o gasto persiste em `gateway-db`; repetir exige `docker compose down -v`.

## Consequências

Melhor: nenhuma chave de provider fora do gateway (o `compose.yaml` dá ao `app` só `GATEWAY_URL` e `GATEWAY_API_KEY`, e ao `gateway-init` só a master key e as três chaves virtuais), consumo auditável e limitado por aplicação. Se o teto estourar, as quatro features passam a responder `503` (F1, F4), `event: error` (F2) e `failed` (F3) até o período virar ou o teto subir: é o comportamento desejado pela política, e o preço dela. Pior: o orçamento é aplicado com atraso e o preço está duplicado por deployment. Vigiar: se um preço mudar no provider, atualizar `config.yaml`.

## Evidência

- `sh gateway/roteiro-governanca.sh` (depois de `docker compose down -v && docker compose up -d --build --wait`): chave budget 200 e depois 429 `budget_exceeded` com `/admin/calls` 0 para 1; chave rpm 200 e depois 429, `/admin/calls` 0 para 1; `key/info` da chave budget com `spend` 0.0001375; 10 F1 pela borda com a chave do app, 10 x 200.
- `curl -s 'localhost:4000/key/info?key=sk-gw-app-00000001' -H 'Authorization: Bearer sk-gw-master-0001'` mostra `"max_budget":50.0` e `"budget_duration":"30d"`.
- `docker compose config` mostra `FAKE_OPENAI_KEY` e `FAKE_ANTHROPIC_KEY` só nos serviços `gateway` e `provider-fake` (este é o próprio provider simulado).
- `awk` das chaves do `.env.example` com menos de 16 caracteres não retorna nada.
- `grep -rn "FAKE_" app/` não retorna nada (a app não recebe chaves de provider).
