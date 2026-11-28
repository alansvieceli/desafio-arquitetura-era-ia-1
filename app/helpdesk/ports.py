from typing import Protocol


class LLMUnavailable(Exception):
    """O gateway não conseguiu atender a chamada."""


class LLM(Protocol):
    def complete(self, capability: str, task: str, content: str) -> str: ...
