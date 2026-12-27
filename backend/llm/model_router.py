from __future__ import annotations

import json
from typing import Any, Iterator

from openai import OpenAI

from backend.config import get_settings
from backend.llm.mobile_llm_client import MobileLLM


PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "groq": {
        "url": "https://api.groq.com/openai/v1",
        "model": "qwen/qwen3.8-27b",
    },
    "gemini": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-3.1-flash-lite",
    },
}

DEFAULT_MODEL_CATALOG: dict[str, list[str]] = {
    "groq": [
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "allam-2-7b",
    ],
    "gemini": [
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash",
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-3.1-pro-preview",
        "gemma-4-31b-it",
    ],
}

_EXCLUDED_MODEL_KEYWORDS = (
    "whisper",
    "orpheus",
    "guard",
    "tts",
    "image",
    "banana",
    "embedding",
)


class ModelRouter:
    """Routes fast/private prompts to Note 9 and complex planning/writing to Smart LLM with key failover."""

    def __init__(
        self,
        local_llm: MobileLLM,
        smart_url: str | None = None,
        smart_model: str | None = None,
        smart_api_key: str | None = None,
    ) -> None:
        settings = get_settings()
        self.local = local_llm

        resolved_url = (smart_url if smart_url is not None else settings.smart_llm_url).strip().rstrip("/")
        resolved_model = (smart_model if smart_model is not None else settings.smart_llm_model).strip()
        resolved_key = (smart_api_key if smart_api_key is not None else settings.smart_llm_api_key).strip()

        gemini_keys = settings.resolved_gemini_keys()
        groq_keys = settings.resolved_groq_keys()

        if not resolved_url and not resolved_key:
            if groq_keys:
                resolved_url = PROVIDER_PRESETS["groq"]["url"]
                resolved_model = resolved_model or PROVIDER_PRESETS["groq"]["model"]
                resolved_key = groq_keys[0]
            elif gemini_keys:
                resolved_url = PROVIDER_PRESETS["gemini"]["url"]
                resolved_model = resolved_model or PROVIDER_PRESETS["gemini"]["model"]
                resolved_key = gemini_keys[0]

        self.smart_url = resolved_url
        self.smart_model = resolved_model
        self.smart_api_key = resolved_key
        self._smart_client: OpenAI | None = None
        self._catalog_cache: dict[str, list[str]] | None = None
        self._rebuild_smart_client()

    def _rebuild_smart_client(self) -> None:
        if self.smart_url and self.smart_model:
            self._smart_client = OpenAI(
                base_url=self.smart_url,
                api_key=self.smart_api_key or "not-needed",
                timeout=60.0,
                max_retries=1,
            )
        else:
            self._smart_client = None

    @property
    def smart_enabled(self) -> bool:
        return self._smart_client is not None

    def _resolve_provider_key(self, provider: str) -> str:
        settings = get_settings()
        p = provider.strip().lower()
        if p == "groq":
            keys = settings.resolved_groq_keys()
            return keys[0] if keys else ""
        if p == "gemini":
            keys = settings.resolved_gemini_keys()
            return keys[0] if keys else ""
        return ""

    def list_available_models(self, refresh: bool = False) -> dict[str, list[str]]:
        """Return selectable chat models per provider (live-queried when keys exist, else curated defaults)."""
        if self._catalog_cache is not None and not refresh:
            return self._catalog_cache

        catalog: dict[str, list[str]] = {
            "local": [self.local.model.split("/")[-1].split("\\")[-1]],
            "groq": list(DEFAULT_MODEL_CATALOG["groq"]),
            "gemini": list(DEFAULT_MODEL_CATALOG["gemini"]),
        }

        for prov in ("groq", "gemini"):
            key = self._resolve_provider_key(prov)
            if not key:
                continue
            try:
                client = OpenAI(
                    base_url=PROVIDER_PRESETS[prov]["url"],
                    api_key=key,
                    timeout=4.0,
                    max_retries=0,
                )
                raw_ids = [
                    str(m.id).removeprefix("models/")
                    for m in client.models.list().data
                ]
                filtered = [
                    mid
                    for mid in raw_ids
                    if not any(bad in mid.lower() for bad in _EXCLUDED_MODEL_KEYWORDS)
                ]
                if filtered:
                    # Keep preset default at the front if available
                    preferred = PROVIDER_PRESETS[prov]["model"]
                    ordered = ([preferred] if preferred in filtered else []) + [
                        m for m in filtered if m != preferred
                    ]
                    catalog[prov] = ordered[:20]
            except Exception:
                pass

        self._catalog_cache = catalog
        return catalog

    def configure_smart(
        self,
        url: str,
        model: str,
        api_key: str = "",
        provider: str = "",
    ) -> dict[str, Any]:
        preset = PROVIDER_PRESETS.get(provider.strip().lower())
        cleaned_url = (url or (preset["url"] if preset else "")).strip().rstrip("/")
        cleaned_model = (model or (preset["model"] if preset else "")).strip()

        if cleaned_url and not cleaned_url.startswith(("http://", "https://")):
            raise ValueError("Smart LLM URL must start with http:// or https://")

        self.smart_url = cleaned_url
        self.smart_model = cleaned_model
        if api_key.strip():
            self.smart_api_key = api_key.strip()
        elif preset is not None:
            env_key = self._resolve_provider_key(provider)
            if env_key:
                self.smart_api_key = env_key

        if not cleaned_url or not cleaned_model:
            self.smart_url = ""
            self.smart_model = ""
            self.smart_api_key = ""
        self._rebuild_smart_client()
        return self.status()

    def status(self) -> dict[str, Any]:
        provider = "local"
        if self.smart_enabled:
            if "groq.com" in self.smart_url:
                provider = "groq"
            elif "generativelanguage.googleapis.com" in self.smart_url:
                provider = "gemini"
            else:
                provider = "custom"
        return {
            "mode": "hybrid" if self.smart_enabled else "local_only",
            "provider": provider,
            "local_url": self.local.base_url,
            "local_model": self.local.model,
            "smart_enabled": self.smart_enabled,
            "smart_url": self.smart_url,
            "smart_model": self.smart_model,
            "presets": PROVIDER_PRESETS,
        }

    def _candidate_clients(self) -> list[tuple[OpenAI, str]]:
        """Build ordered smart-tier candidates with multi-key rotation and cross-provider failover."""
        candidates: list[tuple[OpenAI, str]] = []
        if self._smart_client is not None:
            candidates.append((self._smart_client, self.smart_model))

        settings = get_settings()
        groq_keys = settings.resolved_groq_keys()
        gemini_keys = settings.resolved_gemini_keys()

        if "groq.com" in self.smart_url:
            for k in groq_keys:
                if k != self.smart_api_key:
                    candidates.append(
                        (
                            OpenAI(base_url=self.smart_url, api_key=k, timeout=60.0, max_retries=1),
                            self.smart_model,
                        )
                    )
            for gk in gemini_keys:
                candidates.append(
                    (
                        OpenAI(
                            base_url=PROVIDER_PRESETS["gemini"]["url"],
                            api_key=gk,
                            timeout=60.0,
                            max_retries=1,
                        ),
                        PROVIDER_PRESETS["gemini"]["model"],
                    )
                )
        elif "generativelanguage.googleapis.com" in self.smart_url:
            for gk in gemini_keys:
                if gk != self.smart_api_key:
                    candidates.append(
                        (
                            OpenAI(base_url=self.smart_url, api_key=gk, timeout=60.0, max_retries=1),
                            self.smart_model,
                        )
                    )
            for k in groq_keys:
                candidates.append(
                    (
                        OpenAI(
                            base_url=PROVIDER_PRESETS["groq"]["url"],
                            api_key=k,
                            timeout=60.0,
                            max_retries=1,
                        ),
                        PROVIDER_PRESETS["groq"]["model"],
                    )
                )
        return candidates

    def complete_with_meta(
        self,
        tier: str,
        messages: list[dict[str, str]],
        max_tokens: int = 240,
        temperature: float = 0.1,
        json_mode: bool = False,
    ) -> tuple[str, str]:
        """Execute completion and return (text, 'provider · model' label)."""
        if tier == "smart" and self._smart_client is not None:
            for client, model_name in self._candidate_clients():
                label_provider = (
                    "gemini"
                    if "generativelanguage.googleapis.com" in str(client.base_url)
                    else ("groq" if "groq.com" in str(client.base_url) else "smart")
                )
                kwargs: dict[str, Any] = {
                    "model": model_name,
                    "messages": messages,
                    "max_tokens": max(max_tokens, 1024),
                    "temperature": temperature,
                    "stream": False,
                }
                if json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                try:
                    resp = client.chat.completions.create(**kwargs)
                    return (resp.choices[0].message.content or "").strip(), f"{label_provider} · {model_name}"
                except Exception:
                    if json_mode:
                        kwargs.pop("response_format", None)
                        try:
                            resp = client.chat.completions.create(**kwargs)
                            return (resp.choices[0].message.content or "").strip(), f"{label_provider} · {model_name}"
                        except Exception:
                            continue

        text = self.local.complete(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
        )
        local_name = self.local.model.split("/")[-1].split("\\")[-1]
        return text, f"note9 · {local_name}"

    def complete_with_tools(
        self,
        tier: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int = 420,
        temperature: float = 0.1,
    ) -> dict[str, Any] | None:
        """Execute native OpenAI/Groq/Gemini function calling on cloud models, or None on failure."""
        if tier != "smart" or self._smart_client is None or not tools:
            return None

        for client, model_name in self._candidate_clients():
            label_provider = (
                "gemini"
                if "generativelanguage.googleapis.com" in str(client.base_url)
                else ("groq" if "groq.com" in str(client.base_url) else "smart")
            )
            try:
                resp = client.chat.completions.create(
                    model=model_name,
                    messages=messages,
                    tools=tools,
                    tool_choice="auto",
                    max_tokens=max(max_tokens, 1024),
                    temperature=temperature,
                    stream=False,
                )
                msg = resp.choices[0].message
                parsed_calls: list[dict[str, Any]] = []
                for tc in getattr(msg, "tool_calls", None) or []:
                    fn = getattr(tc, "function", None)
                    name = (getattr(fn, "name", "") or "").strip()
                    raw_args = getattr(fn, "arguments", "") or "{}"
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except Exception:
                        args = {}
                    if not isinstance(args, dict):
                        args = {}
                    if name:
                        parsed_calls.append(
                            {"id": getattr(tc, "id", ""), "name": name, "arguments": args}
                        )
                return {
                    "content": (getattr(msg, "content", None) or "").strip(),
                    "tool_calls": parsed_calls,
                    "model_used": f"{label_provider} · {model_name}",
                }
            except Exception:
                continue
        return None

    def complete(
        self,
        tier: str,
        messages: list[dict[str, str]],
        max_tokens: int = 240,
        temperature: float = 0.1,
        json_mode: bool = False,
    ) -> str:
        """Execute completion on 'smart' tier with key/provider failover, else fall back to Note 9."""
        text, _used = self.complete_with_meta(
            tier=tier,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
        )
        return text

    def stream_with_meta(
        self,
        tier: str,
        messages: list[dict[str, str]],
        max_tokens: int = 600,
        temperature: float = 0.4,
    ) -> Iterator[tuple[str, str]]:
        """Stream token deltas with provider/key failover, yielding (delta, 'provider · model')."""
        if tier == "smart" and self._smart_client is not None:
            for client, model_name in self._candidate_clients():
                label_provider = (
                    "gemini"
                    if "generativelanguage.googleapis.com" in str(client.base_url)
                    else ("groq" if "groq.com" in str(client.base_url) else "smart")
                )
                label = f"{label_provider} · {model_name}"
                emitted_any = False
                try:
                    stream = client.chat.completions.create(
                        model=model_name,
                        messages=messages,
                        max_tokens=max(max_tokens, 1024),
                        temperature=temperature,
                        stream=True,
                    )
                    for chunk in stream:
                        choices = getattr(chunk, "choices", None) or []
                        if not choices:
                            continue
                        delta = getattr(choices[0], "delta", None)
                        text = getattr(delta, "content", None) or ""
                        if text:
                            emitted_any = True
                            yield text, label
                    if emitted_any:
                        return
                except Exception:
                    if emitted_any:
                        return
                    continue

        local_name = self.local.model.split("/")[-1].split("\\")[-1]
        local_label = f"note9 · {local_name}"
        if isinstance(self.local, MobileLLM):
            for chunk in self.local.stream(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            ):
                if chunk:
                    yield chunk, local_label
            return

        # Test doubles implement deterministic complete() scripts
        full = self.local.complete(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=False,
        )
        if full:
            yield full, local_label
