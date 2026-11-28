from typing import Iterator

import openai

from .ports import LLMUnavailable

MAX_OUTPUT_TOKENS = 2000
STREAM_TIMEOUT = 25


class GatewayClient:
    """Único ponto que fala com o gateway; implementa o port `LLM`."""

    def __init__(self, url: str, api_key: str):
        # Retry só no gateway (ADR 0004): o SDK não repete.
        self._client = openai.OpenAI(base_url=f"{url}/v1", api_key=api_key, max_retries=0, timeout=30)

    def _create(self, capability, task, content, **options):
        return self._client.chat.completions.create(
            model=capability,
            max_tokens=MAX_OUTPUT_TOKENS,
            messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
            **options,
        )

    def complete(self, capability: str, task: str, content: str, timeout: float | None = None) -> str:
        try:
            response = self._create(capability, task, content, timeout=timeout or openai.NOT_GIVEN)
        except openai.OpenAIError as error:
            raise LLMUnavailable(str(error)) from error
        return response.choices[0].message.content

    def stream(self, capability: str, task: str, content: str) -> Iterator[str]:
        try:
            # timeout < 30 s da borda: o erro tem de sair como evento antes do corte do nginx.
            # Vale por leitura (SDK): o 1º byte só chega com o 1º chunk, sem keepalive do gateway.
            with self._create(capability, task, content, stream=True, timeout=STREAM_TIMEOUT) as s:
                for chunk in s:
                    if chunk.choices and chunk.choices[0].delta.content:
                        yield chunk.choices[0].delta.content
        except openai.OpenAIError as error:  # inclui o evento `data: {"error"}` mid-stream
            raise LLMUnavailable(str(error)) from error
