# 0003. Escolher o modo de execução de cada feature

- Status: aceita
- Data: 2026-11-28
- Nível: software

## Contexto

A borda (`edge/nginx.conf`, `proxy_read_timeout 30s`) devolve `504` quando a app fica 30 s sem enviar byte. Na v1 as quatro features eram síncronas: a F3 do mês levou 504 em 30,1 s e a app seguiu chamando o modelo (o `/admin/calls` mostrou 4, 13 e 34 chamadas `topics` aos 31 s, 120 s e 360 s; cerca de US$ 0,85 por execução pelos preços do provider); a F2 ficou 15,98 s em silêncio (README, Dores 1 e 2). Números normais do provider simulado: F1 1,08 s, F4 cerca de 1,2 s, F2 15,95 s no total com 1º token em 0,8 s, F3 do mês 331,2 s em 34 lotes sequenciais, 9,9 s no maior lote.

Pergunta da árvore de decisão aplicada a cada feature: (1) alguém está esperando agora? (2) cabe no orçamento de latência (3 s para a F1, 30 s da borda)? (3) o resultado é consumível aos poucos?

## Opções consideradas

1. Síncrono com timeout explícito.
2. Streaming (SSE).
3. Assíncrono com Request-Reply (202, status, resultado).
4. Fila e worker em serviços separados (descartada para a F3, ver abaixo).

## Decisão

### F1 Classificar ticket: síncrono com timeout explícito

Contrato: roda na abertura do ticket com o cliente esperando a confirmação; saída curta de valores fixos. Árvore: (1) sim; (2) sim, 1,08 s contra 3 s; (3) não, são dois campos de enum. Streaming não ajuda uma saída de 11 tokens e assíncrono tiraria a resposta de quem espera. Implementado com timeout de 14 s na chamada ao gateway, `max_retries=0` no SDK e `503 {"detail": "Serviço de IA indisponível"}` quando o gateway esgota (handler em `main.py`). Medido pela borda: 1,10 s normal; timeout no provider primário, 200 em 12,30 s com o mesmo corpo (fallback no gateway).

Limitação: com os dois providers em timeout a cadeia do gateway passa de 20 s (4 tentativas de 4 s mais a espera entre elas, ADR 0004), mas a app desiste em 14 s e responde `503` (14,04 s medidos); as chamadas restantes continuam no provider depois disso.

### F2 Sugerir resposta: streaming SSE

Contrato: o atendente lê e edita assim que o texto aparece; saída longa (606 tokens, 15,95 s). Árvore: (1) sim; (2) não, 15,95 s ultrapassa o orçamento; (3) sim, é texto corrido. Resposta `text/event-stream` com `Cache-Control: no-cache` e `X-Accel-Buffering: no` (o nginx respeita o header sem alterar `edge/`), eventos `data: {"chunk": ...}`, `event: end` e `event: error`. Medido pela borda: cabeçalho a 0,00 s, 1º `data` a 0,84 s, fim a 16,47 s; a concatenação dos trechos é igual à fixture da v1.

Limitações declaradas:

- Limite de 25 s até o primeiro byte (`STREAM_TIMEOUT`, por leitura, pois o gateway não envia keepalive); a borda corta em 30 s. Com os dois providers em timeout, o `event: error` saiu a 25,04 s, 25,07 s e 25,07 s (3 execuções). Com só o anthropic em timeout o fallback conclui em 27,2 s (1º trecho a 11,4 s). O total perto de 30 s não é risco: o `proxy_read_timeout` da borda conta o silêncio entre bytes, não a duração da resposta, e o maior silêncio é a espera do 1º trecho.
- Erro no meio do stream vira `event: error` (com `ticket_id` e mensagem genérica) em HTTP 200, porque o status já foi enviado; não há fallback mid-stream (1 chamada ao primário, 0 ao alternativo). Medido a 4,76 s.
- Abort do cliente: durante o stream a chamada ao gateway é fechada (`duration_ms` 1002 no `/admin/calls` para abort a 1 s, sem completar); durante a espera do primeiro byte o cancelamento só efetiva em até 25 s.

