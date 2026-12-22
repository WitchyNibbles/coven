#!/usr/bin/python3
"""Stands in for `claude -p` in the pilot's tests: it follows a scenario and writes what a session
writes, the stream on stdout and the transcripts under `$HOME/.claude/projects`.

`FAKE_CLAUDE_SCENARIO` names a JSON file, `{"turns": [[step, ...], ...]}`. The n-th start plays the
n-th list, counted in `$HOME/.fake-claude-starts`. Each start appends its argv, environment, the
token it read, and the argv and environment of the processes above it, up to the pid in
`FAKE_HARNESS_PID`, to `<scenario>.records.jsonl`. `$HOME` outlives a turn, as in a box.

A step is an object with one of these keys. `{token}` in the text of "say" and "result" is the token that was read.

    {"say": text, "by": agent, "model": id, "usage": {...}, "stop": "end_turn"}
        One response, of the PM without "by", else of a launched agent.
    {"launch": agent, "role": "implementer", "model": id}
        The PM's Agent call, answered "async_launched", and the agent's first prompt.
    {"refused_launch": true}       an Agent call over the subagent limit
    {"notify": agent}              the task-notification that hands the agent's result to the PM
    {"skill": name, "failed": false} a Skill call of the PM and its answer
    {"solve": [tree, ...]}
        Lays the trees of a task folder over `pilot/result`, in a worktree, and commits them.
    {"shell": command}             runs in the work repo, with the token as $TOKEN
    {"connect": "host:port"}       a CONNECT through HTTPS_PROXY
    {"retry": true}                an API retry in the stream
    {"result": text, "total": usd, "subtype": "success", "is_error": false, "denials": 0}
    {"child": file}                a detached `sleep`, its pid written to the file
    {"signal": "SIGTERM"}          sent to the harness
    {"wait": seconds}
    {"exit": code}
"""

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

MODEL = "claude-sonnet-5-5"
USAGE = {"input_tokens": 1000, "output_tokens": 100}
LIMIT_REFUSAL = "Concurrent subagent limit reached"


def emit(line):
    print(json.dumps(line), flush=True)


def write(path, *records):
    """Appends the records in one write, so that a reader never sees only the first of them."""
    at = datetime.now(UTC).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps({"timestamp": at, **record}) + "\n" for record in records)
    with path.open("a", encoding="utf-8") as file:
        file.write(text)


def said(content, model=MODEL, usage=USAGE, stop="end_turn"):
    message = {
        "id": f"msg_{uuid.uuid4().hex}",
        "model": model,
        "usage": usage,
        "content": content,
        "stop_reason": stop,
    }
    return {"type": "assistant", "message": message}


def answered(call_id, words, *, failed=False, **result):
    block = {"type": "tool_result", "tool_use_id": call_id, "content": words, "is_error": failed}
    record = {"type": "user", "message": {"role": "user", "content": [block]}}
    if result:
        record["toolUseResult"] = result
    return record


def asked(words):
    return {"type": "user", "message": {"role": "user", "content": words}}


def process_words(pid):
    return {
        "argv": Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").split("\0"),
        "environ": Path(f"/proc/{pid}/environ").read_bytes().decode(errors="replace").split("\0"),
    }


def ancestors(stop):
    """The processes between this one and the harness."""
    found = []
    pid = os.getppid()
    while pid > 1 and pid != stop:
        found.append(process_words(pid))
        pid = int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[1])
    return found


