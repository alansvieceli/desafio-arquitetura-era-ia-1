# 0006. Ler a métrica de acoplamento com a régua fixa e declarar a exceção `schemas`

- Status: aceita
- Data: 2026-11-28
- Nível: software

## Contexto

A régua é fixa (enunciado, requisito 3): componente é cada módulo `.py` de `app/helpdesk/` exceto `__init__.py`; dependência é um import que resolve para outro componente; Ca, Ce, I = Ce/(Ce+Ca), A = classes abstratas/total de classes, D = |A+I-1|, 2 casas. Zona de dor: A < 0,5, I < 0,5 e D >= 0,5. O script é `metrics/coupling.py` (stdlib, `ast`), validado contra a v1 calculada à mão em `metrics/test_coupling.py`.

Leitura v1 para v2 para main (`metrics/results/*.csv`):

| Versão | Componentes na zona de dor |
|---|---|
| v1-coupled | `config` (ca 6, d 1,00), `schemas` (ca 5, d 1,00), `llm` (ca 4, i 0,20, d 0,80) |
| v2-decoupled | só `schemas` |
| main | só `schemas` |

Na main: `ports` ca 6, ce 0, a 0,50, d 0,50 (não está na zona porque A = 0,50); `gateway_client` ca 1, ce 1, i 0,50, d 0,50; as quatro features ca 1, ce 2, i 0,67, d 0,33; `main` ca 0, ce 7, i 1,00, d 0.

## Opções consideradas

1. Declarar `schemas` como estável por natureza e justificar.
2. Introduzir uma classe abstrata ou um import artificial só para tirar `schemas` da zona (proibido pelo enunciado).
3. Declarar também `gateway_client` ou as features como exceção (proibido pelo enunciado).

## Decisão

Opção 1. `schemas` contém só modelos pydantic de entrada e saída (o contrato HTTP das quatro features), sem lógica nem dependência (ce 0); muda quando o contrato muda, e o contrato é fixo no enunciado. É concreto e estável por natureza. `gateway_client` (Ca 1, só `main` o importa) e os componentes das features estão fora da zona e não são exceção. `llm` e `config` saíram da zona por inversão de dependência (`ports`, Protocol `LLM`) e por dissolução do `config` (cada constante foi para o único consumidor), não por import artificial.

Interpretações do script (`metrics/coupling.py` percorre a árvore inteira com `ast.walk`; `metrics/test_coupling.py` cobre as formas de `Protocol` e `ABC`, não as classes aninhadas nem `TYPE_CHECKING`):

- Classes aninhadas (em classe ou função) contam em A e no total de classes, por `ast.walk`.
- Imports dentro de função e sob `if TYPE_CHECKING:` contam como dependência.
- Classe abstrata é a de herança direta de `Protocol`, `typing.Protocol`, `Protocol[...]`, `ABC` ou `abc.ABC`; subclasse de abstrata e `metaclass=ABCMeta` não contam.

## Consequências

`app/` não usa classes aninhadas nem `TYPE_CHECKING`, então a leitura alternativa de cada uma das três regras dá o mesmo número. `ports` mantém D 0,50 por ter Protocol e exceção (A 0,50); a guarda é não acrescentar classe concreta a ele. Vigiar: qualquer classe concreta nova em `ports` ou import novo de SDK fora de `gateway_client` muda a leitura.

## Evidência

- `awk -F, 'NR>1 && $5<0.5 && $4<0.5 && $6>=0.5 {print $1}' metrics/results/main.csv` imprime só `schemas`.
- `grep -rlE "^\s*(import|from)\s+(openai|httpx|anthropic)" app/helpdesk` imprime só `gateway_client.py`; `grep -l gateway_client app/helpdesk/*.py` imprime só `gateway_client.py` e `main.py`.
- `grep -rnE "^\s+class |TYPE_CHECKING" app/` não retorna nada.
- `python3 metrics/coupling.py app/helpdesk tmp` e `diff metrics/results/tmp.csv metrics/results/main.csv` vazio (remover `metrics/results/tmp.*`).
