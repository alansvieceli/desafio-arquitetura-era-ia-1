import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime

from fastapi import HTTPException

from .ports import LLM, LLMUnavailable
from .schemas import PeriodInput, Topic, TopicsReport

TICKETS_FILE = "/data/tickets.jsonl"
TICKETS_PER_CALL = 150
MAX_WORKERS = 34  # 5000 tickets / 150 = 34 lotes: todos em paralelo
DEADLINE = 50  # s: prazo total do job
# Limitação declarada: jobs só em memória, sem expiração; somem no restart e não valem com >1 processo (ADR 0003).
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()  # a thread do job escreve, o polling lê: toda escrita/leitura do job passa por aqui
# Cadeia de tempo de um lote (ADR 0004): topics 14 s x 2 tentativas + 1 s de backoff = 29 s por destino.
# Com 1 destino lento (29 s + fallback normal) cabe em TOPICS_TIMEOUT. Com os 2 em timeout o pior caso
# passa de 45 s (3 destinos x 29 s): o cliente estoura e o job falha (ou DEADLINE de 50 s), sempre explícito.
TOPICS_TIMEOUT = 45  # s: por chamada, acima da cadeia do gateway (senão o fallback nunca roda)


def _set(job: dict, **fields) -> None:
    with LOCK:
        job.update(fields)


def in_period(start: date, end: date) -> list[dict]:
    selected = []
    with open(TICKETS_FILE, encoding="utf-8") as file:
        for line in file:
            ticket = json.loads(line)
            day = datetime.fromisoformat(ticket["created_at"]).date()
            if start <= day <= end:
                selected.append(ticket)
    return selected


def _merge(answers: list[dict], period: PeriodInput, total_tickets: int) -> TopicsReport:
    totals: dict[str, dict] = {}
    for answer in answers:  # na ordem dos lotes: exemplos e desempates iguais aos da v1
        for item in answer["topics"]:
            current = totals.setdefault(item["topic"], {"count": 0, "examples": []})
            current["count"] += item["count"]
            current["examples"] = (current["examples"] + item["examples"])[:3]
    items = [Topic(topic=name, **data) for name, data in totals.items()]
    items.sort(key=lambda t: (-t.count, t.topic))
    return TopicsReport(start=period.start, end=period.end, total_tickets=total_tickets, topics=items)


def _ask(llm: LLM, batch: list[dict]) -> dict:
    content = "\n".join(f"[{t['id']}] {t['text']}" for t in batch)
    return json.loads(llm.complete("topics", "topics", content, timeout=TOPICS_TIMEOUT))


def _run(job: dict, period: PeriodInput, llm: LLM) -> None:
    pool = ThreadPoolExecutor(max_workers=MAX_WORKERS)
    try:
        selected = in_period(period.start, period.end)
        batches = [selected[i:i + TICKETS_PER_CALL] for i in range(0, len(selected), TICKETS_PER_CALL)]
        _set(job, state="running", progress=f"0/{len(batches)}")
        futures = {pool.submit(_ask, llm, b): n for n, b in enumerate(batches)}
        answers: list = [None] * len(batches)
        for done, future in enumerate(as_completed(futures, timeout=DEADLINE), 1):
            answers[futures[future]] = future.result()  # 1ª falha levanta e cai no except
            _set(job, progress=f"{done}/{len(batches)}")
        _set(job, result=_merge(answers, period, len(selected)), state="done")
    except TimeoutError:
        _set(job, state="failed", reason=f"Prazo de {DEADLINE} s excedido")
    except LLMUnavailable:
        _set(job, state="failed", reason="Serviço de IA indisponível")
    except Exception:
        _set(job, state="failed", reason="Falha ao processar o relatório")
    finally:
        # Não cancela chamadas já em curso no provider (fora de escopo); terminam pelo timeout do SDK.
        pool.shutdown(wait=False, cancel_futures=True)


def start(period: PeriodInput, llm: LLM) -> str:
    """Valida o período, registra o job e dispara a thread; devolve o id."""
    if period.start > period.end:
        raise HTTPException(status_code=422, detail="A data inicial é posterior à data final")
    job_id = uuid.uuid4().hex
    JOBS[job_id] = {"state": "pending"}
    threading.Thread(target=_run, args=(JOBS[job_id], period, llm), daemon=True).start()
    return job_id


def status(job_id: str) -> dict:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    with LOCK:
        return {k: v for k, v in job.items() if k != "result"}


def result(job_id: str) -> TopicsReport:
    state = status(job_id)
    if state["state"] != "done":
        raise HTTPException(status_code=409, detail=f"Relatório não está pronto (state={state['state']})")
    return JOBS[job_id]["result"]
