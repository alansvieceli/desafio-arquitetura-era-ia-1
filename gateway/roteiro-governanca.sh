#!/bin/sh
# Roteiro de governanca (recusa por orcamento e por limite de requisicoes). Do zero: docker compose down -v && docker compose up -d --build --wait (o gasto da chave budget persiste no banco; so roda 1x por banco).
# Rode no host: sh gateway/roteiro-governanca.sh. Usa o provider (8090) so para contar chamadas.
# O gasto so aparece em key/info depois do lote de contabilizacao do LiteLLM (medido: ~2 s a ~8 s; ate ~12 s ja observado em outra medicao, entao nao ha espera fixa segura).
# Por isso o roteiro faz polling do spend (1 s, limite LIMITE s) em vez de dormir um tempo fixo.
LIMITE=60
GW=localhost:4000
BUDGET=sk-gw-budget-00000001; RPM=sk-gw-rpm-00000001; MASTER=sk-gw-master-0001
BODY='{"model":"classify","messages":[{"role":"user","content":"TASK: classify\nMeu pedido #481516 nao chegou"}]}'
chamar() { curl -s -o /dev/null -w '%{http_code}' $GW/v1/chat/completions -H "Authorization: Bearer $1" -H 'Content-Type: application/json' -d "$BODY"; }
calls() { curl -s 'localhost:8090/admin/calls?last=50' | grep -o '"id"' | wc -l; }

curl -s -X POST localhost:8090/admin/reset >/dev/null
echo "== Orcamento (max_budget 0.0001): esperado 200, depois 429; calls +1"
echo "antes: calls=$(calls)"
echo "1a chamada: $(chamar $BUDGET)"
t=0
while :; do
  SPEND=$(curl -s "$GW/key/info?key=$BUDGET" -H "Authorization: Bearer $MASTER" | grep -o '"spend":[^,]*')
  [ -n "$SPEND" ] && [ "$SPEND" != '"spend":0.0' ] && break
  t=$((t+1)); [ $t -gt $LIMITE ] && { echo "ERRO: spend da chave budget nao subiu em ${LIMITE}s" >&2; exit 1; }
  sleep 1
done
echo "spend: $SPEND (apos ~${t}s)"
echo "2a chamada: $(chamar $BUDGET)"
echo "depois: calls=$(calls)"

curl -s -X POST localhost:8090/admin/reset >/dev/null
echo "== Limite (rpm_limit 1): esperado 200 e 429 em seguida; calls +1"
echo "antes: calls=$(calls)"
echo "1a chamada: $(chamar $RPM)"
echo "2a chamada: $(chamar $RPM)"
echo "depois: calls=$(calls)"

echo "== Chave do app (teto mensal folgado, sem limite de taxa): 10 x F1 pela borda, esperado 10 x 200"
for i in 1 2 3 4 5 6 7 8 9 10; do
  curl -s -o /dev/null -w '%{http_code} ' localhost:8000/tickets/classification -H 'Content-Type: application/json' \
    -d '{"ticket_id":"TK-00042","text":"Meu pedido #481516 nao chegou"}'
done; echo
curl -s -X POST localhost:8090/admin/reset >/dev/null
