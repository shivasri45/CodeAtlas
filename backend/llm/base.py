from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GeneratedAnswer:
    text: str
    total_tokens: int | None = None


class LLMConfigurationError(ValueError):
    pass


class LLMProviderError(RuntimeError):
    pass


class BaseLLMProvider(ABC):
    provider_name: str
    default_model: str

    @abstractmethod
    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        raise NotImplementedError

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        chunks: list[str] = []
        async for token in self.stream_chat(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
            temperature=temperature,
        ):
            chunks.append(token)
        return "".join(chunks)

    async def generate_measured(self, system_prompt: str, user_prompt: str) -> GeneratedAnswer:
        return GeneratedAnswer(await self.generate(system_prompt, user_prompt))
