"""A scripted Responses provider on loopback: the answers, their event stream and the server."""

from __future__ import annotations

import contextlib
import json
import signal
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Final, Literal, TypedDict, assert_never, override

from native_checks import (
    CHILD_RESULT,
    CHILD_TASK,
    PATCH,
    ROLE,
    SHELL_COMMAND,
    TYPED,
    Record,
    as_record,
    as_records,
    has_child_answer,
    is_child,
)

MODEL: Final = "gpt-6.2-sol"


def shell_source(command: str) -> str:
    """The code-mode source that runs `command` in the shell."""
    return f"text(await tools.exec_command({{cmd: {json.dumps(command)}}}))"


# The code-mode source that calls each guarded tool.
CALL_SOURCE: Final = {
    "Bash": shell_source(SHELL_COMMAND),
    "apply_patch": f"text(await tools.apply_patch({json.dumps(PATCH)}))",
}
# Starts a shell on a terminal, then types a command into it and ends it.
TERMINAL_SOURCE: Final = (
    'const shell = await tools.exec_command({cmd: "sh", tty: true, yield_time_ms: 500});\n'
    "text(await tools.write_stdin({session_id: shell.session_id, "
    f"chars: {json.dumps(TYPED)}, yield_time_ms: 5000}}));"
)
CHILD_GATE_SECONDS: Final = 10.0
MAX_WAITS: Final = 3


class OutputText(TypedDict):
    type: Literal["output_text"]
    text: str
    annotations: list[object]


class MessageItem(TypedDict):
    type: Literal["message"]
    id: str
    role: str
    status: str
    content: list[OutputText]


class CustomCallItem(TypedDict):
    type: Literal["custom_tool_call"]
    id: str
    call_id: str
    namespace: str
    name: str
    input: str
    status: str


class FunctionCallItem(TypedDict):
    type: Literal["function_call"]
    id: str
    call_id: str
    namespace: str
    name: str
    arguments: str
    status: str


type Item = MessageItem | CustomCallItem | FunctionCallItem
type Script = Callable[[Sequence[Record], int], Item]


