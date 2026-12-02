from collections.abc import AsyncIterator
import json
import httpx

from backend.llm.base import BaseLLMProvider, LLMConfigurationError, LLMProviderError


class GeminiLLMProvider(BaseLLMProvider):
    provider_name = "gemini"

    def __init__(self, api_key: str | None, default_model: str = "gemini-2.5-flash") -> None:
        if not api_key or not api_key.strip():
            raise LLMConfigurationError("GEMINI_API_KEY is required for the gemini LLM provider")
        self.api_key = api_key.strip()
        self.default_model = default_model

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        from google import genai
        from google.genai import types

        target_model = model or self.default_model
        try:
            client = genai.Client(api_key=self.api_key)
            stream = await client.aio.models.generate_content_stream(
                model=target_model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=temperature,
                ),
            )
            async for chunk in stream:
                text = getattr(chunk, "text", None)
                if text:
                    yield text
        except LLMConfigurationError:
            raise
        except Exception as exc:
            raise LLMProviderError(f"Gemini streaming failed: {exc}") from exc


class OpenAILLMProvider(BaseLLMProvider):
    provider_name = "openai"

    def __init__(
        self,
        api_key: str | None,
        default_model: str = "gpt-4o-mini",
        base_url: str | None = None,
    ) -> None:
        if (not api_key or not api_key.strip()) and not base_url:
            raise LLMConfigurationError("OPENAI_API_KEY is required for the openai LLM provider")
        self.api_key = (api_key or "not-required").strip()
        self.default_model = default_model
        self.base_url = base_url.strip() if base_url and base_url.strip() else None

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        from openai import AsyncOpenAI

        target_model = model or self.default_model
        client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url)
        try:
            stream = await client.chat.completions.create(
                model=target_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=temperature,
                stream=True,
            )
            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                content = getattr(delta, "content", None)
                if content:
                    yield content
        except LLMConfigurationError:
            raise
        except Exception as exc:
            raise LLMProviderError(f"OpenAI streaming failed: {exc}") from exc
        finally:
            await client.close()


class OllamaLLMProvider(BaseLLMProvider):
    provider_name = "ollama"

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        default_model: str = "llama3.1",
        timeout_seconds: float = 120.0,
    ) -> None:
        cleaned = base_url.strip().rstrip("/")
        if not cleaned:
            raise LLMConfigurationError("OLLAMA_BASE_URL is required for the ollama LLM provider")
        self.base_url = cleaned
        self.default_model = default_model
        self.timeout_seconds = timeout_seconds

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        target_model = model or self.default_model
        payload = {
            "model": target_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": True,
            "options": {"temperature": temperature},
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        raise LLMProviderError(
                            f"Ollama returned HTTP {resp.status_code}: {body.decode('utf-8', errors='replace')}"
                        )
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        data = json.loads(line)
                        if data.get("error"):
                            raise LLMProviderError(f"Ollama error: {data['error']}")
                        msg = data.get("message") or {}
                        content = msg.get("content")
                        if content:
                            yield content
        except LLMProviderError:
            raise
        except Exception as exc:
            raise LLMProviderError(f"Ollama streaming failed: {exc}") from exc
