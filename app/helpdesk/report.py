import json
from datetime import date, datetime

from fastapi import HTTPException

from .ports import LLM
from .schemas import PeriodInput, Topic, TopicsReport

TICKETS_FILE = "/data/tickets.jsonl"
TICKETS_PER_CALL = 150


def in_period(start: date, end: date) -> list[dict]:
    selected = []
    with open(TICKETS_FILE, encoding="utf-8") as file:
        for line in file:
            ticket = json.loads(line)
            day = datetime.fromisoformat(ticket["created_at"]).date()
            if start <= day <= end:
                selected.append(ticket)
    return selected


def topics(period: PeriodInput, llm: LLM) -> TopicsReport:
    if period.start > period.end:
        raise HTTPException(status_code=422, detail="A data inicial é posterior à data final")

    selected = in_period(period.start, period.end)

    # O mês inteiro não cabe numa chamada: processa em lotes, um depois do outro.
    totals: dict[str, dict] = {}
    for first in range(0, len(selected), TICKETS_PER_CALL):
        batch = selected[first:first + TICKETS_PER_CALL]
        content = "\n".join(f"[{t['id']}] {t['text']}" for t in batch)
        answer = json.loads(llm.complete("topics", "topics", content))
        for item in answer["topics"]:
            current = totals.setdefault(item["topic"], {"count": 0, "examples": []})
            current["count"] += item["count"]
            current["examples"] = (current["examples"] + item["examples"])[:3]

    items = [Topic(topic=name, **data) for name, data in totals.items()]
    items.sort(key=lambda t: (-t.count, t.topic))
    return TopicsReport(start=period.start, end=period.end, total_tickets=len(selected), topics=items)
