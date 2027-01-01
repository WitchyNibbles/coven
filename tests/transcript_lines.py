"""Lines of a Claude Code transcript, as the readers under bench/ see them: one builder for each
kind of line the tests need, and the writer of a transcript file."""

import json
from collections.abc import Mapping
from pathlib import Path

OPUS = "claude-opus-5-5"


def usage_of(output: int = 1, **more: object) -> dict[str, object]:
    return {"input_tokens": 1, "output_tokens": output, **more}


def line(kind: str, at: str, **fields: object) -> dict[str, object]:
    return {"type": kind, "timestamp": at, **fields}


def tool_use(call_id: str, name: str, **tool_input: object) -> dict[str, object]:
    return {"type": "tool_use", "id": call_id, "name": name, "input": tool_input}


def assistant(
    at: str,
    message_id: str,
    *content: dict[str, object],
    usage: Mapping[str, object] | None = None,
    model: str = OPUS,
    stop_reason: str | None = None,
) -> dict[str, object]:
    message = {
        "id": message_id,
        "model": model,
        "usage": usage_of() if usage is None else usage,
        "content": list(content),
        "stop_reason": stop_reason,
    }
    return line("assistant", at, message=message)


def tool_result(
    at: str,
    call_id: str,
    *,
    is_error: bool = False,
    answers: Mapping[str, str] | None = None,
    content: object = "",
) -> dict[str, object]:
    block = {
        "type": "tool_result",
        "tool_use_id": call_id,
        "is_error": is_error,
        "content": content,
    }
    fields: dict[str, object] = {"message": {"role": "user", "content": [block]}}
    if answers is not None:
        fields["toolUseResult"] = {"answers": dict(answers)}
    return line("user", at, **fields)


def prompt(at: str, text: str = "go on", **fields: object) -> dict[str, object]:
    return line("user", at, message={"role": "user", "content": text}, **fields)


def write_lines(path: Path, *lines: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(item) + "\n" for item in lines), encoding="utf-8")
    return path
