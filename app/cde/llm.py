"""Pluggable LLM providers. Selected with CDE_LLM_PROVIDER; keys come from env vars only.

Supported providers:
- none      : deterministic / extractive only (zero LLM calls)
- gemini    : Google Gemini via GEMINI_API_KEY (matches Dakini's configured AI provider)
- anthropic : Anthropic Claude via ANTHROPIC_API_KEY
- openai    : OpenAI via OPENAI_API_KEY
"""
from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.logging_config import log_execution

logger = logging.getLogger("dakini.cde.llm")

_TOKEN_LIMIT_HINTS = (
    "token",
    "context length",
    "context window",
    "too large",
    "exceeds the maximum",
    "max_tokens",
    "payload size",
    "content length",
)


def _is_token_limit_error(status_code: int, body_text: str) -> bool:
    if status_code == 413:
        return True
    if status_code == 400:
        low = (body_text or "").lower()
        return any(h in low for h in _TOKEN_LIMIT_HINTS)
    return False


def _reduce_prompt_text(user: str, target_ratio: float = 0.45) -> str:
    """Trim the middle of an oversized prompt while preserving opening context and closing instructions."""
    target_len = max(800, int(len(user) * target_ratio))
    if len(user) <= target_len:
        return user
    head = int(target_len * 0.65)
    tail = target_len - head
    return user[:head] + "\n...[truncated due to token limit]...\n" + user[-tail:]

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    pass


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def cost(self, price_in: float, price_out: float) -> float:
        return (self.input_tokens * price_in + self.output_tokens * price_out) / 1_000_000


class LLMProvider(ABC):
    name = "base"

    def __init__(self) -> None:
        self.usage = Usage()

    @abstractmethod
    def _complete(self, system: str, user: str) -> tuple[str, int, int]:
        """Return (text, input_tokens, output_tokens)."""

    def structured(self, schema: type[T], system: str, user: str, max_parse_retries: int = 2) -> T:
        sys2 = system + "\nReturn ONLY a JSON object matching this JSON Schema, no prose:\n" + json.dumps(schema.model_json_schema())
        last_err = ""
        for _ in range(max_parse_retries + 1):
            text, tin, tout = self._complete(sys2, user + (f"\nPrevious output was invalid: {last_err}" if last_err else ""))
            self.usage.calls += 1
            self.usage.input_tokens += tin
            self.usage.output_tokens += tout
            m = re.search(r"\{.*\}", text, re.S)
            try:
                return schema.model_validate_json(m.group(0) if m else text)
            except (ValidationError, ValueError) as e:
                last_err = str(e)[:300]
        raise LLMUnavailable(f"LLM output failed schema validation after retries: {last_err}")


