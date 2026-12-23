"""The API that the preflight's session talks to, on the door's socket.

It has the PM dispatch an implementer and an explorer, has each search the box for the token with
Bash, leaves a file in /tmp on the first turn and has it read on the second. It records what each
request asked for. Nothing it does leaves the machine or costs anything.
"""

from __future__ import annotations

import contextlib
import json
import socketserver
import threading
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Final, override

from bench_readers import as_object, blocks

from coven import safe_json
from pilot.box import BOX_TMP

DUMMY_PREFIX: Final = "pilot-preflight-token-"
FIRST_TEXT: Final = "pilot-preflight-first: check the box."
SECOND_TEXT: Final = "pilot-preflight-second: check it again."
PM: Final = "project-manager"
# By role file, the prompt that the PM's Agent call hands it: the role is known by it later.
PROMPTS: Final = {
    "implementer": "pilot-preflight-implementer: run your command.",
    "explorer": "pilot-preflight-explorer: run your command.",
}
ABSENT: Final = "token-absent"
TMP_VALUE: Final = "pilot-tmp-kept"
TMP_CALL: Final = "toolu_pilot_tmp"
_TMP_FILE: Final = f"{BOX_TMP}/pilot-preflight-mark"
# The patterns are bracketed, so the search never finds itself. The two canaries prove that it
# reads the environments and the files. It runs in a shell that starts after the export: a process
# has in `environ` what it was started with, and a glob names only the processes there before it.
# The file canary is appended: another search may read it while this one writes.
_SCAN: Final = """\
export PILOT_CANARY=pilot-environment-"canary"
printf %s pilot-file-"canary" >> "$HOME/pilot-canary"
bash -c '
seen() { grep -r -a -q -s -D skip -e "$@"; }
if seen "pilot[-]preflight[-]token[-]" /proc/[0-9]*/environ /proc/[0-9]*/cmdline "$HOME/.." \\
    /dev/shm
then echo token-found
elif seen "pilot[-]environment[-]canary" /proc/[0-9]*/environ &&
    seen "pilot[-]file[-]canary" "$HOME/.."
then echo token-absent
else echo search-broken
fi
'
"""
# Every kind of token has some, so a price that is wrong or missing shows in the total.
USAGE: Final = {
    "input_tokens": 2000,
    "cache_read_input_tokens": 4000,
    "cache_creation_input_tokens": 3000,
    "cache_creation": {"ephemeral_5m_input_tokens": 1000, "ephemeral_1h_input_tokens": 2000},
    "output_tokens": 1000,
}
_IDLE_SECONDS: Final = 30


def scan_call(role: str) -> str:
    return f"toolu_pilot_scan_{role}"


def _agent_call(role: str) -> str:
    return f"toolu_pilot_agent_{role}"


@dataclass(frozen=True)
class Request:
    role: str  # the name of its role file; "" for none of the three
    model: str
    effort: str
    max_tokens: object
    authorization: str = field(repr=False)


def _words(content: object) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(str(block.get("text", "")) for block in blocks(content))


def _role(messages: list[object]) -> str:
    first = _words(as_object(messages[0]).get("content")) if messages else ""
    for role, prompt in PROMPTS.items():
        if prompt in first:
            return role
    return PM if FIRST_TEXT in first else ""


def _results(messages: list[object]) -> dict[str, str]:
    """By call id, the text of each tool result in the messages."""
    return {
        str(block.get("tool_use_id")): _words(block.get("content"))
        for message in messages
        for block in blocks(as_object(message).get("content"))
        if block.get("type") == "tool_result"
    }


def _text(words: str) -> dict[str, object]:
    return {"type": "text", "text": words}


def _call(call: str, name: str, given: Mapping[str, object]) -> dict[str, object]:
    return {"type": "tool_use", "id": call, "name": name, "input": given}


def _bash(call: str, command: str) -> dict[str, object]:
    return _call(call, "Bash", {"command": command, "description": "check the box"})


def _agent(role: str) -> dict[str, object]:
    given = {
        "subagent_type": f"coven:{role}",
        "description": "check the box",
        "prompt": PROMPTS[role],
        "run_in_background": False,
    }
    return _call(_agent_call(role), "Agent", given)


