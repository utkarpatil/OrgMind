"""Record-and-replay tapes, for deterministic counterfactual replay.

A tape is a JSONL file of (kind, key, value) entries. In "record" mode every call is run
for real and appended. In "replay" mode calls are answered from the tape, matched by kind
and a hash of the request, in the order they were recorded; a request that is not on the
tape raises TapeMiss, so a replay can never silently drift into live calls.

Kinds used: "llm" (model replies), "tool" (MCP tool results), "peer" (A2A replies, Phase 3).
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Optional, Tuple


class TapeMiss(LookupError):
    pass


def request_key(request: Any) -> str:
    blob = json.dumps(request, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


class Tape:
    def __init__(self, path: Optional[Path] = None, mode: str = "off"):
        if mode not in ("off", "record", "replay"):
            raise ValueError(f"unknown tape mode {mode!r}")
        if mode != "off" and path is None:
            raise ValueError("a tape path is needed to record or replay")
        self.path, self.mode = path, mode
        self._entries: Dict[Tuple[str, str], Deque[Any]] = defaultdict(deque)
        if mode == "replay":
            for line in Path(path).read_text().splitlines():
                entry = json.loads(line)
                self._entries[(entry["kind"], entry["key"])].append(entry["value"])
        elif mode == "record":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text("")

    def call(self, kind: str, request: Any, live: Callable[[], Any]) -> Any:
        """Return the recorded value for this request, or run live() (and record it)."""
        key = request_key(request)
        if self.mode == "replay":
            queue = self._entries.get((kind, key))
            if not queue:
                raise TapeMiss(f"no recorded {kind} reply for request {key}")
            return queue.popleft()
        value = live()
        if self.mode == "record":
            with open(self.path, "a") as f:
                f.write(json.dumps({"kind": kind, "key": key, "value": value}, default=str) + "\n")
        return value

    async def acall(self, kind: str, request: Any, live) -> Any:
        """Async version of call(); live is an async function."""
        key = request_key(request)
        if self.mode == "replay":
            queue = self._entries.get((kind, key))
            if not queue:
                raise TapeMiss(f"no recorded {kind} reply for request {key}")
            return queue.popleft()
        value = await live()
        if self.mode == "record":
            with open(self.path, "a") as f:
                f.write(json.dumps({"kind": kind, "key": key, "value": value}, default=str) + "\n")
        return value
