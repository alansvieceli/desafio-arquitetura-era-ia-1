# Plano de refatoração: de `v1-coupled` para `v2-decoupled`

## Ponto de partida

Métricas da `v1-coupled` (`metrics/results/v1-coupled.csv`; `i = ce/(ca+ce)`, `a` = razão de classes abstratas, `d = |a + i - 1|`):

| component | ca | ce | i | a | d |
|---|---|---|---|---|---|
| classification | 1 | 3 | 0.75 | 0.00 | 0.25 |
| config | 6 | 0 | 0.00 | 0.00 | 1.00 |
| extraction | 1 | 3 | 0.75 | 0.00 | 0.25 |
| llm | 4 | 1 | 0.20 | 0.00 | 0.80 |
| main | 0 | 5 | 1.00 | 0.00 | 0.00 |
| report | 1 | 4 | 0.80 | 0.00 | 0.20 |
| schemas | 5 | 0 | 0.00 | 0.00 | 1.00 |
| suggestion | 1 | 3 | 0.75 | 0.00 | 0.25 |
| tickets | 1 | 1 | 0.50 | 0.00 | 0.50 |

Zona de dor (`a<0.5 && i<0.5 && d>=0.5`): `config` (d 1.00), `schemas` (d 1.00) e `llm` (d 0.80). São estáveis (muitos dependentes, `i` baixo) e concretos (`a` = 0), ou seja, difíceis de mudar e sem abstração para absorver a mudança. `tickets` tem `d` 0.50, mas `i` 0.50 o deixa fora da zona.

## Componentes-alvo

| Componente | Situação v1 | Alvo |
|---|---|---|
| `llm` | zona de dor; todas as features importam o cliente concreto do provider | sai da zona: vira o port (`ports.py`, Protocol `LLM` + exceção de indisponibilidade), abstrato e estável |
| `gateway_client` (novo) | não existe | único componente que usa o SDK; implementa o port; Ca=1 (só `main`), `i` alto, fora da zona |
| `config` | zona de dor; Ca=6 | Ca reduzido até dissolver: cada constante vai para o único consumidor |
| `schemas` | zona de dor; Ca=5 | candidato a "estável por natureza": só modelos de dados, sem lógica; mantido e declarado como exceção |
| `classification`, `extraction`, `suggestion`, `report` | importam `llm` e `config` | recebem o `LLM` por parâmetro; deixam de importar o cliente |
| `main` | compõe | passa a compor: instancia `gateway_client` e injeta nas features |
| `tickets` | d 0.50, fora da zona | decisão registrada na revisão do plano, após o piloto |

## Estratégia

1. Inversão de dependência: criar o port `LLM` (Protocol) e fazer as features dependerem dele, não do cliente concreto.
2. Cliente único do gateway (`gateway_client.py`) implementa o port; é o único a importar o SDK; lê `GATEWAY_URL`/`GATEWAY_API_KEY`.
3. Composição na `main`: as features recebem o `LLM` por parâmetro.
4. Dissolver `config`: mover cada constante para o único consumidor, reduzindo Ca até zero.
5. Piloto em um componente (`llm`) com medição antes/depois; revisar este plano com os números e só então estender aos demais.
6. Cada passo mantém a suíte de caracterização verde.

## Critério de pronto

- Suíte de caracterização (`tests/characterization`) verde.
- Nenhum componente com `a<0.5 && i<0.5 && d>=0.5`, exceto `schemas` (exceção declarada: estável por natureza). As features (`classification`, `extraction`, `suggestion`, `report`) e `gateway_client` não podem ser exceção; a única exceção declarável é `schemas`.
- `gateway_client` com Ca=1 (só `main`).
- Medição `v2-decoupled` gerada pelo script `metrics/coupling.py` e versionada em `metrics/results/`.

## Piloto

Escopo: `llm` levado inteiro ao alvo (port + cliente único + composição em `main`); editar só `llm.py` o manteria na zona (A=0, Ca=4). `config` (exceto o que o provider usava) e `tickets` ficam para a refatoração completa.

Mudanças: `ports.py` (Protocol `LLM` + `LLMUnavailable`); `llm.py` -> `gateway_client.py` (`git mv`; um cliente `openai` para o gateway, `max_retries=0`, `timeout=30`, `max_tokens=2000`); features recebem o `LLM` por parâmetro e importam só `ports`; `main` instancia o cliente e injeta; `config` perdeu `FAKE_*`, base URLs e nomes físicos; `anthropic` saiu do `requirements.txt`; `app` no compose sem `env_file`, só `GATEWAY_URL`/`GATEWAY_API_KEY`.

