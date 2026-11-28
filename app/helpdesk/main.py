import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import classification, extraction, report, suggestion
from .gateway_client import GatewayClient
from .ports import LLMUnavailable
from .schemas import (Classification, OrderData, PeriodInput, ReplySuggestion, TicketInput,
                      TopicsReport)

app = FastAPI(title="Helpdesk")
llm = GatewayClient(os.environ["GATEWAY_URL"], os.environ["GATEWAY_API_KEY"])


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/tickets/classification")
def classify_ticket(ticket: TicketInput) -> Classification:
    return classification.classify(ticket, llm)


@app.post("/tickets/reply-suggestion")
def suggest_reply(ticket: TicketInput) -> ReplySuggestion:
    return suggestion.suggest(ticket, llm)


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, llm)


@app.post("/reports/topics")
def topics_report(period: PeriodInput) -> TopicsReport:
    return report.topics(period, llm)


@app.exception_handler(LLMUnavailable)
def llm_unavailable(request: Request, error: LLMUnavailable):
    # Não repassa o corpo de erro do gateway (expõe Model Group e fallbacks).
    return JSONResponse(status_code=503, content={"detail": "Serviço de IA indisponível"})
