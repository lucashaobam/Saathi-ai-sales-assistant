"""LLM client wrapper.

Uses the OpenAI Python SDK against any OpenAI-compatible endpoint. The
default is Google Gemini's compatibility endpoint, so the only thing you
need is a Gemini API key. Swap provider by changing LLM_BASE_URL and
LLM_MODEL in .env (OpenAI, Groq, a local server, ...).

chat() returns a normalised dict so the agent loop does not depend on SDK
types, and so tests can plug in a scripted fake.
"""
from __future__ import annotations

import json
from typing import Any, Protocol

from . import config


class LLM(Protocol):
    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             json_mode: bool = False) -> dict: ...


class LLMNotConfigured(RuntimeError):
    pass


class OpenAICompatLLM:
    def __init__(self, api_key: str | None = None, base_url: str | None = None,
                 model: str | None = None, reasoning_effort: str | None = None):
        from openai import OpenAI  # imported lazily so tests run without a key

        key = api_key if api_key is not None else config.LLM_API_KEY
        if not key:
            raise LLMNotConfigured("No API key. Put GEMINI_API_KEY=... in the .env file.")
        self.client = OpenAI(api_key=key, base_url=base_url or config.LLM_BASE_URL,
                             timeout=config.LLM_TIMEOUT_S, max_retries=1)
        self.model = model or config.LLM_MODEL
        self.models = [self.model] + [m for m in config.LLM_FALLBACK_MODELS if m != self.model]
        self.reasoning_effort = config.LLM_REASONING_EFFORT if reasoning_effort is None else reasoning_effort
        self._effort_supported = bool(self.reasoning_effort)

    def _create(self, kwargs: dict) -> Any:
        try:
            return self.client.chat.completions.create(**kwargs)
        except Exception as e:  # some models reject reasoning_effort: retry once without it
            if self._effort_supported and "reasoning" in str(e).lower():
                self._effort_supported = False
                kwargs.pop("reasoning_effort", None)
                return self.client.chat.completions.create(**kwargs)
            raise

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             json_mode: bool = False) -> dict:
        kwargs: dict[str, Any] = {"messages": messages}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if self._effort_supported:
            kwargs["reasoning_effort"] = self.reasoning_effort
        resp, last_err = None, None
        for m in self.models:
            kwargs["model"] = m
            try:
                resp = self._create(kwargs)
                break
            except Exception as e:
                last_err = e
                if not _is_busy_or_missing(e):
                    raise
                # overloaded or unknown model: try the next model in the list
        if resp is None:
            raise last_err  # every model was busy
        self.last_model = kwargs["model"]
        msg = resp.choices[0].message
        raw = msg.model_dump(exclude_none=True)  # keeps provider extras such as thought signatures
        raw["role"] = "assistant"
        raw.setdefault("content", msg.content or "")
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": tc.id, "name": tc.function.name, "arguments": args})
        return {"content": msg.content or "", "tool_calls": calls, "raw": raw}


def _is_busy_or_missing(e: Exception) -> bool:
    t = str(e).lower()
    code = getattr(e, "status_code", None)
    return code in (429, 500, 503, 404) or any(w in t for w in ("unavailable", "overloaded", "high demand", "resource_exhausted", "not found"))


_client: OpenAICompatLLM | None = None


def get_llm() -> OpenAICompatLLM:
    global _client
    if _client is None:
        _client = OpenAICompatLLM()
    return _client


def is_configured() -> bool:
    return bool(config.LLM_API_KEY)


# ---------------------------------------------------------------- testing
class ScriptedLLM:
    """Plays back a fixed list of responses. Used by the offline tests.

    Each script item is either a string (assistant speaks) or a list of
    (tool_name, args) tuples (assistant calls tools).
    """

    def __init__(self, script: list[Any]):
        self.script = list(script)
        self.calls = 0

    def chat(self, messages, tools=None, json_mode=False) -> dict:
        self.calls += 1
        if not self.script:
            return {"content": "धन्यवाद।", "tool_calls": [], "raw": {"role": "assistant", "content": "धन्यवाद।"}}
        item = self.script.pop(0)
        if isinstance(item, str):
            return {"content": item, "tool_calls": [], "raw": {"role": "assistant", "content": item}}
        calls = [{"id": f"call_{self.calls}_{i}", "name": n, "arguments": a} for i, (n, a) in enumerate(item)]
        raw = {"role": "assistant", "content": "", "tool_calls": [
            {"id": c["id"], "type": "function",
             "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}} for c in calls]}
        return {"content": "", "tool_calls": calls, "raw": raw}