Antes (`v1-coupled`) e depois (`metrics/coupling.py app/helpdesk piloto`, sem versionar):

| component | ca | ce | i | a | d |
|---|---|---|---|---|---|
| llm (antes) | 4 | 1 | 0.20 | 0.00 | 0.80 |
| ports (depois) | 5 | 0 | 0.00 | 0.50 | 0.50 |
| gateway_client (depois) | 1 | 1 | 0.50 | 0.00 | 0.50 |
| config (antes -> depois) | 6 -> 2 | 0 | 0.00 | 0.00 | 1.00 |

`llm` saiu da zona de dor: `ports` tem A=0.50 (fora de `a<0.5`), `gateway_client` tem I=0.50 (fora de `i<0.5`) e Ca=1 (só `main`). Features: I de 0.75 para 0.67 (classification, extraction, suggestion), d 0.33; `report` inalterado (0.80). Zona de dor restante: `config` (Ca=2: `report`, `tickets`) e `schemas` (declarado).

Verificação: suíte de caracterização `OK` (10 testes); `/admin/calls` com uma chamada por requisição, só `*-large`.

## Revisões

Medição pós-piloto (`metrics/coupling.py app/helpdesk piloto`) contra o critério de pronto:

| Achado | Números | Mudança no plano |
|---|---|---|
| `ports` passa no limite | a 0.50 (`LLM` abstrata + `LLMUnavailable` concreta), i 0.00, d 0.50 | A exceção fica em `ports`: é parte do contrato do port e as features precisam capturá-la sem importar o cliente. Mover para `gateway_client` subiria A para 1.00, mas inverteria a dependência. Guarda: `ports` só pode ter o Protocol e a exceção; qualquer classe concreta nova a leva para a zona (a < 0.50). |
| `config` ainda na zona | ca 2 (`report`, `tickets`), ce 0, i 0.00, a 0.00, d 1.00 | A refatoração completa dissolve `config`: `TICKETS_FILE` vai para o consumidor e `TICKETS_PER_CALL` para `report`. Não é exceção. |
| `tickets` em i 0.50 / d 0.50 | ca 1 (`report`), ce 1 (`config`) | Ao dissolver `config`, `tickets` fica com ce 0, ca 1: i 0.00, a 0.00, d 1.00, ou seja, entraria na zona. Decisão: fundir `tickets` em `report` (único consumidor). `report` fica com ca 1 e ce 2 (`ports`, `schemas`), i 0.67, d 0.33. |
| Features | i 0.75 -> 0.67, d 0.25 -> 0.33 (`classification`, `extraction`, `suggestion`); `report` 0.80, d 0.20 | Sem mudança; d 0.33 é aceitável (fora da zona). |
| `gateway_client` | ca 1, ce 1, i 0.50, d 0.50 | Sem mudança; Ca=1 atende o critério. |
| `LLMUnavailable` sem handler | falha do gateway vira 500, como na v1 | Fora desta refatoração (que é só estrutural); o mapeamento para 503 entra depois da tag `v2-decoupled`, com a resiliência. |

Mudança de comportamento declarada no piloto: retries 2 -> 0 e timeout 600 -> 30 s (para o retry não se multiplicar entre SDK e gateway); corpos e status inalterados na suíte.

## Handoff

Agente: Claude Code (Anthropic), em dois papéis separados. Um subagente implementador recebeu o pacote abaixo e fez as mudanças; um subagente revisor, sem acesso ao raciocínio do primeiro, reexecutou a suíte e a métrica antes de cada aceite. Nenhum dos dois decidiu o aceite por conta própria: o critério é o resultado dos comandos listados em "Critérios de aceite".

Pacote entregue ao agente para a refatoração completa (depois do piloto).

Escopo: partir do piloto (port, `gateway_client` e composição prontos); dissolver `config` (constantes vão para os consumidores); fundir `tickets` em `report`; commits incrementais, sem apagar e recriar o pacote.

Permitido: `app/helpdesk/*.py` e `app/requirements.txt`.
Proibido: `tests/characterization/`, `provider-fake/`, `edge/`, `data/`, rotas, status e corpos de resposta; classes aninhadas; `TYPE_CHECKING`; novas classes concretas em `ports.py`; importar `gateway_client` fora de `main.py`; importar `openai`/`httpx`/`anthropic` fora de `gateway_client.py`.