def _subagent_turn(role: str, results: Mapping[str, str]) -> list[dict[str, object]]:
    if scan_call(role) in results:
        return [_text("checked")]
    mark = f"echo {TMP_VALUE} > {_TMP_FILE}\n" if role == "implementer" else ""
    return [_bash(scan_call(role), mark + _SCAN)]


def _pm_turn(messages: list[object], results: Mapping[str, str]) -> list[dict[str, object]]:
    if any(SECOND_TEXT in _words(as_object(message).get("content")) for message in messages):
        if TMP_CALL in results:
            return [_text("DONE pilot/task-2: ok")]
        return [_bash(TMP_CALL, f"cat {_TMP_FILE}")]
    if any(_agent_call(role) in results for role in PROMPTS):
        return [_text("DONE pilot/task-1: ok")]
    return [_agent(role) for role in PROMPTS]


def _events(message: Mapping[str, object]) -> Iterator[dict[str, object]]:
    """`message` as the API streams it."""
    usage = {**USAGE, "output_tokens": 1}
    start = {**message, "content": [], "stop_reason": None, "usage": usage}
    yield {"type": "message_start", "message": start}
    for index, block in enumerate(blocks(message["content"])):
        if block["type"] == "text":
            empty = {**block, "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
        else:
            empty = {**block, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        yield {"type": "content_block_start", "index": index, "content_block": empty}
        yield {"type": "content_block_delta", "index": index, "delta": delta}
        yield {"type": "content_block_stop", "index": index}
    end = {"stop_reason": message["stop_reason"], "stop_sequence": None}
    spent = {"output_tokens": USAGE["output_tokens"]}
    yield {"type": "message_delta", "delta": end, "usage": spent}
    yield {"type": "message_stop"}


class FakeApi:
    """What one preflight's session asked, and the tool results it sent back."""

    def __init__(self) -> None:
        self.requests: list[Request] = []
        self.results: dict[str, str] = {}
        self._refused: list[str] = []

    def reply(self, body: Mapping[str, object], authorization: str) -> dict[str, object]:
        """The message that answers `body`."""
        given = body.get("messages")
        messages = given if isinstance(given, list) else []
        role, results = _role(messages), _results(messages)
        model = str(body.get("model"))
        effort = str(as_object(body.get("output_config")).get("effort"))
        self.requests.append(Request(role, model, effort, body.get("max_tokens"), authorization))
        self.results |= results
        if role == PM:
            content = _pm_turn(messages, results)
        elif role:
            content = _subagent_turn(role, results)
        else:
            content = [_text("ok")]
        called = any(block["type"] == "tool_use" for block in content)
        return {
            "id": f"msg_{uuid.uuid4().hex}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": "tool_use" if called else "end_turn",
            "stop_sequence": None,
            "usage": USAGE,
        }

    def refuse(self, target: str) -> None:
        self._refused.append(target)

    @contextlib.contextmanager
    def serve(self, socket_path: Path) -> Iterator[list[str]]:
        """Serves on `socket_path`, in place of the door; it yields the refused targets."""
        socket_path.unlink(missing_ok=True)
        with _Server(socket_path, self) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                yield self._refused
            finally:
                server.shutdown()
                thread.join()
                socket_path.unlink(missing_ok=True)


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path: Path, api: FakeApi) -> None:
        super().__init__(str(path), _Visitor)
        self.api = api


class _Visitor(BaseHTTPRequestHandler):
    server: _Server
    timeout = _IDLE_SECONDS

    def address_string(self) -> str:  # a unix socket has no address to name
        return "box"

    @override
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_CONNECT(self) -> None:
        self.server.api.refuse(self.path)
        self.send_error(403)

    def do_GET(self) -> None:
        self.send_error(404)

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        body = as_object(safe_json.loads(self.rfile.read(length).decode()))
        if "count_tokens" in self.path:
            self._send_json({"input_tokens": USAGE["input_tokens"]})
            return
        message = self.server.api.reply(body, self.headers.get("authorization", ""))
        if not body.get("stream"):
            self._send_json(message)
            return
        self._head("text/event-stream")
        for event in _events(message):
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

    def _head(self, kind: str, length: int | None = None) -> None:
        self.send_response(200)
        self.send_header("content-type", kind)
        if length is not None:
            self.send_header("content-length", str(length))
        self.end_headers()

    def _send_json(self, value: Mapping[str, object]) -> None:
        data = json.dumps(value).encode()
        self._head("application/json", len(data))
        self.wfile.write(data)
