import json

from fastapi import HTTPException

from .ports import LLM
from .schemas import Classification, TicketInput

CATEGORIES = {"delivery", "payment", "exchange_return", "product_defect", "other"}
PRIORITIES = {"low", "medium", "high"}
FAST_TIMEOUT = 14  # s: < ~18 s do pior caso primário+alt no gateway (RI-02)


def classify(ticket: TicketInput, llm: LLM) -> Classification:
    data = json.loads(llm.complete("classify", "classify", ticket.text, timeout=FAST_TIMEOUT))
    if data.get("category") not in CATEGORIES or data.get("priority") not in PRIORITIES:
        raise HTTPException(status_code=502, detail="Classificação fora dos valores permitidos")
    return Classification(ticket_id=ticket.ticket_id, **data)
