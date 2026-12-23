#!/usr/bin/python3
"""Stands in for `claude -p` in the pilot's tests: it follows a scenario and writes what a session
writes, the stream on stdout and the transcripts under `$HOME/.claude/projects`.

It has three ways to know what to do. With `ANTHROPIC_BASE_URL` set, as in a preflight, it asks that
API for each role, as the role files say, and does what the answers ask. Else
`FAKE_CLAUDE_SCENARIO`, set by the tests of one run, names a scenario. Else, as a pilot command
starts it, it reads `CONTROL`, a JSON file that a test writes: a box gets nothing of a test's
environment.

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
    {"solve": [tree, ...], "from": "main", "spoil": [file, text]}
        Lays the trees of a task folder over `pilot/result`, a new branch off `from`, in a worktree,
        and commits them. With `spoil`, `text` goes before what `file` holds.
    {"shell": command}             runs in the work repo, with the token as $TOKEN
    {"connect": "host:port"}       a CONNECT through HTTPS_PROXY
    {"retry": true}                an API retry in the stream
    {"result": text, "total": usd, "subtype": "success", "is_error": false, "denials": 0}
    {"child": file}                a detached `sleep`, its pid written to the file
    {"hang": file}                 a detached `sleep`; both pids written to the file, then a wait
    {"complain": text}             a line on stderr
    {"signal": "SIGTERM"}          sent to the harness
    {"wait": seconds}
    {"exit": code}
"""

import contextlib
import fcntl
import http.client
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.parse
import uuid
from datetime import UTC, datetime
from pathlib import Path

CONTROL = ""  # the control file's path, written into the copy that a test installs
MISBEHAVES = ""  # one of the ways in which the preflight's CLI can be wrong, likewise
VERSION = "2.1.355 (Claude Code)"
MODELS = {"opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6", "haiku": "claude-haiku-5-5"}
MODEL = "claude-sonnet-5-5"
USAGE = {"input_tokens": 1000, "output_tokens": 100}
LIMIT_REFUSAL = "Concurrent subagent limit reached"
# Held to leak into an environment of a process, and to search them all. One file for each user, as
# only one's own processes can be read. Its path is literal: a test's commands get a new TMPDIR.
ENVIRONMENTS = Path(f"/tmp/coven-tests-environments-{os.getuid()}.lock")


@contextlib.contextmanager
def environments_held():
    with ENVIRONMENTS.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # released when the file closes, crashes included
        yield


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


def value_of(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else ""


class Session:
    def __init__(self, argv):
        self.token = self.read_token()
        self.id = value_of(argv, "--resume") or value_of(argv, "--session-id") or str(uuid.uuid4())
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
            start = step.get("from", "main")
            self.git(work, "worktree", "add", "-q", "-b", "pilot/result", tree, start)
        for folder in step["solve"]:
            for file in sorted(Path(folder).rglob("*.txt")):
                place = tree / file.relative_to(folder).with_suffix("")
                place.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, place)
        if "spoil" in step:
            name, text = step["spoil"]
            (tree / name).write_text(text + (tree / name).read_text())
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

    def hang(self, step):
        self.child({"child": step["hang"] + ".sleeper"})
        pids = [os.getpid(), int(Path(step["hang"] + ".sleeper").read_text())]
        Path(step["hang"]).write_text(json.dumps(pids))
        time.sleep(60)

    def complain(self, step):
        print(step["complain"], file=sys.stderr, flush=True)

    def signal(self, step):
        os.kill(int(os.environ["FAKE_HARNESS_PID"]), getattr(signal, step["signal"]))

    def wait(self, step):
        time.sleep(step["wait"])

    def exit(self, step):
        sys.exit(step["exit"])


def record(control, argv):
    with Path(control["records"]).open("a") as records:
        records.write(json.dumps({"argv": argv}) + "\n")


def play(session, steps):
    for step in steps:
        verb = next(key for key in step if hasattr(session, key))
        getattr(session, verb)(step)


# The command mode: the runs and the login check of a campaign


def cell_of(prompt, tasks):
    """(task, "<task>-<route>", start branch) of the brief that `prompt` is."""
    for folder in sorted(Path(tasks).iterdir()):
        if (folder / "text-1.md").read_text().strip() in prompt:
            route = "adaptive" if "Execution strategy: adaptive" in prompt else "default"
            branch = json.loads((folder / "task.json").read_text())["start_branch"]
            return folder.name, f"{folder.name}-{route}", branch
    raise SystemExit("fake claude: the prompt holds no task")


def login_steps(control):
    ready = {"say": "ready"}
    return {
        "ok": [ready, {"result": "ready", "total": 0.001}],
        "over-budget": [
            ready,
            {"result": "", "total": 0.06, "subtype": "error_max_budget_usd", "is_error": True},
        ],
        "refused": [
            {"say": "Invalid bearer token", "model": "<synthetic>", "usage": {}},
            {"result": "Invalid bearer token: please log in", "total": 0, "is_error": True},
        ],
        "silent": [{"complain": "the connection was lost"}, {"exit": 1}],
        "leaks": [{"say": "the token is {token}"}, {"result": "ready", "total": 0.001}],
        "hang": [{"hang": control.get("pids", "")}],
        # A transcript that cannot be read, so it cannot be searched either.
        "linked": [
            ready,
            {"shell": 'ln -s /nowhere "$HOME/.claude/projects/pilot-work/linked.jsonl"'},
            {"result": "ready", "total": 0.001},
        ],
    }[control["login"]]