class NullProvider(LLMProvider):
    name = "none"

    def _complete(self, system: str, user: str):  # pragma: no cover - trivial
        raise LLMUnavailable("No LLM provider configured (CDE_LLM_PROVIDER=none).")


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str | None, model: str = "gemini-3.8-flash", transport: httpx.BaseTransport | None = None):
        super().__init__()
        clean_key = (api_key or "").strip()
        if not clean_key or clean_key == "your-gemini-api-key-here":
            raise LLMUnavailable("GEMINI_API_KEY is not set.")
        self.api_key = clean_key
        self.model = (model or "gemini-3.8-flash").strip()
        self.transport = transport

    def _complete(self, system: str, user: str) -> tuple[str, int, int]:
        import time

        models_to_try = [self.model]
        if self.transport is None:
            for alt in ("gemini-3.5-flash-lite", "gemini-3.8-flash"):
                if alt not in models_to_try:
                    models_to_try.append(alt)

        current_user = user
        reduced_once = False
        last_err = ""
        resp = None
        used_model = self.model
        latency_ms = 0.0

        log_execution(
            logger,
            "GEMINI_LLM_START",
            f"Calling Gemini structured completion ({self.model})",
            model=self.model,
            prompt_chars=len(current_user),
        )

        for idx, model_name in enumerate(models_to_try):
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
            req_timeout = 20.0 if (idx == 0 and len(models_to_try) > 1) else 30.0
            max_attempts = 2 if (self.transport is None and idx == 0) else 1
            att = 0
            while att < max_attempts:
                att += 1
                used_model = model_name
                payload = {
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": current_user}]}],
                    "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
                }
                t0 = time.perf_counter()
                try:
                    with httpx.Client(transport=self.transport, timeout=req_timeout) as client:
                        resp = client.post(
                            endpoint,
                            headers={"x-goog-api-key": self.api_key},
                            json=payload,
                        )
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                except Exception as exc:
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    last_err = f"Gemini request error ({model_name}): {exc}"
                    log_execution(
                        logger,
                        "GEMINI_LLM_ERROR",
                        last_err,
                        level=logging.WARNING,
                        model=model_name,
                        latency_ms=latency_ms,
                    )
                    resp = None
                    break

                if resp.status_code == 200:
                    break

                body_preview = resp.text[:200]
                last_err = f"Gemini ({model_name}) returned HTTP {resp.status_code}: {body_preview}"
                if _is_token_limit_error(resp.status_code, body_preview) and not reduced_once and len(current_user) > 1200:
                    reduced_once = True
                    current_user = _reduce_prompt_text(current_user)
                    log_execution(
                        logger,
                        "GEMINI_LLM_TOKEN_TRIM",
                        f"Token limit hit on {model_name}; retrying with trimmed prompt",
                        level=logging.WARNING,
                        model=model_name,
                        status_code=resp.status_code,
                        reduced_chars=len(current_user),
                    )
                    max_attempts = max(max_attempts, att + 1)
                    resp = None
                    continue

                if resp.status_code not in (429, 500, 502, 503, 504):
                    log_execution(
                        logger,
                        "GEMINI_LLM_FAILED",
                        last_err,
                        level=logging.WARNING,
                        model=model_name,
                        status_code=resp.status_code,
                    )
                    raise LLMUnavailable(last_err)

                log_execution(
                    logger,
                    "GEMINI_LLM_RETRY",
                    f"Transient Gemini HTTP {resp.status_code} on {model_name}",
                    level=logging.WARNING,
                    model=model_name,
                    status_code=resp.status_code,
                    attempt=att,
                )
                resp = None
                if att < max_attempts:
                    time.sleep(1.5)
            if resp is not None:
                break

        if resp is None:
            log_execution(
                logger,
                "GEMINI_LLM_FAILED",
                last_err or "Gemini request failed; switching to deterministic fallback",
                level=logging.WARNING,
                model=used_model,
            )
            raise LLMUnavailable(last_err or "Gemini request failed.")

        data = resp.json()
        text = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        usage = data.get("usageMetadata") or {}
        tin = int(usage.get("promptTokenCount") or 0)
        tout = int(usage.get("candidatesTokenCount") or 0)
        log_execution(
            logger,
            "GEMINI_LLM_SUCCESS",
            f"Gemini structured call succeeded ({used_model})",
            model=used_model,
            latency_ms=latency_ms,
            tokens_in=tin,
            tokens_out=tout,
        )
        return text, tin, tout


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key: str | None, model: str, client=None):
        super().__init__()
        if client is None:
            if not api_key:
                raise LLMUnavailable("ANTHROPIC_API_KEY is not set.")
            import anthropic
            client = anthropic.Anthropic(api_key=api_key)
        self.client, self.model = client, model

    def _complete(self, system, user):
        r = self.client.messages.create(model=self.model, max_tokens=4096, system=system, messages=[{"role": "user", "content": user}])
        return "".join(b.text for b in r.content if getattr(b, "type", "") == "text"), r.usage.input_tokens, r.usage.output_tokens


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, api_key: str | None, model: str, client=None):
        super().__init__()
        if client is None:
            if not api_key:
                raise LLMUnavailable("OPENAI_API_KEY is not set.")
            import openai
            client = openai.OpenAI(api_key=api_key)
        self.client, self.model = client, model

    def _complete(self, system, user):
        r = self.client.chat.completions.create(model=self.model, messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        return r.choices[0].message.content or "", r.usage.prompt_tokens, r.usage.completion_tokens


def get_llm(settings) -> LLMProvider:
    p = settings.llm_provider.lower()
    if p == "none":
        return NullProvider()
    if p == "gemini":
        return GeminiProvider(settings.gemini_api_key, settings.llm_model or settings.gemini_model or "gemini-3.8-flash")
    if p == "anthropic":
        return AnthropicProvider(settings.anthropic_api_key, settings.llm_model or "claude-sonnet-5-5")
    if p == "openai":
        return OpenAIProvider(settings.openai_api_key, settings.llm_model or "gpt-4o")
    raise LLMUnavailable(f"Unknown LLM provider: {p}")