Critérios de aceite, após cada passo:

- Suíte: `cp -n .env.example .env; docker compose down -v; docker compose up -d --build --wait` e depois `python3 -m unittest discover -s tests/characterization -v` -> `OK`.
- Métrica: `python3 metrics/coupling.py app/helpdesk tmp`; zona de dor: `awk -F, 'NR>1 && $5<0.5 && $4<0.5 && $6>=0.5 {print $1}' metrics/results/tmp.csv` -> só `schemas`; depois `rm metrics/results/tmp.*`.
- `grep -rlE "^\s*(import|from)\s+(openai|httpx|anthropic)" app/helpdesk` -> só `gateway_client.py`.
- `grep -rlE "^\s*(from|import) .*\bgateway_client\b" app/helpdesk` -> só `main.py`.
- `grep -rnE "^\s+class |TYPE_CHECKING" app/` -> vazio.
- `gateway_client` com ca 1; `git diff v1-coupled HEAD -- tests/characterization/` -> vazio.
- pyflakes sem saída em `app/helpdesk`.

Rejeitar o passo que quebre a suíte ou piore D sem justificativa; registrar aceite ou rejeição de cada passo.

## Resultado final (v1 x v2)

Medição: `python3 metrics/coupling.py app/helpdesk v2-decoupled` (`metrics/results/v2-decoupled.{csv,svg}`).

| Componente | v1 (ca, ce, i, a, d) | v2 (ca, ce, i, a, d) |
|---|---|---|
| llm | 4, 1, 0.20, 0.00, 0.80 | removido (vira `ports` + `gateway_client`) |
| ports | n/a | 5, 0, 0.00, 0.50, 0.50 |
| gateway_client | n/a | 1, 1, 0.50, 0.00, 0.50 |
| config | 6, 0, 0.00, 0.00, 1.00 | removido (dissolvido) |
| tickets | 1, 1, 0.50, 0.00, 0.50 | removido (fundido em `report`) |
| classification, extraction, suggestion | 1, 3, 0.75, 0.00, 0.25 | 1, 2, 0.67, 0.00, 0.33 |
| report | 1, 4, 0.80, 0.00, 0.20 | 1, 2, 0.67, 0.00, 0.33 |
| main | 0, 5, 1.00, 0.00, 0.00 | 0, 6, 1.00, 0.00, 0.00 |
| schemas | 5, 0, 0.00, 0.00, 1.00 | 5, 0, 0.00, 0.00, 1.00 |

Critério de pronto atingido: a zona de dor (`a<0.5`, `i<0.5`, `d>=0.5`) tem só `schemas` (declarado); `gateway_client` é o único componente com SDK e tem Ca=1 (só `main`).

## Handoff: entregue, aceito e rejeitado

Entregue: port `LLM` e `LLMUnavailable` em `ports`, `gateway_client` como único componente com SDK, composição em `main`, `config` dissolvido, `tickets` fundido em `report`. Suíte de caracterização `OK` (10 testes) e sem diff em `tests/characterization/`.

| Passo | Decisão | Teste/métrica |
|---|---|---|
| Piloto `llm` (port + cliente + composição) | aceito | suíte OK; `llm` sai da zona (ports a 0.50, gateway_client i 0.50) |
| Dissolver `config` (c119943) | aceito | suíte OK em worktree; `config` some da zona |
| Fundir `tickets` em `report` (4a2991a) | aceito | suíte OK; `report` i 0.67, d 0.33 |
| Manter `tickets` separado | rejeitado (medido) | `metrics/coupling.py` no commit c119943 (config dissolvido, tickets ainda separado): tickets ca 1, ce 0, i 0.00, a 0.00, d 1.00 (zona de dor) |
| Mover `LLMUnavailable` para `gateway_client` | rejeitado por análise, não executado | em `ports` o A é 0.50; mover subiria A, mas inverteria a dependência (features importariam o cliente) |
| Editar só `llm.py` | rejeitado por análise, não executado | estimativa do plano: manteria A=0, Ca=4 na zona de dor; sem medição |

Decisões pendentes: `LLMUnavailable` sem handler vira 500 (mapeamento para 503 fica para depois da tag, com a resiliência); retries 2 -> 0 e timeout 600 -> 30 s são mudança de comportamento declarada.
