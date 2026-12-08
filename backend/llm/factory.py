from backend.core.config import Settings, get_settings
from backend.llm.base import BaseLLMProvider, LLMConfigurationError
from backend.llm.providers import GeminiLLMProvider, GroqLLMProvider, OllamaLLMProvider, OpenAILLMProvider


def create_llm_provider(
    provider_name: str | None = None,
    settings: Settings | None = None,
) -> BaseLLMProvider:
    cfg = settings or get_settings()
    selected = (provider_name or cfg.llm_provider).strip().lower()
    if selected == "groq":
        return GroqLLMProvider(api_key=cfg.groq_api_key, default_model=cfg.groq_model)
    if selected == "gemini":
        return GeminiLLMProvider(api_key=cfg.gemini_api_key, default_model=cfg.gemini_model)
    if selected == "openai":
        return OpenAILLMProvider(
            api_key=cfg.openai_api_key,
            default_model=cfg.openai_model,
            base_url=cfg.openai_base_url,
        )
    if selected == "ollama":
        return OllamaLLMProvider(base_url=cfg.ollama_base_url, default_model=cfg.ollama_model)
    raise LLMConfigurationError(f"Unsupported LLM provider: {selected}")
