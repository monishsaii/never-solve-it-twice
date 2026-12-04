"""Local LLM (Ollama) wrapper: chat with tools, structured JSON output, token accounting."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

import ollama
from pydantic import BaseModel, ValidationError

from .config import settings

T = TypeVar("T", bound=BaseModel)


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0

    def add(self, other: "Usage") -> None:
        self.calls += other.calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.seconds += other.seconds

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class LLMResult:
    message: Any
    usage: Usage
    raw_input: str = ""


@dataclass
class LLM:
    model: str = field(default_factory=lambda: settings.ollama_model)
    on_call: Callable[[str, LLMResult], None] | None = None  # hook for Meko trace logging

    def __post_init__(self):
        self.client = ollama.Client(host=settings.ollama_host, timeout=300)

    def chat(self, messages: list[dict], tools: list | None = None, fmt: dict | None = None,
             name: str = "chat") -> LLMResult:
        t0 = time.perf_counter()
        r = self.client.chat(model=self.model, messages=messages, tools=tools, format=fmt,
                             options={"temperature": 0, "num_ctx": 8192, "num_predict": 600, "repeat_penalty": 1.1})
        u = Usage(1, r.prompt_eval_count or 0, r.eval_count or 0, time.perf_counter() - t0)
        res = LLMResult(r.message, u, raw_input=messages[-1].get("content", "") if messages else "")
        if self.on_call:
            self.on_call(name, res)
        return res

    def structured(self, messages: list[dict], schema: type[T], name: str, retries: int = 2,
                   default: T | None = None) -> tuple[T, Usage]:
        """Structured JSON output. Retries from a clean prompt (never feeds back truncated output);
        returns `default` if the model still fails, so one bad generation never kills a run."""
        total = Usage()
        last_err = None
        brief = {"role": "user", "content": "Keep every string field short (under 40 words). Reply with JSON only."}
        for attempt in range(retries + 1):
            msgs = list(messages) + [brief]
            res = self.chat(msgs, fmt=schema.model_json_schema(), name=name)
            total.add(res.usage)
            try:
                return schema.model_validate_json(res.message.content), total
            except ValidationError as e:
                last_err = e
        if default is not None:
            self.fallbacks = getattr(self, "fallbacks", 0) + 1
            return default, total
        raise RuntimeError(f"{name}: model failed to produce valid JSON: {last_err}")


def dumps(obj: Any, limit: int = 1500) -> str:
    s = obj if isinstance(obj, str) else json.dumps(obj, default=str)
    return s if len(s) <= limit else s[:limit] + "…"
