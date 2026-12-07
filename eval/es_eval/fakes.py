"""Fake judge transports with request snapshots (spec Part 11 §11.4.5: every fake records its inputs; REQ-D3-07;
M1.8a). They live beside the clients because nothing outside ``eval/`` may build a judge request (§11.3), and they
call nothing: each answers from ``answer``, a function of the request body, under the model string ``returned``.

``requests`` keeps every request body a fake received, Batch lines included, exactly as sent: the snapshot tests and
the canary scans read it. ``FakeOpenAI`` keeps its files until deleted; ``fail_delete`` makes a deletion fail;
``batch_end`` ends a Batch otherwise than ``completed`` with its first ``answered`` lines in its output file;
``lose_status`` makes the wait for a Batch fail; ``text`` replaces the structured output with raw text (a cut-off or
refused answer).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = ["FakeGemini", "FakeOpenAI"]

type Answer = Callable[[Mapping[str, Any]], Any]


def _empty(_request: Mapping[str, Any]) -> Any:
    return {}


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for child in value.values():
            yield from _strings(child)
    elif isinstance(value, list | tuple):
        for child in value:
            yield from _strings(child)


@dataclass
class _Recording:
    returned: str = ""
    answer: Answer = _empty
    text: Callable[[Mapping[str, Any]], str] | None = None
    requests: list[dict[str, Any]] = field(default_factory=list)

    def saw(self, word: str) -> bool:
        """Whether ``word`` (a canary) is in any request this fake received."""
        return any(word in text for request in self.requests for text in _strings(request))


@dataclass
class FakeOpenAI(_Recording):
    returned: str = "gpt-6-luna-2026-11-01"
    fail_delete: bool = False
    batch_end: str = "completed"
    answered: int = 1
    lose_status: bool = False
    files: dict[str, bytes] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    _batches: dict[str, str] = field(default_factory=dict)

    def _response(self, body: Mapping[str, Any]) -> dict[str, Any]:
        text = self.text(body) if self.text else json.dumps(self.answer(body))
        return {
            "model": self.returned, "error": None, "status": "completed",
            "usage": {"input_tokens": 100, "output_tokens": 20},
            "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
        }  # fmt: skip

    def create_response(self, body: Mapping[str, Any]) -> dict[str, Any]:
        self.requests.append(json.loads(json.dumps(body)))
        return self._response(body)

    def upload_batch_input(self, content: bytes) -> str:
        file_id = f"file-in-{len(self.files) + 1}"
        self.files[file_id] = content
        return file_id

    def create_batch(self, input_file_id: str) -> str:
        lines = [json.loads(line) for line in self.files[input_file_id].decode("utf-8").splitlines()]
        self.requests += [line["body"] for line in lines]
        if self.batch_end != "completed":
            lines = lines[: self.answered]
        out = "".join(
            json.dumps({"custom_id": line["custom_id"], "error": None,
                        "response": {"status_code": 200, "body": self._response(line["body"])}}) + "\n"
            for line in lines
        )  # fmt: skip
        output_id = f"file-out-{len(self.files) + 1}"
        self.files[output_id] = out.encode("utf-8")
        batch_id = f"batch-{len(self._batches) + 1}"
        self._batches[batch_id] = output_id
        return batch_id

    def batch_status(self, batch_id: str) -> dict[str, Any]:
        if self.lose_status:
            raise ConnectionError("the fake lost the connection")
        return {"status": self.batch_end, "output_file_id": self._batches[batch_id], "error_file_id": None}

    def cancel_batch(self, batch_id: str) -> None:
        self.cancelled.append(batch_id)

    def download(self, file_id: str) -> bytes:
        return self.files[file_id]

    def delete_file(self, file_id: str) -> None:
        if self.fail_delete:
            raise RuntimeError("the fake refuses to delete")
        self.files.pop(file_id)
        self.deleted.append(file_id)


@dataclass
class FakeGemini(_Recording):
    returned: str = "gemini-4-carbon"

    def generate(self, model: str, request: Mapping[str, Any]) -> dict[str, Any]:
        self.requests.append({"model": model, **json.loads(json.dumps(request))})
        return {
            "model_version": self.returned,
            "usage_metadata": {"prompt_token_count": 100, "candidates_token_count": 15, "thoughts_token_count": 5},
            "candidates": [
                {
                    "finish_reason": "STOP",
                    "content": {
                        "parts": [{"text": self.text(request) if self.text else json.dumps(self.answer(request))}]
                    },
                }
            ],
        }

    def batch_generate(self, model: str, requests: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [self.generate(model, request) for request in requests]
