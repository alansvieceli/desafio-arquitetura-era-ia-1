from typing import Iterator

from .ports import LLM
from .schemas import TicketInput


def suggest_stream(ticket: TicketInput, llm: LLM) -> Iterator[str]:
    return llm.stream("suggest", "suggest", ticket.text)