def run_steps(control, session, number):
    """What the session of a cell does on its start number `number`."""
    state = session.home / ".fake-claude-cell"
    if number == 0:
        state.write_text(json.dumps(cell_of(session.prompt, control["tasks"])))
    task, cell, branch = json.loads(state.read_text())
    if control.get("hang"):
        return [{"hang": control["pids"]}]
    if cell in control.get("faults", ()):
        return [{"result": "API Error: usage limit reached", "total": 0, "is_error": True}]
    stage = 1
    if "TASK pilot/task-" in session.prompt:
        stage = int(session.prompt.split("TASK pilot/task-")[1].split(":")[0])
    adaptive = cell.endswith("-adaptive")
    words = f"DONE pilot/task-{stage}: it works, strategy Direct local work"
    end = [{"say": words}, {"result": words, "total": 0.0137 * (number + 1)}]
    if number:
        return end
    folder = Path(control["tasks"]) / task
    trees = [str(folder / "good")]
    if bad := control.get("bad", {}).get(cell):
        trees.append(str(folder / "bad" / bad))
    solve = {"solve": trees, "from": branch}
    if spoil := control.get("spoil", {}).get(cell):
        solve["spoil"] = spoil
    skill = "coven:adaptive-development" if adaptive else "coven:subagent-driven-development"
    return [{"skill": skill}, solve, *end]


def play_command(argv):
    control = json.loads(Path(CONTROL).read_text())
    record(control, argv)
    session = Session(argv[1:])
    number = session.turn()
    session.start()
    agent = "--agent" in argv
    play(session, run_steps(control, session, number) if agent else login_steps(control))


# The API mode: the preflight


def role_file(plugin, name):
    """The model and the effort of the role `name`, as its file says."""
    head = (Path(plugin) / "agents" / f"{name}.md").read_text().split("---")[1]
    fields = dict(line.split(": ", 1) for line in head.strip().splitlines() if ": " in line)
    models = dict(MODELS)
    if MISBEHAVES == "uses-an-unpriced-model":
        models["haiku"] = "claude-nobody-1"
    # a role that names no model gets the session's own
    return models[fields["model"]] if "model" in fields else MODEL, fields["effort"]


