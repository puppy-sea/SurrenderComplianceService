from abc import ABC, abstractmethod
import time
import httpx
from llm.models import ChatResult, ProviderType


# ─── Exception hierarchy (P0 fix 3) ───

class ProviderError(Exception):
    """Base exception for all provider errors."""


class ProviderRetryableError(ProviderError):
    """Retryable error — caller should retry with backoff (e.g., 429 rate limit)."""


class ProviderFatalError(ProviderError):
    """Fatal error — do not retry (e.g., 401/403 auth failure)."""


class ProviderUnavailableError(ProviderError):
    """Service temporarily unavailable (e.g., 5xx, timeout, network error)."""


class MalformedResponseError(ProviderError):
    """Response parsing failed — missing fields, bad JSON, empty choices."""


# ─── Base class ───

class LLMProvider(ABC):
    """Abstract base for LLM providers.

    P0 fix 1: __init__ moved here from subclasses (was duplicated).
    P0 fix 2: health_check moved here as concrete method (was duplicated).
    P0 fix 5: httpx.Timeout set (connect=10s, read=30s) + close() method.
    """

    def __init__(self, api_key: str, base_url: str):
        self.api_key = api_key
        self.base_url = base_url
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=None, pool=None)
        )

    @abstractmethod
    async def generate(self, prompt: str, model: str, **kwargs) -> ChatResult:
        """Generate a completion.  Subclasses must implement."""
        ...

    async def health_check(self) -> bool:
        """Check whether the provider's base URL responds with 200.

        Simple GET — no caching (P0 fix 6: caching is the Gateway's job).
        """
        try:
            response = await self._client.get(self.base_url)
            return response.status_code == 200
        except Exception:
            return False

    async def close(self):
        """Release the underlying httpx client."""
        await self._client.aclose()


# ─── OpenAI ───

class OpenAIProvider(LLMProvider):
    """OpenAI-compatible chat completions provider."""

    async def generate(self, prompt: str, model: str, **kwargs) -> ChatResult:
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        payload = {"model": model, "messages": [{"role": "user", "content": prompt}]}
        start = time.perf_counter()
        try:
            response = await self._client.post(url, json=payload, headers=headers)
            latency_ms = (time.perf_counter() - start) * 1000

            # P0 fix 3: classify HTTP errors into typed exceptions
            if response.status_code >= 400:
                if response.status_code == 429:
                    raise ProviderRetryableError(
                        f"OpenAI rate limited (429) for model {model}"
                    )
                if response.status_code in (401, 403):
                    raise ProviderFatalError(
                        f"OpenAI auth error ({response.status_code})"
                    )
                if response.status_code >= 500:
                    raise ProviderUnavailableError(
                        f"OpenAI server error ({response.status_code})"
                    )
                raise ProviderUnavailableError(
                    f"OpenAI unexpected HTTP {response.status_code}"
                )

            data = response.json()
            choice = data["choices"][0]
            return ChatResult(
                text=choice["message"]["content"],
                model=data["model"],
                usage=data["usage"],
                finish_reason=choice["finish_reason"],
                latency_ms=latency_ms,
                provider="openai",          # P0 fix 4
            )
        except ProviderError:
            raise
        except httpx.TimeoutException as e:
            raise ProviderUnavailableError(
                f"OpenAI request timed out for model {model}"
            ) from e
        except (KeyError, IndexError) as e:
            raise MalformedResponseError(
                f"OpenAI response missing expected field: {e}"
            ) from e
        except Exception as e:
            raise ProviderUnavailableError(
                f"OpenAI unexpected error: {e}"
            ) from e


# ─── Anthropic ───

class AnthropicProvider(LLMProvider):
    """Anthropic Messages API provider."""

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
        try:
            response = await self._client.post(url, json=payload, headers=headers)
            latency_ms = (time.perf_counter() - start) * 1000

            # P0 fix 3: classify HTTP errors into typed exceptions
            if response.status_code >= 400:
                if response.status_code == 429:
                    raise ProviderRetryableError(
                        f"Anthropic rate limited (429) for model {model}"
                    )
                if response.status_code in (401, 403):
                    raise ProviderFatalError(
                        f"Anthropic auth error ({response.status_code})"
                    )
                if response.status_code >= 500:
                    raise ProviderUnavailableError(
                        f"Anthropic server error ({response.status_code})"
                    )
                raise ProviderUnavailableError(
                    f"Anthropic unexpected HTTP {response.status_code}"
                )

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
                provider="anthropic",       # P0 fix 4
            )
        except ProviderError:
            raise
        except httpx.TimeoutException as e:
            raise ProviderUnavailableError(
                f"Anthropic request timed out for model {model}"
            ) from e
        except (KeyError, IndexError) as e:
            raise MalformedResponseError(
                f"Anthropic response missing expected field: {e}"
            ) from e
        except Exception as e:
            raise ProviderUnavailableError(
                f"Anthropic unexpected error: {e}"
            ) from e