### F3 Relatório de temas: assíncrono (Asynchronous Request-Reply)

Contrato: quem pede é um painel no navegador sem callback, e ninguém espera olhando; o mês tem 5.000 tickets e 34 lotes de 150. Árvore: (1) não; (2) não, 331 s sequencial contra 30 s; (3) não, o resultado só existe fechado. `POST /reports/topics` responde `202` em 0,00 s com `Location: /reports/topics/status/{id}` e `Retry-After: 5`; o status devolve `200` com `state` (`pending`, `running` com `progress` "n/34", `failed` com `reason`) e `303` para o resultado quando `done`; id inexistente dá `404` e resultado ainda não pronto dá `409`. Período inválido continua `422` síncrono, antes do `202`. Os 34 lotes saem em paralelo (34 threads) e são mesclados na ordem dos lotes, o que reproduz o resultado da v1 (fixture de 2026-08-01 idêntica). Medido: `303` em 11,1 s com `total_tickets` 5000 e 34 chamadas `topics` com status 200; com os dois providers em `error_500`, `failed` em 7,0 s.

Tempos: 14 s por destino no gateway (maior lote normal 9,9 s), 45 s por chamada no cliente, prazo do job 50 s. Com timeout só no anthropic o job conclui (41,6 s, resultado igual ao normal); com os dois em timeout vira `failed` em 45,7 s.

Fila e worker em serviços próprios foram descartados: seriam serviços extras sem requisito que os exija, e threads no processo já cumprem o prazo.

Limitações declaradas: jobs só em memória (perdem-se no restart), sem expiração, 1 processo uvicorn; as chamadas já em voo no provider não são canceladas quando o job falha; `progress` anda em lotes (n/34), não em tickets.

### F4 Extrair dados do pedido: síncrono com timeout explícito

Contrato: alimenta uma automação de troca e devolução sem revisão humana; um campo errado custa frete, estoque e cliente. Árvore: (1) sim, a automação segue em fluxo; (2) sim, cerca de 1,2 s; (3) não, são dois campos. Mesmo mecanismo da F1 (timeout de 14 s, `503` explícito), com a mesma limitação do pior caso (app desiste em 14 s, gateway segue por mais de 20 s). A decisão de não degradar para modelo fraco está no ADR 0004. Medido: com `error_500` em `gpt-fake-large` e `claude-fake-large`, `503 {"detail"}` em 6,1 s.

## Consequências

Melhor: F1, F2 e F4 cabem nos limites (os testes de aceite rejeitam qualquer 504) e a F3 libera a conexão e para de depender da borda. Pior: a F3 passa a ter estado em memória e o cliente precisa de polling; a F2 muda de contrato (JSON para SSE), por isso só `test_f2` e `test_f3` da suíte de caracterização foram atualizados. Vigiar: o `event: error` em HTTP 200 exige que o consumidor leia o evento, não só o status.

## Evidência

- F1: `curl -s -w '%{time_total}\n' -XPOST localhost:8000/tickets/classification -H 'Content-Type: application/json' -d '{"ticket_id":"TK-00042","text":"Meu pedido #481516 não chegou"}'` responde em cerca de 1 s; teste `test_ca18_f1_under_3s`.
- F2: `curl -sN -XPOST localhost:8000/tickets/reply-suggestion` (mesmo corpo da F1) imprime `data:` a partir de cerca de 0,8 s; testes `test_ca19_first_chunk_early`, `test_ca24_midstream_error_event`, `test_f2_both_timeout_is_error_event`.
- F3: `curl -si -XPOST localhost:8000/reports/topics -H 'Content-Type: application/json' -d '{"start":"2026-08-01","end":"2026-08-31"}'` retorna `202` e `Location`; testes `test_ca20_month_report`, `test_ca21_providers_down_job_fails`, `test_f3_both_timeout_fails_explicitly`.
- F4: `test_ca17_f4_no_weak_model_is_503`.
- `python3 -m unittest discover -s tests/acceptance -v`.
