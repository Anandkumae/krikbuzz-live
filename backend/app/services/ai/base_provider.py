from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.core.config import Settings, settings


class AIProviderError(Exception):
    """Base error raised by AI provider implementations."""


class AIProviderTimeoutError(AIProviderError):
    """Raised when an AI provider request exceeds its configured timeout."""


class AIProviderRateLimitError(AIProviderError):
    """Raised when an AI provider returns HTTP 429 / quota exhausted."""

    def __init__(self, message: str, *, retry_after_seconds: float = 60.0) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class AIProviderConfigurationError(AIProviderError):
    """Raised when an AI provider is missing required configuration or unsupported."""


@dataclass(frozen=True, slots=True)
class AIResponse:
    text: str
    model: str
    provider: str


class AIProvider(ABC):
    """Provider-neutral interface for LLM integrations (Gemini, Groq, OpenRouter)."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Short identifier for the provider implementation."""

    @abstractmethod
    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_output_tokens: int = 256,
        timeout_seconds: float | None = None,
        json_mode: bool = False,
    ) -> AIResponse:
        """Generate text from a system prompt and user prompt with a timeout."""

    async def aclose(self) -> None:
        """Release any underlying HTTP/SDK resources."""


SUPPORTED_FUTURE_PROVIDERS = ("groq", "openrouter")


def get_ai_provider(config: Settings | None = None) -> AIProvider:
    """Create the configured AI provider implementation without leaking SDK details."""
    cfg = config or settings
    provider_name = cfg.ai_provider.strip().lower()

    if provider_name == "gemini":
        from app.services.ai.gemini_provider import GeminiProvider

        api_key = (
            cfg.gemini_api_key.get_secret_value().strip()
            if cfg.gemini_api_key is not None
            else ""
        )
        return GeminiProvider(
            api_key=api_key,
            model=cfg.gemini_model,
            default_timeout_seconds=cfg.ai_timeout_seconds,
        )

    if provider_name in SUPPORTED_FUTURE_PROVIDERS:
        raise AIProviderConfigurationError(
            f"AI provider {provider_name!r} is planned for future support and not yet implemented."
        )

    raise AIProviderConfigurationError(
        f"Unsupported AI provider {provider_name!r}. Supported: 'gemini'."
    )
