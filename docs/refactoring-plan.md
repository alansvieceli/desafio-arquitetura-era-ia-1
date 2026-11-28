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
- Nenhum componente com `a<0.5 && i<0.5 && d>=0.5`, exceto `schemas` (exceção declarada: estável por natureza).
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

_A preencher (T-4.4): revisão deste plano com os números do piloto._

## Handoff

_A preencher (T-4.6): estado final, decisões pendentes e próximos passos._
