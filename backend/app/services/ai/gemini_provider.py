import asyncio
import logging

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.services.ai.base_provider import (
    AIProvider,
    AIProviderConfigurationError,
    AIProviderError,
    AIProviderRateLimitError,
    AIProviderTimeoutError,
    AIResponse,
)

logger = logging.getLogger(__name__)


class GeminiProvider(AIProvider):
    """Google Gemini implementation of the provider-neutral AIProvider interface.

    This is the only module in the application that imports google-genai.
    """

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        default_timeout_seconds: float = 8.0,
    ) -> None:
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._default_timeout_seconds = default_timeout_seconds
        self._client: genai.Client | None = None

    @property
    def provider_name(self) -> str:
        return "gemini"

    def _get_client(self) -> genai.Client:
        if not self._api_key:
            raise AIProviderConfigurationError(
                "GEMINI_API_KEY is not configured."
            )
        if not self._model:
            raise AIProviderConfigurationError(
                "GEMINI_MODEL is not configured."
            )
        if self._client is None:
            self._client = genai.Client(api_key=self._api_key)
        return self._client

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
        client = self._get_client()
        timeout = (
            self._default_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )

        config_kwargs: dict[str, object] = {
            "system_instruction": system_prompt,
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
        }
        if json_mode:
            config_kwargs["response_mime_type"] = "application/json"

        config = types.GenerateContentConfig(**config_kwargs)

        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self._model,
                    contents=user_prompt,
                    config=config,
                ),
                timeout=timeout,
            )
        except TimeoutError as exc:
            logger.warning(
                "Gemini request timed out after %.2fs (model=%s)",
                timeout,
                self._model,
            )
            raise AIProviderTimeoutError(
                f"Gemini request timed out after {timeout:.2f}s"
            ) from exc
        except genai_errors.APIError as exc:
            code = getattr(exc, "code", None)
            if code == 429:
                logger.warning(
                    "Gemini rate limit reached (model=%s, code=429); backing off",
                    self._model,
                )
                raise AIProviderRateLimitError(
                    "Gemini API rate limit exceeded (429)"
                ) from exc
            logger.warning(
                "Gemini API error (model=%s, code=%s)",
                self._model,
                code if code is not None else "unknown",
            )
            raise AIProviderError("Gemini API request failed") from exc
        except Exception as exc:
            logger.warning(
                "Unexpected Gemini provider error (model=%s, error=%s)",
                self._model,
                type(exc).__name__,
            )
            raise AIProviderError("Gemini provider request failed") from exc

        text = (getattr(response, "text", None) or "").strip()
        if not text:
            raise AIProviderError("Gemini returned an empty response")

        return AIResponse(
            text=text,
            model=self._model,
            provider=self.provider_name,
        )

    async def aclose(self) -> None:
        if self._client is not None:
            aclose = getattr(self._client.aio, "aclose", None)
            if callable(aclose):
                try:
                    await aclose()
                except Exception:
                    logger.debug("Ignoring error while closing Gemini async client")
            self._client = None
