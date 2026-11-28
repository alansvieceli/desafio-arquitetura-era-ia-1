import openai

from .ports import LLMUnavailable

MAX_OUTPUT_TOKENS = 2000


class GatewayClient:
    """Único ponto que fala com o gateway; implementa o port `LLM`."""

    def __init__(self, url: str, api_key: str):
        # Retry só no gateway (RI-02): o SDK não repete.
        self._client = openai.OpenAI(base_url=f"{url}/v1", api_key=api_key, max_retries=0, timeout=30)

    def complete(self, capability: str, task: str, content: str) -> str:
        try:
            response = self._client.chat.completions.create(
                model=capability,
                max_tokens=MAX_OUTPUT_TOKENS,
                messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
            )
        except openai.OpenAIError as error:
            raise LLMUnavailable(str(error)) from error
        return response.choices[0].message.content