class Session:
    def __init__(self, argv):
        self.token = self.read_token()
        flag = "--resume" if "--resume" in argv else "--session-id"
        self.id = argv[argv.index(flag) + 1]
        self.home = Path(os.environ["HOME"])
        self.folder = self.home / ".claude" / "projects" / "pilot-work"
        self.main = self.folder / f"{self.id}.jsonl"
        self.prompt = argv[-1]

    @staticmethod
    def read_token():
        descriptor = int(os.environ["CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"])
        with open(descriptor, "rb") as pipe:
            return pipe.read().decode()

    def turn(self):
        count = self.home / ".fake-claude-starts"
        number = int(count.read_text()) if count.exists() else 0
        count.write_text(str(number + 1))
        return number

    def start(self):
        if not self.main.exists():
            setting = {"type": "agent-setting", "agentSetting": "coven:project-manager"}
            write(self.main, setting)
        write(self.main, asked(self.prompt))
        emit({"type": "system", "subtype": "init", "session_id": self.id})

    def filled(self, text):
        return text.replace("{token}", self.token)

    def agent_file(self, name):
        return self.folder / self.id / "subagents" / f"agent-{self.agent_id(name)}.jsonl"

    def agent_id(self, name):
        return "a" + uuid.uuid5(uuid.NAMESPACE_OID, name).hex[:16]

    def respond(self, record, to=None, parent=None):
        write(to or self.main, record)
        emit({**record, "parent_tool_use_id": parent})

    # The steps

    def say(self, step):
        record = said(
            [{"type": "text", "text": self.filled(step["say"])}],
            step.get("model", MODEL),
            step.get("usage", USAGE),
            step.get("stop", "end_turn"),
        )
        if "by" not in step:
            self.respond(record)
            return
        file = self.agent_file(step["by"])
        meta = json.loads(file.with_name(f"{file.stem}.meta.json").read_text())
        self.respond(record, file, meta["toolUseId"])

    def launch(self, step):
        name = step["launch"]
        model = step.get("model", MODEL)
        call_id = f"toolu_{uuid.uuid4().hex}"
        role = "coven:" + step.get("role", "implementer")
        given = {"subagent_type": role, "prompt": "do your part"}
        call = {"type": "tool_use", "id": call_id, "name": "Agent", "input": given}
        record = said([call], stop="tool_use")
        launched = answered(
            call_id,
            "launched",
            status="async_launched",
            agentId=self.agent_id(name),
            resolvedModel=model,
        )
        records = [record, launched]
        write(self.main, *records)
        for line in records:
            emit({**line, "parent_tool_use_id": None})
        file = self.agent_file(name)
        meta = file.with_name(f"{file.stem}.meta.json")
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({"agentType": role, "toolUseId": call_id}))
        write(file, asked("do your part"))

    def refused_launch(self, _step):
        call_id = f"toolu_{uuid.uuid4().hex}"
        call = {"type": "tool_use", "id": call_id, "name": "Agent", "input": {}}
        records = [said([call], stop="tool_use"), answered(call_id, LIMIT_REFUSAL, failed=True)]
        write(self.main, *records)
        for line in records:
            emit({**line, "parent_tool_use_id": None})

    def notify(self, step):
        words = (
            f"<task-notification>\n<task-id>{self.agent_id(step['notify'])}</task-id>\n"
            "<status>completed</status>\n<summary>done</summary>\n</task-notification>"
        )
        write(self.main, asked(words))

    def skill(self, step):
        call_id = f"toolu_{uuid.uuid4().hex}"
        call = {
            "type": "tool_use",
            "id": call_id,
            "name": "Skill",
            "input": {"skill": step["skill"]},
        }
        self.respond(said([call], stop="tool_use"))
        self.respond(answered(call_id, "loaded", failed=step.get("failed", False)))

    def solve(self, step):
        work = Path.cwd()
        tree = work / ".worktrees" / "result"
        if not tree.exists():
            self.git(work, "worktree", "add", "-q", "-b", "pilot/result", tree, "main")
        for folder in step["solve"]:
            for file in sorted(Path(folder).rglob("*.txt")):
                place = tree / file.relative_to(folder).with_suffix("")
                place.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, place)
        self.git(tree, "add", "-A")
        self.git(tree, "commit", "-q", "-m", "Solution")

    def git(self, folder, *words):
        subprocess.run(
            ["git", *words], cwd=folder, check=True, stdin=subprocess.DEVNULL, timeout=30
        )

    def shell(self, step):
        subprocess.run(
            ["sh", "-ec", step["shell"]],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            env={**os.environ, "TOKEN": self.token},
            timeout=30,
        )

    def connect(self, step):
        proxy = os.environ["HTTPS_PROXY"].removeprefix("http://")
        host, _, port = proxy.rpartition(":")
        with socket.create_connection((host, int(port)), timeout=30) as door:
            door.sendall(f"CONNECT {step['connect']} HTTP/1.1\r\n\r\n".encode())
            door.recv(1024)

    def retry(self, _step):
        emit({"type": "system", "subtype": "api_retry", "attempt": 1})

    def result(self, step):
        line = {
            "type": "result",
            "subtype": step.get("subtype", "success"),
            "is_error": step.get("is_error", False),
            "result": self.filled(step["result"]),
            "permission_denials": [{"tool_name": "Bash"}] * step.get("denials", 0),
        }
        if "total" in step:
            line["total_cost_usd"] = step["total"]
        emit(line)

    def child(self, step):
        sleeper = subprocess.Popen(
            ["sleep", "60"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        Path(step["child"]).write_text(str(sleeper.pid))

    def signal(self, step):
        os.kill(int(os.environ["FAKE_HARNESS_PID"]), getattr(signal, step["signal"]))

    def wait(self, step):
        time.sleep(step["wait"])

    def exit(self, step):
        sys.exit(step["exit"])


def main():
    scenario = Path(os.environ["FAKE_CLAUDE_SCENARIO"])
    session = Session(sys.argv[1:])
    number = session.turn()
    above = []
    with contextlib.suppress(OSError):
        above = ancestors(int(os.environ.get("FAKE_HARNESS_PID", "1")))
    record = {"argv": sys.argv, "env": dict(os.environ), "token": session.token, "above": above}
    with scenario.with_name(f"{scenario.name}.records.jsonl").open("a") as records:
        records.write(json.dumps(record) + "\n")
    turns = json.loads(scenario.read_text())["turns"]
    if number >= len(turns):
        sys.exit("fake claude: the scenario has no turn for this start")
    session.start()
    for step in turns[number]:
        verb = next(key for key in step if hasattr(session, key))
        getattr(session, verb)(step)


if __name__ == "__main__":
    main()
