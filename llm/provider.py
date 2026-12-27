from abc import ABC, abstractmethod
import time
import httpx
from llm.models import ChatResult, ProviderType


class LLMProvider(ABC):
    @abstractmethod
    async def generate(self, prompt: str, model: str, **kwargs) -> ChatResult:
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        ...


class OpenAIProvider(LLMProvider):
    def __init__(self, api_key: str, base_url: str):
        self.api_key = api_key
        self.base_url = base_url
        self._client = httpx.AsyncClient()

    async def generate(self, prompt: str, model: str, **kwargs) -> ChatResult:
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        payload = {"model": model, "messages": [{"role": "user", "content": prompt}]}
        start = time.perf_counter()
        response = await self._client.post(url, json=payload, headers=headers)
        latency_ms = (time.perf_counter() - start) * 1000
        data = response.json()
        choice = data["choices"][0]
        return ChatResult(
            text=choice["message"]["content"],
            model=data["model"],
            usage=data["usage"],
            finish_reason=choice["finish_reason"],
            latency_ms=latency_ms,
        )

    async def health_check(self) -> bool:
        try:
            response = await self._client.get(self.base_url)
            return response.status_code == 200
        except Exception:
            return False


class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: str, base_url: str):
        self.api_key = api_key
        self.base_url = base_url
        self._client = httpx.AsyncClient()

    async def generate(self, prompt: str, model: str, **kwargs) -> ChatResult:
        url = f"{self.base_url}/messages"
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        payload = {
            "model": model,
            "max_tokens": 4096,
            "messages": [{"role": "user", "content": prompt}],
        }
        start = time.perf_counter()
        response = await self._client.post(url, json=payload, headers=headers)
        latency_ms = (time.perf_counter() - start) * 1000
        data = response.json()
        return ChatResult(
            text=data["content"][0]["text"],
            model=data["model"],
            usage={
                "prompt_tokens": data["usage"]["input_tokens"],
                "completion_tokens": data["usage"]["output_tokens"],
            },
            finish_reason=data["stop_reason"],
            latency_ms=latency_ms,
        )

    async def health_check(self) -> bool:
        try:
            response = await self._client.get(self.base_url)
            return response.status_code == 200
        except Exception:
            return False