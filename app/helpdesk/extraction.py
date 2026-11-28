import json
import re

from fastapi import HTTPException

from .ports import LLM
from .schemas import OrderData, TicketInput

ORDER_FORMAT = re.compile(r"^#\d{6}$")
FAST_TIMEOUT = 14  # s: teto da app, abaixo dos 15 s exigidos; a cadeia inteira do gateway pode passar disso (ADR 0004)


def extract(ticket: TicketInput, llm: LLM) -> OrderData:
    data = json.loads(llm.complete("extract", "extract", ticket.text, timeout=FAST_TIMEOUT))
    order_number = data.get("order_number")
    if order_number is not None and not ORDER_FORMAT.match(order_number):
        raise HTTPException(status_code=502, detail="Número de pedido em formato inválido")
    return OrderData(ticket_id=ticket.ticket_id, order_number=order_number, product=data.get("product"))
