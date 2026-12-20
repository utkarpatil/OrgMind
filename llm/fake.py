"""A scripted stand-in for the OpenAI client, so agent tests run without a model."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Callable, List, Union

Step = Union[str, dict, Callable[[list], Union[str, dict]]]


def say(text: str) -> dict:
    return {"content": text}


def call_tool(name: str, **arguments: Any) -> dict:
    return {"tool_calls": [{"name": name, "arguments": arguments}]}


class ScriptedClient:
    """Returns the scripted replies in order. A step may be a function of the messages."""

    def __init__(self, steps: List[Step]):
        self.steps = list(steps)
        self.requests: List[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        if not self.steps:
            raise AssertionError("ScriptedClient ran out of scripted replies")
        step = self.steps.pop(0)
        if callable(step):
            step = step(kwargs["messages"])
        if isinstance(step, str):
            step = say(step)
        calls = [
            SimpleNamespace(model_dump=lambda i=i, c=c: {
                "id": f"call_{i}", "type": "function",
                "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}})
            for i, c in enumerate(step.get("tool_calls", []))
        ]
        message = SimpleNamespace(content=step.get("content", ""), tool_calls=calls or None)
        usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)