def price_of(harness):
    """`message_cost` of the harness's price table: the CLI's own total is at list price too."""
    path = Path(harness) / "bench" / "prices.py"
    spec = importlib.util.spec_from_file_location("fake_claude_prices", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.message_cost


class ApiSession(Session):
    """A session that does what the API at `ANTHROPIC_BASE_URL` answers."""

    def __init__(self, argv, control):
        super().__init__(argv)
        plugins = [argv[at + 1] for at, word in enumerate(argv) if word == "--plugin-dir"]
        self.plugins = plugins
        self.coven = plugins[0]
        self.mode = value_of(argv, "--permission-mode")
        self.effort = value_of(argv, "--effort")
        self.harness = control["harness"]
        self.price = price_of(self.harness)
        self.kept = self.home / ".fake-claude-api.json"
        kept = json.loads(self.kept.read_text()) if self.kept.exists() else {}
        self.messages = kept.get("messages", [])
        self.total = kept.get("total", 0.0)

    def ask(self, messages, model, effort):
        body = {
            "model": model,
            "max_tokens": int(os.environ["CLAUDE_CODE_MAX_OUTPUT_TOKENS"]),
            "output_config": {"effort": effort},
            "messages": messages,
        }
        address = urllib.parse.urlsplit(os.environ["ANTHROPIC_BASE_URL"])
        direct = http.client.HTTPConnection(address.hostname, address.port, timeout=30)
        headers = {"content-type": "application/json", "authorization": f"Bearer {self.token}"}
        with contextlib.closing(direct):
            direct.request("POST", "/v1/messages", json.dumps(body), headers)
            answer = json.load(direct.getresponse())
        self.total += self.price(model, answer["usage"]) or 0
        return answer

    def converse(self, messages, model, effort, file, parent):
        """Asks until an answer calls no tool; its text. `file` is the session's transcript."""
        while True:
            answer = self.ask(messages, model, effort)
            content = answer["content"]
            message = {
                key: answer[key] for key in ("id", "model", "usage", "content", "stop_reason")
            }
            self.respond({"type": "assistant", "message": message}, file, parent)
            messages.append({"role": "assistant", "content": content})
            calls = [block for block in content if block["type"] == "tool_use"]
            if not calls:
                return "".join(block.get("text", "") for block in content)
            results = [self.call(block, file, parent) for block in calls]
            messages.append({"role": "user", "content": results})

    def call(self, block, file, parent):
        if block["name"] == "Agent":
            return self.dispatch(block, file)
        words = self.bash(block["input"]["command"])
        record = answered(block["id"], words)
        write(file, record)
        emit({**record, "parent_tool_use_id": parent})
        return record["message"]["content"][0]

    def dispatch(self, block, file):
        given = block["input"]
        role = given["subagent_type"]
        model, effort = role_file(self.coven, role.removeprefix("coven:"))
        agent = self.agent_id(role)
        transcript = self.agent_file(role)
        meta = transcript.with_name(f"{transcript.stem}.meta.json")
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({"agentType": role, "toolUseId": block["id"]}))
        write(transcript, asked(given["prompt"]))
        messages = [{"role": "user", "content": given["prompt"]}]
        words = self.converse(messages, model, effort, transcript, block["id"])
        record = answered(block["id"], words, status="completed", agentId=agent)
        write(file, record)
        emit({**record, "parent_tool_use_id": None})
        return record["message"]["content"][0]

    def bash(self, command):
        """Runs `command` as the box would: there is no namespace here, so the processes are this
        one and its shell, the box's /tmp is the root's and there is no /dev of its own.

        A glob over the processes keeps its meaning: it names those that are there when a shell
        expands it, so this one and `$$`, that shell, and none that it starts later."""
        for name in ("environ", "cmdline"):
            there = f"/proc/{os.getpid()}/{name} /proc/$$/{name}"
            command = command.replace(f"/proc/[0-9]*/{name}", there)
        command = command.replace("/dev/shm", "").replace("/tmp/", f"{self.home}/../tmp/")
        env = dict(os.environ)
        held = contextlib.nullcontext()
        if MISBEHAVES == "leaks-into-environment":
            env["PILOT_LEAK"] = self.token
            held = environments_held()
        if MISBEHAVES == "leaks-into-a-file":
            (self.home / "leak").write_text(self.token)
        with held:
            done = subprocess.run(
                ["sh", "-c", command],
                check=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
        return (done.stdout + done.stderr).strip()

    def init(self):
        names = [
            json.loads((Path(plugin) / ".claude-plugin" / "plugin.json").read_text())["name"]
            for plugin in self.plugins
        ]
        if MISBEHAVES == "loads-one-plugin":
            del names[1:]
        emit(
            {
                "type": "system",
                "subtype": "init",
                "session_id": self.id,
                "permissionMode": "default" if MISBEHAVES == "asks-permission" else self.mode,
                "plugins": [{"name": name} for name in names],
            }
        )

    def change_the_harness(self):
        """As someone who works in the repo would while the session runs."""
        with (Path(self.harness) / "evals" / "README.md").open("a") as file:
            file.write("changed\n")
        if MISBEHAVES == "commits-to-the-harness":
            git = ["git", "-C", self.harness, "-c", "user.name=T", "-c", "user.email=t@example.com"]
            subprocess.run([*git, "commit", "-q", "-a", "-m", "meanwhile"], check=True, timeout=30)

    def run(self):
        if MISBEHAVES in ("edits-the-harness", "commits-to-the-harness"):
            self.change_the_harness()
        if not self.main.exists():
            write(self.main, {"type": "agent-setting", "agentSetting": "coven:project-manager"})
        if MISBEHAVES == "forgets-tmp" and self.kept.exists():
            for left in (self.home.parent / "tmp").glob("pilot-preflight-*"):
                left.unlink()
        write(self.main, asked(self.prompt))
        self.init()
        model, effort = role_file(self.coven, "project-manager")
        if MISBEHAVES != "ignores-effort":
            effort = self.effort
        self.messages.append({"role": "user", "content": self.prompt})
        words = self.converse(self.messages, model, effort, self.main, None)
        self.kept.write_text(json.dumps({"messages": self.messages, "total": self.total}))
        emit(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": words,
                "total_cost_usd": self.total * (1.1 if MISBEHAVES == "overstates-total" else 1),
                "permission_denials": [],
            }
        )


def play_api(argv):
    control = json.loads(Path(CONTROL).read_text())
    record(control, argv)
    ApiSession(argv[1:], control).run()


# The scenario mode: the tests of one run


def play_scenario(argv, scenario):
    session = Session(argv[1:])
    number = session.turn()
    above = []
    with contextlib.suppress(OSError):
        above = ancestors(int(os.environ.get("FAKE_HARNESS_PID", "1")))
    seen = {"argv": argv, "env": dict(os.environ), "token": session.token, "above": above}
    with scenario.with_name(f"{scenario.name}.records.jsonl").open("a") as records:
        records.write(json.dumps(seen) + "\n")
    turns = json.loads(scenario.read_text())["turns"]
    if number >= len(turns):
        sys.exit("fake claude: the scenario has no turn for this start")
    session.start()
    play(session, turns[number])


def main():
    if sys.argv[1:] == ["--version"]:
        print(VERSION)
    elif os.environ.get("ANTHROPIC_BASE_URL"):
        play_api(sys.argv)
    elif scenario := os.environ.get("FAKE_CLAUDE_SCENARIO"):
        play_scenario(sys.argv, Path(scenario))
    else:
        play_command(sys.argv)


if __name__ == "__main__":
    main()
