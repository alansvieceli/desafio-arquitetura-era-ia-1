# Helpdesk com IA: da integração frágil à arquitetura resiliente

Enunciado original: [devfullcycle/desafio-arquitetura-era-ia-1](https://github.com/devfullcycle/desafio-arquitetura-era-ia-1) (README do repositório base).

## Visão geral

A preencher (fase F5).

## Diagnóstico da v1

Medições feitas na v1 (commit `a1aedd7`), pela borda `http://localhost:8000`, com `POST http://localhost:8090/admin/reset` antes de cada uma. O `/admin/calls` do provider é a fonte da contagem de chamadas.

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

Requisitos: Docker Compose e Python >= 3.10 (sem `pip`; a suíte usa só a biblioteca padrão).

```bash
cp .env.example .env && docker compose up -d --build --wait
python3 -m unittest discover -s tests/characterization -v
```

A suíte de caracterização depende da stack no ar (borda em `localhost:8000`) e do provider-fake acessível em `localhost:8090`: o `setUp` de cada teste faz `POST localhost:8090/admin/reset` para limpar falhas injetadas. Sem a stack ou sem a porta 8090, todos os testes falham no `setUp`. A execução leva cerca de 30 s (F1, F2 e F3 são lentas por design na v1).

Métrica de acoplamento (somente stdlib; grava `metrics/results/<nome>.{csv,svg}`). A v1 é medida a partir de um worktree da tag, sem tocar o checkout atual:

```bash
git worktree add ../v1 v1-coupled
python3 metrics/coupling.py ../v1/app/helpdesk v1-coupled
git worktree remove ../v1 && git worktree prune
```

Demais seções: a preencher (fase F5).

## Métrica

A preencher (fase F5).

## Tabela de capacidades

A preencher (fase F5).

## Tabela de fallback

A preencher (fase F5).

## Fluxos

A preencher (fase F5).

## Troca de modelo

A preencher (fase F5).

## Roteiro de governança

A preencher (fase F5).

## Mapa de decisões

A preencher (fase F5).
