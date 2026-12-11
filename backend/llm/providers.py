from collections.abc import AsyncIterator
import json
import httpx

from backend.llm.base import BaseLLMProvider, GeneratedAnswer, LLMConfigurationError, LLMProviderError


class GeminiLLMProvider(BaseLLMProvider):
    provider_name = "gemini"

    def __init__(self, api_key: str | None, default_model: str = "gemini-2.5-flash") -> None:
        if not api_key or not api_key.strip():
            raise LLMConfigurationError("GEMINI_API_KEY is required for the gemini LLM provider")
        self.api_key = api_key.strip()
        self.default_model = default_model

    async def generate_measured(self, system_prompt: str, user_prompt: str) -> GeneratedAnswer:
        from google import genai
        from google.genai import types

        try:
            async with genai.Client(api_key=self.api_key).aio as client:
                response = await client.models.generate_content(
                    model=self.default_model, contents=user_prompt,
                    config=types.GenerateContentConfig(system_instruction=system_prompt, temperature=0, max_output_tokens=1200),
                )
                return GeneratedAnswer(response.text or "", getattr(response.usage_metadata, "total_token_count", None))
        except Exception as exc:
            raise LLMProviderError("Gemini evaluation request failed") from exc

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
    display_name = "OpenAI"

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

    async def generate_measured(self, system_prompt: str, user_prompt: str) -> GeneratedAnswer:
        from openai import AsyncOpenAI

        try:
            async with AsyncOpenAI(api_key=self.api_key, base_url=self.base_url) as client:
                response = await client.chat.completions.create(
                    model=self.default_model, max_completion_tokens=1200,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                )
                text = response.choices[0].message.content if response.choices else None
                return GeneratedAnswer(text or "", getattr(response.usage, "total_tokens", None))
        except Exception as exc:
            raise LLMProviderError(f"{self.display_name} evaluation request failed") from exc

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        from openai import AsyncOpenAI

        target_model = model or self.default_model
        client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url, max_retries=0)
        options = {}
        if self.provider_name == "groq" and target_model in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}:
            options["extra_body"] = {"reasoning_effort": "low", "include_reasoning": False}
        elif self.provider_name == "groq" and target_model == "qwen/qwen3.8-27b":
            options["extra_body"] = {"reasoning_effort": "low", "reasoning_format": "hidden"}
            options["max_completion_tokens"] = 1000
        try:
            stream = await client.chat.completions.create(
                model=target_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=temperature,
                stream=True,
                **options,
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
            status = getattr(exc, "status_code", None)
            message = f"{self.display_name} streaming failed"
            if status == 429:
                response = getattr(exc, "response", None)
                wait = response.headers.get("retry-after", "") if response is not None else ""
                message += " (HTTP 429 rate limit)."
                message += f" Try again in {wait} seconds." if wait.isdecimal() else " Wait briefly before retrying."
            elif status:
                message += f" (HTTP {status})"
            raise LLMProviderError(message) from exc
        finally:
            await client.close()


class GroqLLMProvider(OpenAILLMProvider):
    provider_name = "groq"
    display_name = "Groq"

    def __init__(self, api_key: str | None, default_model: str = "openai/gpt-oss-120b") -> None:
        if not api_key or not api_key.strip():
            raise LLMConfigurationError("GROQ_API_KEY is required for the groq LLM provider")
        super().__init__(api_key, default_model, base_url="https://api.groq.com/openai/v1")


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

    async def generate_measured(self, system_prompt: str, user_prompt: str) -> GeneratedAnswer:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(f"{self.base_url}/api/chat", json={
                    "model": self.default_model, "stream": False,
                    "options": {"temperature": 0, "num_predict": 1200},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                })
                response.raise_for_status()
                data = response.json()
                counts = [data.get("prompt_eval_count"), data.get("eval_count")]
                return GeneratedAnswer(data["message"]["content"], sum(counts) if all(type(n) is int for n in counts) else None)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise LLMProviderError("Ollama evaluation request failed") from exc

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
