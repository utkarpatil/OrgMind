"""The single phone line to the model.

Speaks the OpenAI-compatible chat API, which Ollama, Groq, Gemini and OpenRouter all offer,
so changing provider is a matter of .env settings (LLM_BASE_URL, LLM_MODEL, LLM_API_KEY).

Every call:
  * runs at a fixed temperature and seed (defaults 0 and 7) for repeatable runs;
  * is counted (calls, tokens, seconds) in LLM.stats;
  * goes through a Tape, so a run can be recorded and replayed exactly;
  * can use a reply cache (LLM_CACHE_DIR). At temperature 0 the same prompt gets the same
    answer, so evaluation need not pay for it twice. A cached reply still counts its
    original tokens and seconds, so reported costs are what a live run would have paid.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar

from pydantic import BaseModel, ValidationError

from common import env

from .tape import Tape, request_key

T = TypeVar("T", bound=BaseModel)
THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)


@dataclass
class LLMConfig:
    base_url: str = "http://localhost:11434/v1"
    model: str = "qwen3:8b"
    api_key: str = "ollama"            # Ollama ignores it; the client library needs something
    temperature: float = 0.0
    seed: int = 7
    timeout_s: float = 300.0
    think: bool = False                # Qwen3 "thinking" mode: slower, rarely needed here

    @classmethod
    def from_env(cls) -> "LLMConfig":
        cfg = cls()
        cfg.base_url = env.get("LLM_BASE_URL", cfg.base_url)
        if cfg.base_url and "host.docker.internal" in cfg.base_url and not env.in_docker():
            cfg.base_url = cfg.base_url.replace("host.docker.internal", "localhost")  # running on the Mac
        cfg.model = env.get("LLM_MODEL", cfg.model)
        cfg.api_key = env.get("LLM_API_KEY") or cfg.api_key
        cfg.temperature = float(env.get("LLM_TEMPERATURE", str(cfg.temperature)))
        cfg.seed = int(env.get("LLM_SEED", str(cfg.seed)))
        cfg.think = env.get("LLM_THINK", "false").lower() == "true"
        return cfg


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Dict[str, Any]
    raw_arguments: str = ""
    parse_error: Optional[str] = None


@dataclass
class Reply:
    content: str
    tool_calls: List[ToolCall]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0


@dataclass
class LLMStats:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    json_retries: int = 0
    cache_hits: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMError(RuntimeError):
    pass


def _parse_tool_calls(raw_calls) -> List[ToolCall]:
    calls = []
    for i, tc in enumerate(raw_calls or []):
        fn = tc["function"]
        raw = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            calls.append(ToolCall(tc.get("id") or f"call_{i}", fn["name"], args, str(raw)))
        except (json.JSONDecodeError, TypeError, ValueError) as e:
            calls.append(ToolCall(tc.get("id") or f"call_{i}", fn["name"], {}, str(raw), str(e)))
    return calls


class LLM:
    def __init__(self, config: Optional[LLMConfig] = None, tape: Optional[Tape] = None, client=None):
        self.config = config or LLMConfig.from_env()
        self.tape = tape or Tape()
        self.stats = LLMStats()
        cache = env.get("LLM_CACHE_DIR")
        self.cache_dir = Path(cache) if cache and client is None else None
        if client is None:
            from openai import OpenAI
            client = OpenAI(base_url=self.config.base_url, api_key=self.config.api_key,
                            timeout=self.config.timeout_s, max_retries=1)
        self._client = client

    # ------------------------------------------------------------------ raw call
    def _live(self, messages, tools, schema) -> dict:
        kwargs: Dict[str, Any] = dict(model=self.config.model, messages=messages,
                                      temperature=self.config.temperature, seed=self.config.seed)
        if tools:
            kwargs["tools"] = tools
        if schema:
            kwargs["response_format"] = {"type": "json_schema",
                                         "json_schema": {"name": "reply", "schema": schema, "strict": True}}
        if not self.config.think:
            kwargs["reasoning_effort"] = "none"   # Ollama maps this to think=false
        start = time.monotonic()
        resp = self._client.chat.completions.create(**kwargs)
        msg = resp.choices[0].message
        return {
            "content": msg.content or "",
            "tool_calls": [tc.model_dump() for tc in (msg.tool_calls or [])],
            "prompt_tokens": getattr(resp.usage, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(resp.usage, "completion_tokens", 0) or 0,
            "seconds": round(time.monotonic() - start, 3),
        }

    def _cached(self, request: dict, messages, tools, schema) -> dict:
        if not self.cache_dir:
            return self._live(messages, tools, schema)
        path = self.cache_dir / f"{request_key(request)}.json"
        if path.exists():
            self.stats.cache_hits += 1
            return json.loads(path.read_text())
        raw = self._live(messages, tools, schema)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(raw))
        tmp.replace(path)
        return raw

    def chat(self, messages: List[dict], tools: Optional[List[dict]] = None,
             schema: Optional[dict] = None) -> Reply:
        request = {"model": self.config.model, "messages": messages, "tools": tools, "schema": schema,
                   "temperature": self.config.temperature, "seed": self.config.seed}
        raw = self.tape.call("llm", request, lambda: self._cached(request, messages, tools, schema))
        reply = Reply(THINK_BLOCK.sub("", raw["content"]).strip(), _parse_tool_calls(raw["tool_calls"]),
                      raw["prompt_tokens"], raw["completion_tokens"], raw["seconds"])
        self.stats.calls += 1
        self.stats.prompt_tokens += reply.prompt_tokens
        self.stats.completion_tokens += reply.completion_tokens
        self.stats.seconds += reply.seconds
        return reply

    # ------------------------------------------------------------------ strict JSON
    def chat_json(self, messages: List[dict], model_cls: Type[T], retries: int = 2) -> T:
        """Ask for JSON matching model_cls's schema; validate in code and retry with the error."""
        schema = model_cls.model_json_schema()
        convo = list(messages)
        last_error = ""
        for _ in range(retries + 1):
            reply = self.chat(convo, schema=schema)
            text = reply.content
            match = re.search(r"\{.*\}", text, re.DOTALL)      # tolerate stray prose or code fences
            try:
                return model_cls.model_validate_json(match.group(0) if match else text)
            except ValidationError as e:
                last_error = str(e)
            convo = convo + [
                {"role": "assistant", "content": text},
                {"role": "user", "content": "That reply did not match the required JSON schema:\n"
                                            f"{last_error}\nReply again with only corrected JSON."},
            ]
            self.stats.json_retries += 1
        raise LLMError(f"model did not produce valid {model_cls.__name__} JSON: {last_error}")
