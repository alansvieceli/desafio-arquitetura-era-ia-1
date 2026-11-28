# Helpdesk com IA: da integração frágil à arquitetura resiliente

Enunciado original: [devfullcycle/desafio-arquitetura-era-ia-1](https://github.com/devfullcycle/desafio-arquitetura-era-ia-1) (README do repositório base).

## Visão geral

Um helpdesk com quatro features de IA (F1 classificar ticket, F2 sugerir resposta, F3 relatório mensal de temas, F4 extrair dados do pedido) que, na v1, chamava os providers direto e quebrava de quatro jeitos (ver [Diagnóstico da v1](#diagnóstico-da-v1)). Este repositório leva a v1 à `main` em três marcos: `v1-coupled` (a v1 intacta, com a suíte de caracterização), `v2-decoupled` (refatoração sem mudar comportamento: a app fala só com um gateway, por um único componente, `app/helpdesk/gateway_client.py`) e `main` (resiliência, governança e um modo de execução por feature). Na `main` a app não conhece provider, chave de provider nem modelo físico: pede uma de quatro capacidades (`classify`, `suggest`, `extract`, `topics`) com uma chave virtual do gateway LiteLLM, onde moram retry, timeout por tentativa, fallback, preço, orçamento e limite ([ADR 0001](docs/adr/0001-gateway-litellm-self-hosted.md)).

```
cliente -> edge (nginx, :8000, proxy_read_timeout 30s) -> app (FastAPI) -> gateway (LiteLLM, :4000) -> provider-fake (:8090)
                                                                              |-- gateway-db (Postgres: chaves e gasto)
                                                         gateway-init (one-shot: cria as chaves virtuais)
```

Quando um provider cai, o gateway tenta de novo uma vez e passa para o modelo equivalente do outro provider, sem a app perceber: F1 e F4 respondem `200`, a F2 conclui o stream e o job da F3 termina. Sem nenhum modelo `large` (os dois respondendo erro), F1, F2 e F3 respondem pelo modelo fraco e a F4, que alimenta uma automação sem revisão humana, falha com `503` explícito. Se os `large` travam em vez de falhar (`timeout` ou `slow`), o prazo da app pode acabar antes de a cadeia chegar ao modelo fraco: F1 e F4 devolvem `503` em 14 s, a F2 termina com `event: error` e o job da F3 vira `failed` com motivo. Nenhum cenário devolve `504`. Os casos e as medidas estão na [Tabela de fallback](#tabela-de-fallback).

## Diagnóstico da v1

Medições feitas na v1 (commit `a1aedd7`), pela borda `http://localhost:8000`, com `POST http://localhost:8090/admin/reset` antes de cada uma. O `/admin/calls` do provider é a fonte da contagem de chamadas. Os comandos desta seção reproduzem a v1 e não valem na `main`.

### Dor 1: relatório do mês estoura a borda (504) e continua gastando

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -o /dev/null -w '%{http_code} %{time_total}\n' \
  -X POST localhost:8000/reports/topics \
  -H 'Content-Type: application/json' \
  -d '{"start":"2026-08-01","end":"2026-08-31"}'
curl -s 'localhost:8090/admin/calls?last=100'   # contar task=topics
```

Observado:

| Momento | Resultado |
|---|---|
| resposta da borda | `504 30.1` (corpo HTML do nginx) |
| `task=topics` em `/admin/calls` aos 31 s | 4 |
| aos 120 s | 13 |
| aos 360 s | 34 (todas `status 200`, `claude-fake-large`, ~9 s cada) |

O cliente recebe `504` aos 30 s, mas a aplicação segue processando os 34 lotes sozinha depois que a borda desistiu: as 34 chamadas são pagas (≈ US$ 0,85 pelos preços do provider) e o resultado é descartado.

Causa:
- `app/helpdesk/report.py:15-18`: os lotes de 150 tickets são processados um depois do outro (34 lotes x ~9 s ≈ 5 min).
- `app/helpdesk/main.py:30-32`: a rota `def` síncrona prende a requisição até o fim; não existe resposta parcial nem job.
- `edge/nginx.conf:21`: `proxy_read_timeout 30s` (a borda não pode ser alterada).

### Dor 2: sugestão de resposta parada por ~16 s

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -o /dev/null -w '%{http_code} starttransfer=%{time_starttransfer} total=%{time_total}\n' \
  -X POST localhost:8000/tickets/reply-suggestion \
  -H 'Content-Type: application/json' \
  -d '{"ticket_id":"TK-00042","text":"Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
curl -s 'localhost:8090/admin/calls?last=1'
```

Observado: `200 starttransfer=15.975 total=15.975`. O atendente não vê nada por quase 16 s e depois recebe o texto inteiro de uma vez. `/admin/calls`: `claude-fake-large`, `task=suggest`, `stream=false`, `output_tokens=606`, `duration_ms=15952`.

Causa:
- `app/helpdesk/suggestion.py:5-7` espera a resposta completa.
- `app/helpdesk/llm.py:20-26` chama `messages.create` sem `stream`, então nenhum trecho chega antes do fim da geração.

### Dor 3: provider fora do ar ou travado derruba a feature

Mesmo ticket (`TK-00042`) nos três cenários. O `curl` e o corpo são os mesmos; só muda a falha injetada no provider.

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' \
  -d '{"provider":"openai","mode":"error_500"}'
for r in classification extraction; do
  curl -s -w ' %{http_code} %{time_total}\n' -X POST localhost:8000/tickets/$r \
    -H 'Content-Type: application/json' \
    -d '{"ticket_id":"TK-00042","text":"Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
done
curl -s 'localhost:8090/admin/calls?last=10'   # contar chamadas por requisição
```

Observado com `error_500` no `openai`:

| Feature | Resposta da borda | Chamadas no provider |
|---|---|---|
| F1 `classification` | `500 Internal Server Error` em 1,4 s | 3 (`gpt-fake-large`, status 500, `task=classify`) |
| F4 `extraction` | `500 Internal Server Error` em 1,3 s | 3 (`gpt-fake-large`, status 500, `task=extract`) |

Uma requisição do usuário vira 3 chamadas ao provider (a 1ª e mais 2 retentativas do SDK, espaçadas de ~0,4 a 0,8 s) e termina em `500` sem corpo útil. Não há fallback para o outro provider, que está saudável.

Agora com `timeout` (o provider aceita a conexão e nunca responde):

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' \
  -d '{"provider":"openai","mode":"timeout"}'
curl -s -o /dev/null -w 'F1 %{http_code} %{time_total}\n' -X POST localhost:8000/tickets/classification \
  -H 'Content-Type: application/json' \
  -d '{"ticket_id":"TK-00042","text":"Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
curl -s 'localhost:8090/admin/calls?last=10'
curl -s -X POST localhost:8090/admin/reset   # volta ao normal
```

Observado: F1 `504 30.0` (a borda desiste aos 30 s). `/admin/calls` mostra 1 chamada `gpt-fake-large`, `task=classify`, `status 504`, `duration_ms=null`: ela continua pendurada, sem término. Com `anthropic` saudável, F2 (`200` em 15,97 s) e F3 de 1 dia (`200` em 9,86 s), disparadas durante a falha, seguiram normais: a falha é por provider, e a v1 não troca de provider.

Causa:
- `app/helpdesk/llm.py:8-9`: os clientes são criados sem `timeout` nem `max_retries`. Valem os defaults dos SDKs (medidos no container: leitura de 600 s e 2 retentativas), muito acima dos 30 s da borda.
- `app/helpdesk/classification.py:11` e `app/helpdesk/extraction.py:12`: cada feature chama `llm.call_openai` com um único modelo fixo, sem alternativa.

### Dor 4: trocar de modelo exige editar código e reconstruir a imagem

Teste feito e desfeito: `config.py:10` (`CLASSIFICATION_MODEL`) trocado de `gpt-fake-large` para `gpt-fake-mini`, com F1 chamada em seguida e o modelo lido em `/admin/calls`.

```bash
sed -i '10s/gpt-fake-large/gpt-fake-mini/' app/helpdesk/config.py
docker compose restart app
curl -s -X POST localhost:8000/tickets/classification -H 'Content-Type: application/json' \
  -d '{"ticket_id":"TK-00042","text":"Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
curl -s 'localhost:8090/admin/calls?last=1'        # qual modelo?
docker compose up -d --build app
# repetir o curl de F1 e o /admin/calls
```

Observado:

| Passo | Modelo em `/admin/calls?last=1` |
|---|---|
| após editar `config.py` e `docker compose restart app` | `gpt-fake-large` (a imagem antiga segue em uso) |
| após `docker compose up -d --build app` | `gpt-fake-mini` |

Depois a edição foi desfeita (`git checkout -- app/`) e a imagem reconstruída; `git diff --stat a1aedd7 -- app/` fica vazio.

Causa:
- `app/helpdesk/config.py:10-13`: o modelo de cada feature é uma constante no código, sem variável de ambiente nem configuração em runtime.
- `app/Dockerfile:6`: `COPY helpdesk ./helpdesk` grava o código na imagem; só `--build` a atualiza. Trocar de modelo vira mudança de código, build e deploy.

## Como rodar

Requisitos (Linux, macOS ou WSL): Git, Docker com Compose v2.20 ou mais novo, `curl` e Python 3.10 ou mais novo. Os scripts do repositório usam só a biblioteca padrão (sem `pip`). As portas `8000` (borda), `4000` (gateway) e `8090` (provider simulado) precisam estar livres.

Subir tudo (não há passo manual: o `gateway-init` cria as chaves virtuais e o `app` só sobe depois dele):

```bash
git clone https://github.com/alansvieceli/desafio-arquitetura-era-ia-1.git && cd desafio-arquitetura-era-ia-1
cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health     # {"status":"ok"}
```

O `.env.example` só tem chaves do provider simulado e do gateway de laboratório (nada de segredo real). Derrubar com `docker compose down -v` (o `-v` zera o banco do gateway; ver [Roteiro de governança](#roteiro-de-governança)).

### Suítes de testes

As duas dependem da stack no ar e do provider em `localhost:8090`: cada teste faz `POST localhost:8090/admin/reset` antes e depois, para que nenhuma falha injetada vaze. Sem a stack, tudo falha no `setUp`.

```bash
python3 -m unittest discover -s tests/characterization -v   # 10 testes, cerca de 30 s
python3 -m unittest discover -s tests/acceptance -v         # 20 testes, cerca de 5 min (279 s medidos)
python3 -m unittest discover -s metrics -v                  # testes do script de métrica (sem stack)
```

- `tests/characterization` (nasceu na v1, antes da refatoração) fixa o contrato das quatro features com fixtures de `tests/characterization/expected`. Na `main` só `test_f2` (agora SSE) e `test_f3` (agora 202, status e resultado) foram adaptados; a saída das features é a mesma da v1.
- `tests/acceptance` injeta falhas no provider (`/admin/failures`) e observa pela borda e por `/admin/calls`: retry, fallback técnico, modelo fraco por feature, `503` explícito, nenhum `504`, primeiro trecho do stream, relatório do mês e `event: error`. Os testes `test_caNN_*` levam o número do critério de aceite do enunciado, contado na ordem em que os critérios aparecem (CA-16 a CA-24: os dois últimos do bloco "Gateway" e os sete de "Fluxos de chamada"); os demais (`test_f1_*`, `test_f2_*`, `test_f3_*`) cobrem cenários de `timeout` que os critérios não citam. Algumas asserções dependem de tempo real (`<= 15 s`, `<= 60 s`): em máquina lenta podem oscilar.

### Métrica de acoplamento

Detalhes e leitura na seção [Métrica](#métrica). Para medir a `main`:

```bash
python3 metrics/coupling.py app/helpdesk main
```

## Métrica

`metrics/coupling.py` (somente stdlib, `ast`) mede cada módulo `.py` de `app/helpdesk/` (exceto `__init__.py`) com a régua do enunciado: Ca (quem depende dele), Ce (de quem ele depende), `I = Ce/(Ce+Ca)`, `A` = classes abstratas (herança direta de `Protocol` ou `ABC`) / total de classes, `D = |A + I - 1|`, duas casas. Zona de dor: `A < 0,5`, `I < 0,5` e `D >= 0,5`. O script foi escrito depois da tag `v1-coupled` e é testado contra a v1 calculada à mão (`metrics/test_coupling.py`). Cada versão é medida a partir do código da própria tag, em um worktree, sem tocar o checkout atual:

```bash
git worktree add /tmp/v1 v1-coupled && python3 metrics/coupling.py /tmp/v1/app/helpdesk v1-coupled
git worktree add /tmp/v2 v2-decoupled && python3 metrics/coupling.py /tmp/v2/app/helpdesk v2-decoupled
git worktree remove /tmp/v1 && git worktree remove /tmp/v2 && git worktree prune
python3 metrics/coupling.py app/helpdesk main
```

Cada execução grava `metrics/results/<nome>.csv` e `<nome>.svg`. A saída é determinística: rodar de novo sobre o mesmo código não muda os arquivos (`git status --short metrics/` fica vazio).

Como ler o SVG: cada ponto é um componente com `I` no eixo horizontal e `A` no vertical (origem embaixo à esquerda); a diagonal tracejada é a sequência principal `A + I = 1` e a distância até ela é `D`. A zona de dor é o canto inferior esquerdo (estável e concreto, difícil de mudar sem quebrar quem depende).

| v1-coupled | v2-decoupled | main |
|---|---|---|
| ![v1-coupled](metrics/results/v1-coupled.svg) | ![v2-decoupled](metrics/results/v2-decoupled.svg) | ![main](metrics/results/main.svg) |

Componentes na zona de dor (CSVs em `metrics/results/`):

| Versão | Zona de dor | Leitura |
|---|---|---|
| `v1-coupled` | `config` (Ca 6, D 1,00), `schemas` (Ca 5, D 1,00), `llm` (Ca 4, I 0,20, D 0,80) | todas as features importavam o cliente concreto do provider e o `config` |
| `v2-decoupled` | só `schemas` | `llm` virou o port `LLM` (`ports.py`, Protocol, A 0,50) e `gateway_client.py` (Ca 1, só `main`) |
| `main` | só `schemas` | `ports` Ca 6, A 0,50, D 0,50 (fora da zona por A = 0,50); `gateway_client` Ca 1, Ce 1; features Ca 1, Ce 2, I 0,67; `main` Ca 0, Ce 7 |

Exceção declarada: `schemas` fica na zona de dor e não é alterado para sair dela. Só tem modelos pydantic do contrato HTTP das quatro features, sem lógica e sem dependências (Ce 0); é estável e concreto por natureza, e o contrato é fixo no enunciado. Nenhum outro componente é exceção (justificativa e interpretações do script no [ADR 0006](docs/adr/0006-leitura-da-metrica.md); plano da refatoração em [docs/refactoring-plan.md](docs/refactoring-plan.md)). Só `gateway_client.py` importa o SDK e só `main.py` o importa (`grep -rlE "^\s*(import|from)\s+(openai|httpx|anthropic)" app/helpdesk`).

## Tabela de capacidades

A app pede uma capacidade (`app/helpdesk/classification.py`, `suggestion.py`, `extraction.py`, `report.py`), nunca um modelo. O mapeamento para o modelo físico mora em `gateway/config.yaml` ([ADR 0002](docs/adr/0002-capacidades-logicas.md)). Todo o acesso ao gateway passa por um único componente, `app/helpdesk/gateway_client.py` (`GatewayClient`, SDK `openai` com `max_retries=0`), que implementa o port `LLM` de `app/helpdesk/ports.py`; as features recebem o `LLM` por parâmetro e `main.py` o instancia com `GATEWAY_URL` e `GATEWAY_API_KEY`, as únicas variáveis que a app recebe.

| Capacidade | Feature | Primário | Fallback técnico (outro provider) | Política de modelo fraco | Máximo de tentativas por destino (primário / fallback técnico / fraco) | Timeout por tentativa (gateway) |
|---|---|---|---|---|---|---|
| classify | F1 classificar | `gpt-fake-large` | `claude-fake-large` | aceita: `gpt-fake-mini` | 2 / 2 / 2 | 4 s |
| suggest | F2 sugerir resposta (SSE) | `claude-fake-large` | `gpt-fake-large` | aceita: `claude-fake-mini` | 2 / 2 / 2 | 4 s por leitura (`stream_timeout`) |
| extract | F4 extrair pedido | `gpt-fake-large` | `claude-fake-large` | não aceita (falha explícita) | 2 / 2 / não há | 4 s |
| topics | F3 relatório de temas | `claude-fake-large` | `gpt-fake-large` | aceita: `claude-fake-mini` | 2 / 2 / 2 | 14 s |

O máximo vem de `num_retries: 1` (a 1ª chamada e mais uma, espaçadas de 1 s ou mais, com `Retry-After` respeitado). Tentativas medidas em `/admin/calls` (ADR [0004](docs/adr/0004-resiliencia-e-fallback.md)), na ordem primário / alternativa / fraco:

| Cenário injetado | classify, suggest, topics | extract |
|---|---|---|
| primário falha, alternativa responde | 2 / 1 / 0 | 2 / 1 |
| primário e alternativa falham, fraco responde | 2 / 2 / 1 | não existe fraco: 2 / 2 e falha |
| os três falham | 2 / 2 / 2 e erro | 2 / 2 e erro |

Por que o modelo fraco só vale em três features: na comparação large contra mini sobre os dados do repositório o `classify` do mini não diverge em 5.000 tickets e o `topics` é idêntico nos 34 lotes; o `suggest` do mini é mais curto (1.066 contra 2.424 caracteres no mesmo ticket) e o atendente revisa; o `extract` do mini erra o número do pedido em 717 de 5.000 tickets (14,3 %) e nunca devolve `product`, e a saída alimenta uma automação sem revisão humana. O script que reproduz esses números está no [ADR 0004](docs/adr/0004-resiliencia-e-fallback.md#evidência).

Prazos, de dentro para fora: gateway por tentativa (4 s; 14 s em `topics`) < cliente da app (14 s em F1/F4; 25 s por leitura na F2; 45 s por lote da F3) < prazo do job da F3 (50 s) < os 60 s que o enunciado dá para o job chegar a `failed`. A borda corta a requisição que passa 30 s sem enviar nenhum byte, então ela só limita o que espera resposta dentro da requisição: F1/F4 (14 s) e o maior silêncio da F2 (25 s até o 1º trecho). O tempo total de um stream pode passar de 30 s sem problema, desde que os trechos continuem chegando. O job da F3 roda fora da requisição (o `POST` responde `202` na hora e o status é consultado por polling), por isso os 45 s e os 50 s não competem com a borda.

## Tabela de fallback

Sem nenhum modelo `large` disponível (`gpt-fake-large` e `claude-fake-large` em `error_500`, modelos `mini` saudáveis), por feature:

| Feature | Capacidade | Política | Resposta e status | Quem respondeu (`/admin/calls`) | Medido |
|---|---|---|---|---|---|
| F1 classificar | classify | aceita modelo fraco | `200` com o JSON de sempre | `gpt-fake-mini`, depois de 2 + 2 tentativas nos large | 6,6 s |
| F2 sugerir resposta | suggest | aceita modelo fraco | `200` `text/event-stream`, termina com `event: end`; texto mais curto que o do large | `claude-fake-mini`, depois de 2 + 2 | 1º trecho 5,9 s, fim 7,9 s |
| F3 relatório de temas | topics | aceita modelo fraco | `202` no pedido; o job chega a `done` (`303` para o resultado, `total_tickets` 5000) | `claude-fake-mini` nos 34 lotes, depois de 2 + 2 por lote | 10,3 s (mês inteiro) |
| F4 extrair pedido | extract | não aceita | `503` com `{"detail": "Serviço de IA indisponível"}` | ninguém: 2 + 2 tentativas nos large, nenhuma chamada a mini | 6,1 s |

Todos os cenários de falha, por capacidade. Tempos medidos pela borda (ADR [0003](docs/adr/0003-modo-de-execucao.md) e [0004](docs/adr/0004-resiliencia-e-fallback.md)); a última coluna é o teste de `tests/acceptance/test_acceptance.py` que exercita a linha. Corpo de erro da app: sempre `{"detail": "Serviço de IA indisponível"}`, nunca o corpo do gateway (que expõe nomes de grupos).

| Capacidade | Cenário | Resposta e status | Medido | Teste |
|---|---|---|---|---|
| classify | normal | `200` JSON | 1,10 s | `test_ca18_f1_under_3s` |
| classify | `openai` em `error_500` | `200` via `claude-fake-large` (2 + 1 chamadas) | 4,0 s | `test_ca16_f1_retry_then_other_provider` |
| classify | `openai` em `timeout` | `200` via `claude-fake-large` (mesmo corpo) | 12,30 s | `test_ca22_f1_timeout_primary` |
| classify | os dois large em `error_500` | `200` via `gpt-fake-mini` (2 + 2 + 1 chamadas) | 6,6 s | `test_ca17_f1_weak_model` |
| classify | `openai` e `anthropic` em `timeout` | `503` com o `detail` acima | 14,04 s (teto da app) | `test_f1_both_timeout_is_503` |
| suggest | normal | `200` `text/event-stream`: `data: {"chunk": ...}` e `event: end` | 1º trecho 0,84 s, fim 16,47 s | `test_ca19_first_chunk_early` |
| suggest | `anthropic` em `timeout` | `200`, o stream conclui via `gpt-fake-large` | 1º trecho 11,4 s, fim 27,2 s | `test_f2_anthropic_timeout_falls_back` |
| suggest | os dois large em `error_500` | `200`, o stream conclui via `claude-fake-mini` (2 + 2 + 1 chamadas) | 1º trecho 5,9 s, fim 7,9 s | `test_ca17_f2_weak_model` |
| suggest | erro no meio do stream (`midstream_error`) | `200` já enviado: termina com `event: error` (`ticket_id`, `message`), sem fallback | 4,76 s | `test_ca24_midstream_error_event` |
| suggest | os dois providers em `timeout` | `200` com `event: error` antes do corte da borda | 25,0 s | `test_f2_both_timeout_is_error_event` |
| extract | `openai` em `error_500` | `200` via `claude-fake-large` (2 + 1 chamadas) | 3,6 s | `test_ca17_f4_other_provider_when_primary_down` |
| extract | os dois large em `error_500` | `503` com o `detail` acima (4 chamadas, nenhuma ao mini) | 6,1 s | `test_ca17_f4_no_weak_model_is_503` |
| topics | qualquer | `202` com `Location` e `Retry-After: 5` | 0,00 s | `test_ca20_month_report` |
| topics | só `anthropic` em `timeout` | job `done` via `gpt-fake-large`, resultado igual ao normal | 41,6 s | `test_f3_anthropic_timeout_same_result` |
| topics | os dois large em `error_500` | job `done` via `claude-fake-mini` | 10,3 s (mês inteiro) | `test_ca17_f3_weak_model` (1 dia) |
| topics | os dois providers em `error_500` | job `failed` com `reason` ("Serviço de IA indisponível") | 7,0 s | `test_ca21_providers_down_job_fails` |
| topics | os dois providers em `timeout` | job `failed` com `reason` | 45,7 s | `test_f3_both_timeout_fails_explicitly` |

Em todos os cenários acima nenhum status é `504` (o teste de aceite recusa `504` em qualquer chamada). Resposta de modelo fora do contrato continua `502` (como na v1).

O modelo fraco só é alcançado quando os large falham rápido. Com os dois large travados e os mini saudáveis, o prazo da app acaba antes (medido à mão, sem teste automatizado):

| Os dois large em | F1 (F4 nunca usa mini) | F2 | F3 (mês) |
|---|---|---|---|
| `error_500` | `200` pelo mini | `200` pelo mini | `done` pelo mini |
| `timeout` | `503` em 14,0 s; o gateway só chega ao mini depois que a app desistiu | `200` pelo mini, 1º trecho aos 22,5 s | `failed` com `reason` em 45,3 s (nenhum lote chega ao mini) |
| `slow` | `503` em 14,0 s | `event: error` aos 8,1 s: 1 tentativa em cada large e nenhuma chamada ao mini | `failed` com `reason` em 46 s |

### Limitações declaradas

- Modelo fraco e providers travados: a política "aceita modelo fraco" vale quando os large respondem erro. Em `timeout` ou `slow`, cada tentativa consome o timeout inteiro e a cadeia até o mini não cabe no prazo da app (tabela acima). Na F2 em `slow` o provider abre o stream e fica em silêncio; o gateway trata isso como falha de stream, faz 1 tentativa por destino (não 2) e um único fallback.
- Pior caso F1/F4 (dois providers em `timeout`): a cadeia do gateway passa de 20 s (4 tentativas de 4 s mais a espera entre elas; conta, não medida), a app desiste em 14 s e responde `503`; o gateway segue tentando e as chamadas continuam no provider depois da desistência. Quem olhar o `/admin/calls` logo depois de um cenário de `timeout` pode ver chamadas dessa cadeia antiga, mesmo após `/admin/reset`.
- `num_retries` vale também para timeout: um primário em timeout custa 2 tentativas. Cada tentativa falha custa ainda cerca de 1,3 s de espera do LiteLLM, inclusive a última, antes do fallback (medido com `error_500`: quatro falhas imediatas levam 5,9 s até o 1º trecho do mini). A conta é 2 x (4 s + 1,3 s) + 1,08 s, cerca de 11,7 s; o medido é 11,8 a 12,3 s. A margem contra o limite de 15 s do enunciado é de cerca de 2,7 s.
- F2: o limite de 25 s vale por leitura e até o primeiro byte (o gateway não envia keepalive); com só o `anthropic` em timeout o fallback conclui em 27,2 s no total, sem risco de `504`: a borda corta 30 s de silêncio, e o maior silêncio nesse caso é a espera do 1º trecho (11,4 s). Erro no meio do stream não faz fallback. Abort do cliente durante o stream fecha a chamada ao gateway (1 s de abort deixou `duration_ms` 1002 no provider); durante a espera do primeiro byte só efetiva em até 25 s (uma thread presa por stream abortado).
- F3: jobs só em memória (somem no restart), sem expiração, 1 processo uvicorn; `progress` anda em lotes (`n/34`), não em tickets; falha do job não cancela chamadas já em voo no provider.
- Governança: o gasto da chave de orçamento só aparece depois de um lote assíncrono do LiteLLM (cerca de 2 a 8 s, já visto 12 s); chamadas dentro dessa janela ainda passam.
- Sem fallback no meio do stream, sem cache, fila, circuit breaker, persistência de jobs ou deduplicação (fora de escopo).
- As asserções de tempo de `tests/acceptance` dependem do relógio real.

## Fluxos

Todos pela borda (`localhost:8000`). Corpo comum: `T='{"ticket_id":"TK-00042","text":"Meu pedido #481516 não chegou e já passou do prazo, urgente"}'`. Saídas abaixo foram obtidas com a stack recém-subida.

F1, classificar (síncrona, `curl` simples):

```bash
curl -s -w '\n%{http_code} %{time_total}\n' -X POST localhost:8000/tickets/classification -H 'Content-Type: application/json' -d "$T"
# {"ticket_id":"TK-00042","category":"delivery","priority":"high"}
# 200 1.428047
```

F4, extrair dados do pedido (síncrona):

```bash
curl -s -w '\n%{http_code} %{time_total}\n' -X POST localhost:8000/tickets/extraction -H 'Content-Type: application/json' -d "$T"
# {"ticket_id":"TK-00042","order_number":"#481516","product":null}
# 200 1.107024
```

F2, sugerir resposta (SSE; `-N` desliga o buffer do `curl` para ver os trechos chegando):

```bash
curl -N -X POST localhost:8000/tickets/reply-suggestion -H 'Content-Type: application/json' -d "$T"
# data: {"chunk": "Ol\u00e1!"}
#
# data: {"chunk": " Sin"}
# ...
# event: end
# data: {"ticket_id": "TK-00042"}
```

Se o provider falhar depois que o stream abriu, o fim é `event: error` com `data: {"ticket_id": ..., "message": "Serviço de IA indisponível"}` (o status já era `200`). O consumidor precisa ler o evento, não só o status.

F3, relatório do mês (assíncrono: POST, status, resultado):

```bash
curl -si -X POST localhost:8000/reports/topics -H 'Content-Type: application/json' -d '{"start":"2026-08-01","end":"2026-08-31"}'
# HTTP/1.1 202 Accepted
# location: /reports/topics/status/<id>
# retry-after: 5
# {"id":"<id>","state":"pending"}

curl -s localhost:8000/reports/topics/status/<id>   # 200 {"state":"running","progress":"12/34"}
curl -si localhost:8000/reports/topics/status/<id>  # quando pronto: 303 com location: /reports/topics/<id>
curl -s localhost:8000/reports/topics/<id>          # {"start":"2026-08-01","end":"2026-08-31","total_tickets":5000,"topics":[{"topic":"Atraso na entrega","count":570,...}]}
```

Estados do status (HTTP `200`): `pending`, `running` com `progress` (`n/34`) e `failed` com `reason` (por exemplo `"Serviço de IA indisponível"` ou `"Prazo de 50 s excedido"`); `done` responde `303` para o resultado. Id desconhecido: `404`. Resultado antes de pronto: `409`. Período com `start` depois de `end`: `422` na hora, sem job. O mês leva cerca de 11 s no provider simulado (34 lotes em paralelo).

Para ver as chamadas que cada fluxo gerou: `curl -s 'localhost:8090/admin/calls?last=5'`. Para injetar uma falha e voltar ao normal: `curl -s -X POST localhost:8090/admin/failures -H 'Content-Type: application/json' -d '{"provider":"openai","mode":"error_500"}'` e `curl -s -X POST localhost:8090/admin/reset` (modos em `provider-fake/README.md`).

## Troca de modelo

Trocar o modelo de uma capacidade é editar `gateway/config.yaml` e reiniciar só o gateway: a app não conhece o modelo físico e não é reconstruída nem reiniciada (na v1 isto exigia editar `config.py` e `docker compose up -d --build`; ver Dor 4). A pasta `gateway/` é montada por volume no contêiner.

Exemplo: levar a F1 (`classify`) de `gpt-fake-large` para `gpt-fake-mini`, com a stack no ar:

```bash
T='{"ticket_id":"TK-00042","text":"Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
APP=$(docker compose ps -q app)

# 1. antes: modelo atual e instante de início da app
curl -s -X POST localhost:8000/tickets/classification -H 'Content-Type: application/json' -d "$T"
curl -s 'localhost:8090/admin/calls?last=1' | grep -o '"model":"[^"]*"'   # "model":"gpt-fake-large"
docker inspect -f '{{.State.StartedAt}}' $APP                              # anote

# 2. editar a linha da capacidade (a que começa com model_name: classify,) e reiniciar o gateway
sed -i '/model_name: classify, /s#openai/gpt-fake-large#openai/gpt-fake-mini#' gateway/config.yaml   # macOS: sed -i ''
docker compose restart gateway
until curl -sf localhost:4000/health/liveliness >/dev/null; do sleep 1; done   # cerca de 15 s

# 3. depois: o novo modelo e a mesma app
curl -s -X POST localhost:8000/tickets/classification -H 'Content-Type: application/json' -d "$T"
curl -s 'localhost:8090/admin/calls?last=1' | grep -o '"model":"[^"]*"'   # "model":"gpt-fake-mini"
docker inspect -f '{{.State.StartedAt}}' $APP                              # igual ao do passo 1

# 4. desfazer
git checkout -- gateway/config.yaml && docker compose restart gateway
until curl -sf localhost:4000/health/liveliness >/dev/null; do sleep 1; done
```

Use `docker compose restart gateway` (não `up -d`, que pode recriar contêineres) e confira pelas duas pontas: `/admin/calls?last=1` mostra o modelo físico que o provider recebeu e o `StartedAt` do `app` igual antes e depois prova que a app não reiniciou. Na execução registrada, o `StartedAt` foi o mesmo nos dois momentos e a F1 respondeu `200` nas duas pontas.

Observações: o preço por token fica na mesma linha (`input_cost_per_token`, `output_cost_per_token`); ao trocar o modelo, ajuste também os preços, senão o gasto das chaves usa o preço do modelo antigo. O mesmo vale para qualquer capacidade e para o fallback (`<capacidade>-alt` e `<capacidade>-weak` em `model_list`, cadeia em `router_settings.fallbacks`); trocar de provider é trocar `model:` e `api_base`/`api_key`. Uma capacidade nova exige também `MODELS` em `gateway/bootstrap.py`.

## Roteiro de governança

Mostra as duas recusas do gateway sem chamar o provider: por orçamento e por limite de taxa. As chaves virtuais são criadas na subida pelo `gateway-init` a partir do `.env` ([ADR 0008](docs/adr/0008-bootstrap-de-chaves.md)):

| Chave (`.env`) | Limite | Uso |
|---|---|---|
| `GATEWAY_APP_KEY` | teto mensal: `max_budget` de US$ 50 a cada 30 dias (`budget_duration: 30d`); sem limite de taxa | a única que a app recebe |
| `GATEWAY_BUDGET_KEY` | `max_budget` de US$ 0,0001 (menos que uma chamada) | demonstração de orçamento |
| `GATEWAY_RPM_KEY` | `rpm_limit` 1 | demonstração de limite de taxa |

O roteiro precisa de banco zerado: o gasto da chave de orçamento persiste em `gateway-db` e uma segunda execução recusa já a primeira chamada (testado: `1a chamada: 429`, `calls=0`). Por isso o `-v`:

```bash
docker compose down -v && docker compose up -d --build --wait
sh gateway/roteiro-governanca.sh
```

O roteiro zera o provider, chama a capacidade `classify` direto no gateway (`localhost:4000`) com cada chave, conta chamadas em `/admin/calls` e, antes da 2ª chamada de orçamento, faz polling de `key/info` até o `spend` aparecer (limite de 60 s). Saída obtida num banco zerado:

```
== Orcamento (max_budget 0.0001): esperado 200, depois 429; calls +1
antes: calls=0
1a chamada: 200
spend: "spend":0.0001375 (apos ~7s)
2a chamada: 429
depois: calls=1
== Limite (rpm_limit 1): esperado 200 e 429 em seguida; calls +1
antes: calls=0
1a chamada: 200
2a chamada: 429
depois: calls=1
== Chave do app (teto mensal folgado, sem limite de taxa): 10 x F1 pela borda, esperado 10 x 200
200 200 200 200 200 200 200 200 200 200
```

Como ler: nas duas recusas (`429`) o contador de `/admin/calls` não cresce, ou seja, o gateway barrou antes do provider (`calls` vai de 0 a 1 por bloco, só pela 1ª chamada). O gasto de US$ 0,0001375 é o de uma F1 com o texto curto do roteiro (a F1 do exemplo de [Fluxos](#fluxos) custa US$ 0,0001575 pelos preços do provider, calculado e não medido). Nenhuma resposta é `504`. A contabilização do gasto é assíncrona (de 2 a 8 s medidos, já visto 12 s), por isso o roteiro espera o `spend` em vez de dormir um tempo fixo. Para inspecionar uma chave: `curl -s 'localhost:4000/key/info?key=sk-gw-budget-00000001' -H 'Authorization: Bearer sk-gw-master-0001'` (chaves do `.env.example`, válidas só contra o provider simulado). Decisões em [ADR 0005](docs/adr/0005-governanca-chaves-orcamento-limites.md) e [ADR 0007](docs/adr/0007-banco-do-gateway.md).

## Mapa de decisões

Cada ADR tem Contexto, Opções consideradas, Decisão, Consequências (o que piora e o que vigiar) e Evidência (comando reproduzível). Os níveis são os do enunciado: corporativa (política da organização), solução (arquitetura do sistema) e software (código e contrato). O molde está em [docs/adr/0000-template.md](docs/adr/0000-template.md).

| ADR | Nível | Decisão em uma linha |
|---|---|---|
| [0001](docs/adr/0001-gateway-litellm-self-hosted.md) | solução | LiteLLM `v1.102.1` self-hosted entre a app e os providers; tabela de onde mora cada mecanismo (gateway ou app) e limitações do LiteLLM |
| [0002](docs/adr/0002-capacidades-logicas.md) | solução | quatro capacidades lógicas (`classify`, `suggest`, `extract`, `topics`), cada uma com primário, alternativa e fraco no gateway |
| [0003](docs/adr/0003-modo-de-execucao.md) | software | modo por feature: F1 e F4 síncronas com timeout, F2 em streaming SSE, F3 assíncrona (202, status, resultado) |
| [0004](docs/adr/0004-resiliencia-e-fallback.md) | solução | retry, timeout e fallback no gateway; modelo fraco aceito em F1, F2 e F3 e recusado em F4, com a comparação large contra mini |
| [0005](docs/adr/0005-governanca-chaves-orcamento-limites.md) | corporativa | política da empresa: providers aceitos, acesso só pelo gateway com chave virtual e teto mensal de gasto por aplicação; chaves de orçamento e de taxa para demonstrar as recusas |
| [0006](docs/adr/0006-leitura-da-metrica.md) | software | leitura da métrica com a régua fixa e `schemas` declarado exceção da zona de dor |
| [0007](docs/adr/0007-banco-do-gateway.md) | solução | serviço `gateway-db` (Postgres) para chaves e gasto do gateway |
| [0008](docs/adr/0008-bootstrap-de-chaves.md) | software | serviço one-shot `gateway-init` cria as chaves virtuais, idempotente |

Arquivos e serviços que o enunciado não pediu por nome, e por que existem:

- `gateway/bootstrap.py` e o serviço `gateway-init`: criam as chaves virtuais na subida ([ADR 0008](docs/adr/0008-bootstrap-de-chaves.md)).
- `gateway-db` no `compose.yaml`: estado do gateway ([ADR 0007](docs/adr/0007-banco-do-gateway.md)).
- `gateway/roteiro-governanca.sh`: o roteiro de governança executável.
- `tests/acceptance/`: suíte de aceite da resiliência e dos modos; `tests/characterization/`: contrato das features, da v1.
- `metrics/` (script, teste e resultados) e `docs/refactoring-plan.md`.
- `.gitattributes`: força LF em `*.sh` e nos resultados da métrica, para rodar em containers Linux e dar o mesmo CSV em qualquer sistema.
