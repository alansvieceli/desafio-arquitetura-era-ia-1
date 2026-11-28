# 0002. Expor quatro capacidades lógicas, uma por feature

- Status: aceita
- Data: 2026-11-28
- Nível: solução

## Contexto

A app deve pedir uma capacidade, não um modelo; o mapeamento para modelo físico fica no gateway. A política de modelo fraco é decidida por feature (ADR 0004), então cada feature precisa da sua própria cadeia de fallback. Os modelos do provider simulado são `gpt-fake-large`, `gpt-fake-mini`, `claude-fake-large` e `claude-fake-mini`. Na v1, F1 e F4 usavam `openai` e F2 e F3 usavam `anthropic`.

## Opções consideradas

1. Uma capacidade por tamanho (`large`, `mini`).
2. Uma capacidade única.
3. Uma capacidade por feature: `classify`, `suggest`, `extract`, `topics`.

## Decisão

Opção 3. A app só conhece os quatro nomes (`classification.py`, `suggestion.py`, `extraction.py`, `report.py`). O gateway mantém, por capacidade, um grupo primário e grupos internos `<cap>-alt` (large do outro provider) e `<cap>-weak` (mini), nunca pedidos pela app. As chaves virtuais só listam as 4 capacidades (`MODELS` em `gateway/bootstrap.py`).

| Capacidade | Primário | Alternativa (`-alt`) | Fraco (`-weak`) |
|---|---|---|---|
| `classify` (F1) | `gpt-fake-large` | `claude-fake-large` | `gpt-fake-mini` |
| `suggest` (F2) | `claude-fake-large` | `gpt-fake-large` | `claude-fake-mini` |
| `extract` (F4) | `gpt-fake-large` | `claude-fake-large` | nenhum |
| `topics` (F3) | `claude-fake-large` | `gpt-fake-large` | `claude-fake-mini` |

Os primários repetem os da v1, o que preserva o comportamento observável da suíte de caracterização. Uma capacidade por tamanho obrigaria a app a decidir quando usar o fraco; uma só capacidade impediria cadeias diferentes por feature.

## Consequências

Melhor: trocar um modelo é editar `gateway/config.yaml` e reiniciar o gateway; nada na app muda. Pior: são 11 deployments para manter (4 + 4 + 3, sem `extract-weak`) e o preço por token se repete em cada um (ADR 0005). Vigiar: uma capacidade nova exige alterar também `MODELS` em `gateway/bootstrap.py`.

## Evidência

- `grep -c "model_name:" gateway/config.yaml` retorna 11; `grep "extract-weak" gateway/config.yaml` não retorna nada.
- `grep -rnE "gpt-|claude-" app/` não retorna nada (a app não cita modelo físico).
- Trocar o `model:` de `classify` em `gateway/config.yaml`, `docker compose restart gateway`, e a próxima F1 aparece em `/admin/calls` com o novo modelo, sem rebuild (na v1 isto exigia rebuild, Dor 4).
