from typing import Iterator, Protocol


class LLMUnavailable(Exception):
    """O gateway não conseguiu atender a chamada."""


class LLM(Protocol):
    def complete(self, capability: str, task: str, content: str, timeout: float | None = None) -> str: ...

    def stream(self, capability: str, task: str, content: str) -> Iterator[str]: ...
