import json
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import classification, extraction, report, suggestion
from .gateway_client import GatewayClient
from .ports import LLMUnavailable
from .schemas import Classification, OrderData, PeriodInput, TicketInput, TopicsReport

app = FastAPI(title="Helpdesk")
llm = GatewayClient(os.environ["GATEWAY_URL"], os.environ["GATEWAY_API_KEY"])


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/tickets/classification")
def classify_ticket(ticket: TicketInput) -> Classification:
    return classification.classify(ticket, llm)


@app.post("/tickets/reply-suggestion")
def suggest_reply(ticket: TicketInput):
    async def events():
        stream = suggestion.suggest_stream(ticket, llm)
        try:
            while (chunk := await run_in_threadpool(next, stream, None)) is not None:
                yield f"data: {json.dumps({'chunk': chunk})}\n\n"
        except LLMUnavailable:  # 200 já enviado: o erro vira evento, sem corpo do gateway
            body = {"ticket_id": ticket.ticket_id, "message": "Serviço de IA indisponível"}
            yield f"event: error\ndata: {json.dumps(body)}\n\n"
            return
        finally:
            # Desconexão cancela a task e fecha a conexão com o gateway entre chunks. Se ocorrer
            # na espera do 1º byte, só vale quando o next() retorna (até STREAM_TIMEOUT = 25 s).
            stream.close()
        yield f"event: end\ndata: {json.dumps({'ticket_id': ticket.ticket_id})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"})


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, llm)


@app.post("/reports/topics")
def topics_report(period: PeriodInput):
    job_id = report.start(period, llm)
    return JSONResponse(status_code=202, content={"id": job_id, "state": "pending"},
                        headers={"Location": f"/reports/topics/status/{job_id}", "Retry-After": "5"})


@app.get("/reports/topics/status/{job_id}")
def topics_status(job_id: str):
    state = report.status(job_id)
    if state["state"] == "done":
        return RedirectResponse(f"/reports/topics/{job_id}", status_code=303)
    return state


@app.get("/reports/topics/{job_id}")
def topics_result(job_id: str) -> TopicsReport:
    return report.result(job_id)


@app.exception_handler(LLMUnavailable)
def llm_unavailable(request: Request, error: LLMUnavailable):
    # Não repassa o corpo de erro do gateway (expõe Model Group e fallbacks).
    return JSONResponse(status_code=503, content={"detail": "Serviço de IA indisponível"})
