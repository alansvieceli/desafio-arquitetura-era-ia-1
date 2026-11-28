from .ports import LLM
from .schemas import ReplySuggestion, TicketInput


def suggest(ticket: TicketInput, llm: LLM) -> ReplySuggestion:
    text = llm.complete("suggest", "suggest", ticket.text)
    return ReplySuggestion(ticket_id=ticket.ticket_id, suggestion=text)