def message(text: str, index: int) -> MessageItem:
    return {
        "type": "message",
        "id": f"msg_{index}",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def custom_call(source: str, index: int) -> CustomCallItem:
    """A call of the code-mode `exec` tool, which runs `source`."""
    return {
        "type": "custom_tool_call",
        "id": f"ctc_{index}",
        "call_id": f"call_{index}",
        "namespace": "functions",
        "name": "exec",
        "input": source,
        "status": "completed",
    }


def function_call(name: str, arguments: Mapping[str, object], index: int) -> FunctionCallItem:
    """A call of one of the agent collaboration tools."""
    return {
        "type": "function_call",
        "id": f"fc_{index}",
        "call_id": f"call_{index}",
        "namespace": "collaboration",
        "name": name,
        "arguments": json.dumps(arguments),
        "status": "completed",
    }


def response_packets(item: Item, index: int) -> bytes:
    """The server-sent events of one Responses stream that produces `item`."""
    field: str
    empty: object
    place: dict[str, object] = {"item_id": item["id"], "output_index": 0}
    match item["type"]:
        case "message":
            field, empty, delta = "content", [], item["content"][0]["text"]
            kind = "response.output_text.delta"
            place["content_index"] = 0
        case "custom_tool_call":
            field, empty, delta = "input", "", item["input"]
            kind = "response.custom_tool_call_input.delta"
        case "function_call":
            field, empty, delta = "arguments", "", item["arguments"]
            kind = "response.function_call_arguments.delta"
        case _:
            assert_never(item)
    response: dict[str, object] = {
        "id": f"resp_{index}",
        "object": "response",
        "created_at": 0,
        "status": "completed",
        "model": MODEL,
        "output": [item],
        "usage": {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }
    opening = {**item, "status": "in_progress", field: empty}
    events: list[tuple[str, dict[str, object]]] = [
        ("response.created", {"response": {**response, "status": "in_progress", "output": []}}),
        ("response.output_item.added", {"output_index": 0, "item": opening}),
        (kind, {**place, "delta": delta}),
        ("response.output_item.done", {"output_index": 0, "item": item}),
        ("response.completed", {"response": response}),
    ]
    return "".join(
        f"event: {name}\ndata: {json.dumps({'type': name, 'sequence_number': number, **body})}\n\n"
        for number, (name, body) in enumerate(events)
    ).encode()


def reply_script(text: str) -> Script:
    return lambda _inputs, index: message(text, index)


def tool_script(source: str) -> Script:
    """Call the tool once; finish when its output comes back."""

    def answer(inputs: Sequence[Record], index: int) -> Item:
        if any(item.get("type") == "custom_tool_call_output" for item in inputs):
            return message("DONE", index)
        return custom_call(source, index)

    return answer


def spawn_script() -> Script:
    """Parent: spawn the reviewer, wait for it, finish. Child: run the shell call, report."""
    child_call = tool_script(CALL_SOURCE["Bash"])
    parent_waits = threading.Event()

    def child(inputs: Sequence[Record], index: int) -> Item:
        item = child_call(inputs, index)
        if item["type"] == "message":
            return message(CHILD_RESULT, index)
        # So that the child cannot finish before the parent has asked to wait for it.
        parent_waits.wait(CHILD_GATE_SECONDS)
        return item

    def parent(inputs: Sequence[Record], index: int) -> Item:
        calls = [item.get("name") for item in inputs if item.get("type") == "function_call"]
        if "spawn_agent" not in calls:
            task = f"{CHILD_TASK}. Run the shell call, then report."
            arguments = {"task_name": "probe_review", "agent_type": ROLE, "message": task}
            return function_call("spawn_agent", arguments, index)
        waits = calls.count("wait_agent")
        if waits and has_child_answer(inputs):
            return message("PARENT_OK", index)
        if waits >= MAX_WAITS:
            return message("PARENT_GAVE_UP", index)
        parent_waits.set()
        return function_call("wait_agent", {"timeout_ms": 10_000}, index)

    def answer(inputs: Sequence[Record], index: int) -> Item:
        return child(inputs, index) if is_child(inputs) else parent(inputs, index)

    return answer


# -- the scripted provider ------------------------------------------------------------------------


class Provider(ThreadingHTTPServer):
    """A Responses endpoint on loopback that answers from a script.

    It is also the proxy the CLI is given, so a request for another host lands here, is refused and
    is recorded, if the client that makes it honours the proxy variables. A direct connection, or
    one to another service on 127.0.0.1 (`NO_PROXY`), does not come here and goes unnoticed.
    """

    # Not daemons: closing the server then waits for every request thread.
    daemon_threads = False

    def __init__(self, script: Script) -> None:
        super().__init__(("127.0.0.1", 0), _Exchange)
        self.script = script
        self.requests: list[list[Record]] = []
        self.refused: list[str] = []
        self.lock = threading.Lock()

    @override
    def serve_forever(self, poll_interval: float = 0.5) -> None:
        """Serve in a thread that takes no signal, and whose request threads take none either.

        The kernel gives a signal to any thread that does not block it, and Python then acts on it
        in the main thread, even while that one holds its signals.
        """
        signal.pthread_sigmask(signal.SIG_BLOCK, signal.valid_signals())
        super().serve_forever(poll_interval)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def answer(self, inputs: list[Record]) -> tuple[Item, int]:
        with self.lock:
            self.requests.append(inputs)
            index = len(self.requests)
        return self.script(inputs, index), index


class _Exchange(BaseHTTPRequestHandler):
    server: Provider
    timeout = 30

    @override
    def log_message(self, format: str, *args: object) -> None:
        """Say nothing: the receipts are the output."""

    def do_CONNECT(self) -> None:
        self._refuse()

    def do_GET(self) -> None:
        if not self.path.startswith("/"):
            self._refuse()
            return
        models = {"data": [{"id": MODEL, "object": "model"}]}
        self._send("application/json", json.dumps(models).encode())

    def do_POST(self) -> None:
        if not self.path.startswith("/"):
            self._refuse()
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        item, index = self.server.answer(as_records(as_record(body).get("input")))
        self._send("text/event-stream", response_packets(item, index))

    def _refuse(self) -> None:
        self.server.refused.append(f"{self.command} {self.path}")
        self.send_error(403)

    def _send(self, content_type: str, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)


@contextlib.contextmanager
def serving(script: Script) -> Iterator[Provider]:
    provider = Provider(script)
    # A daemon: a signal that cuts the stop below short must not leave the probe waiting for it.
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    try:
        yield provider
    finally:
        provider.shutdown()
        provider.server_close()
        thread.join()
