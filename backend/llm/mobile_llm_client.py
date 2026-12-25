from __future__ import annotations

from typing import Any, Iterator

import httpx
from openai import APIError, OpenAI, Timeout

from backend.config import get_settings


class MobileLLM:
    """Client wrapper for the llama.cpp OpenAI-compatible server on the Note 9."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.mobile_llm_url).rstrip("/")
        self.model = model or settings.mobile_llm_model
        self.timeout = timeout if timeout is not None else settings.mobile_llm_timeout
        self.client = OpenAI(
            base_url=self.base_url,
            api_key="not-needed",
            timeout=Timeout(self.timeout, connect=3.0),
            max_retries=0,
        )

    def set_base_url(self, new_url: str) -> str:
        """Update the Note 9 server URL live without restarting FastAPI."""
        cleaned = new_url.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("LLM URL must start with http:// or https://")
        if not cleaned.endswith("/v1"):
            cleaned = f"{cleaned}/v1"
        self.base_url = cleaned
        self.client = OpenAI(
            base_url=self.base_url,
            api_key="not-needed",
            timeout=Timeout(self.timeout, connect=3.0),
            max_retries=0,
        )
        return self.base_url

    def stream(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 300,
        temperature: float = 0.7,
    ) -> Iterator[str]:
        """Stream chat completion tokens from the phone server."""
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            stream=True,
        )

        def generate() -> Iterator[str]:
            try:
                for chunk in response:
                    content = chunk.choices[0].delta.content
                    if content:
                        yield content
            finally:
                response.close()

        return generate()

    def complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 256,
        temperature: float = 0.1,
        json_mode: bool = False,
    ) -> str:
        """Run a non-streaming completion, falling back cleanly if json_mode is unsupported."""
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        try:
            response = self.client.chat.completions.create(**kwargs)
        except APIError:
            if not json_mode:
                raise
            kwargs.pop("response_format", None)
            response = self.client.chat.completions.create(**kwargs)

        return (response.choices[0].message.content or "").strip()

    def check_health(self, timeout: float = 3.0) -> dict[str, Any]:
        """Probe the Note 9 llama.cpp server without blocking for the full generation timeout."""
        models_url = f"{self.base_url}/models"
        try:
            with httpx.Client(timeout=timeout) as http:
                resp = http.get(models_url)
                resp.raise_for_status()
                return {
                    "reachable": True,
                    "url": self.base_url,
                    "status_code": resp.status_code,
                    "data": resp.json(),
                }
        except Exception as exc:
            return {
                "reachable": False,
                "url": self.base_url,
                "error": str(exc),
            }
