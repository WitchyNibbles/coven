"""Codex PreToolUse hook: the secrets check and the production guard on every call Codex shows.

The engines (deny_secrets.py, pm_permissions.py and prod_guard.py) read calls as Claude Code
describes them. This gate says each Codex call in those words and runs the engines in this process.
Exit 2 with the reason on stderr refuses the call; whatever goes wrong here refuses it too. Nothing
is ever printed on stdout, where one stray line in front of a JSON answer lets the call run.

What Codex means by a path or a name differs from what the engines read (seen with Codex CLI
0.180.0; `codex/probes/native_runtime.py` checks it, cases `mcp-names` and `patch-paths`):

- In the path of `apply_patch` and `view_image`, `~` and `$VAR` are plain names and `..` goes as
  text, before links are followed. Tabs and line ends inside it are part of the name; 0.179.0
  dropped them. Codex versions differ, so the gate refuses a path with a control character.
- An MCP tool's name has `_` for all but ASCII letters, digits and `_`, may hold a hash and may be
  cut.

A shell command that runs `apply_patch` passes only when it shows every file it names.

The role of the session comes from its record (codex_thread.py) or from COVEN_SESSION_ROLE, which
then holds it for the engines. A role that only the variable has goes on record first, and the call
is refused when it cannot. A session that coven knows nothing of has a project manager's limits.

A session with a role is judged a second time, with the Codex home in the place of Claude Code's
user folder, so that the rules that close the one close the other. A Bash command is then read a
third time with the Codex home's folder name written as `.claude`, the name those rules look for in
the code of a program. The first time comes with the environment as it is: approvals name the
command as written, and the user's own Claude Code folder stays closed too.
"""

import contextlib
import importlib
import io
import itertools
import json
import logging
import os
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Literal

# `-I` leaves this folder off sys.path. Its real path, because an update can point a link to it
# somewhere else while a call is judged.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

HOOK = "codex-tool-gate"

type Engine = Literal["deny_secrets", "pm_permissions", "prod_guard"]

UNCHECKED = "coven: could not check this call ({cause}); blocking"
# The role of a session without a record, and what a refusal by one of its limits says after its
# reason.
ASSUMED_ROLE = "pm"
ASSUMED = (
    "(coven has no role on record for this session, so a project manager's limits apply; "
    "start a new session)"
)
# The module that runs each engine, and its arguments, as in Claude Code's hooks.json.
ENTRIES: Mapping[Engine, tuple[str, tuple[str, ...]]] = {
    "deny_secrets": ("deny_secrets", ()),
    "pm_permissions": ("pm_permissions", ("--pre-tool-use",)),
    "prod_guard": ("prod_guard_gate", ()),
}
HEADERS = ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# The control characters that Codex, like `str.strip`, drops at the ends of a header line.
LINE_ENDS = " \t\r\v\f"
# A path that the production guard reads in a shell command as Codex reads it in a patch.
SHELL_PATH = re.compile(r"[A-Za-z0-9_./@%+-]+")
# What makes Codex's program read a patch: the name it is started by, or its first argument.
PATCH_PROGRAMS = ("apply_patch", "applypatch")
PATCH_ARGUMENT = "--codex-run-as-apply-patch"
MCP_PREFIX = "mcp__"
SEPARATORS = re.compile(r"[^A-Za-z0-9]+")
NAME_HASH = re.compile(r"[0-9a-f]{12}")
# Codex cuts a tool's name at 128 characters, less one or two underscores.
MAY_BE_CUT = 120
# What a cut leaves of a hash in the server's or the tool's name.
CUT_HASH = re.compile(r"(?:^|_)[0-9a-f]{1,11}\Z")
CODEX_HOME = re.compile(r"(?<![A-Za-z0-9_])CODEX_HOME(?![A-Za-z0-9_])")
CLAUDE_HOME = "CLAUDE_CONFIG_DIR"
CLAUDE_FOLDER = ".claude"


class UnreadableCallError(Exception):
    """The gate cannot tell what Codex would do with this call."""


# -- paths ------------------------------------------------------------------------------------------


def _header_paths(text: str) -> Iterator[str]:
    """The path of every line that Codex may take for a file header of a patch."""
    for line in text.split("\n"):
        header = line.strip()
        start = next((start for start in HEADERS if header.startswith(start)), None)
        if start is None:
            continue
        if CONTROL.search(line.strip(LINE_ENDS)):
            raise UnreadableCallError(f"a control character in the patch header {header!r}")
        yield header.removeprefix(start)


def patch_paths(text: str) -> list[str]:
    """The paths a patch names, as Codex reads them."""
    paths = list(_header_paths(text))
    if not paths:
        raise UnreadableCallError("a patch without a path")
    return paths


def written(path: str, cwd: str) -> tuple[str, ...]:
    """The file Codex opens for `path`, and each other file it may be: where links lead from there,
    the path as given, and where the kernel opens that (path_walk.named_places)."""
    from path_walk import named_places

    joined = os.path.join(cwd, path)
    # Codex's versions differ in what they do with a control character (the module's docstring says how)
    if CONTROL.search(joined):
        raise UnreadableCallError(f"a control character in the path {joined!r}")
    named = os.path.normpath(joined)
    places = named_places(path, cwd)
    if not places:
        raise UnreadableCallError("a path that cannot be followed")
    opened = sorted(place.path for place in places)
    return tuple(dict.fromkeys((named, os.path.realpath(named), joined, *opened)))


def _runs_a_patch(command: str) -> bool:
    import prod_guard

    return any(
        os.path.basename(word) in PATCH_PROGRAMS or PATCH_ARGUMENT in after
        for word, *after in prod_guard.programs(command)
    )


def _refuse_misread_patch(command: str) -> None:
    """Refuse a patch in a shell command when the guard, which reads it as shell text, would take
    one of its paths for another file than Codex does, or would not see the path."""
    paths = list(_header_paths(command))
    for path in paths:
        if not SHELL_PATH.fullmatch(path) or ".." in path.split("/"):
            raise UnreadableCallError(f"a shell command patches {path!r}: use the apply_patch tool")
    every_file_shown = paths and len(paths) == sum(command.count(start) for start in HEADERS)
    if not every_file_shown and _runs_a_patch(command):
        raise UnreadableCallError(
            "a shell command runs apply_patch and does not show each file on a line of its own:"
            " use the apply_patch tool"
        )


# -- names of MCP tools -----------------------------------------------------------------------------


def _name_words(name: str) -> str:
    """What Codex keeps of a tool's name: its words, without the hashes Codex adds and without the
    `mcp` in front, which it does not write twice."""
    words = [word for word in SEPARATORS.split(name) if word and not NAME_HASH.fullmatch(word)]
    return "_".join(itertools.dropwhile(lambda word: word == "mcp", words))


def same_tool(call: str, committed: str) -> bool:
    """Whether Codex may call the tool `committed` by the name `call`. A few neighbours match too:
    names that differ in their separators only, and long names that begin alike."""
    called, named = _name_words(call), _name_words(committed)
    if called == named:
        return True
    return len(call) >= MAY_BE_CUT and named.startswith(CUT_HASH.sub("", called))


def committed_names(call: str) -> tuple[str, ...]:
    """The other names by which guard.json may mean this tool. None when the store cannot be read:
    the guard then refuses the call by itself."""
    import guard_config
    import prod_guard

    try:
        config = prod_guard.read_config()
        if prod_guard.off_reason(config) is not None:
            return ()
        targets = prod_guard.load_targets(config.store).targets or []
    except (guard_config.ConfigError, prod_guard.StoreError, prod_guard.GuardError):
        return ()
    tools = dict.fromkeys(tool for target in targets for tool in target["tools"])
    return tuple(tool for tool in tools if tool != call and same_tool(call, tool))


# -- the call in the engines' words -----------------------------------------------------------------


def _text(fields: object, name: str) -> str:
    value = fields.get(name) if isinstance(fields, dict) else None
    if not isinstance(value, str) or not value:
        raise UnreadableCallError(f"no usable {name}")
    return value


def _as_file_tool(
    payload: Mapping[str, object], tool: str, paths: Sequence[str]
) -> list[tuple[Engine, dict[str, object]]]:
    cwd = _text(payload, "cwd")
    calls = [
        {**payload, "tool_name": tool, "tool_input": {"file_path": file}}
        for path in paths
        for file in written(path, cwd)
    ]
    engines: tuple[Engine, ...] = ("deny_secrets", "prod_guard")
    return [(engine, call) for call in calls for engine in engines]


def checks(payload: Mapping[str, object]) -> list[tuple[Engine, dict[str, object]]]:
    """The engines that judge this call, and the call as each is to read it."""
    tool, tool_input = _text(payload, "tool_name"), payload.get("tool_input")
    as_it_is = dict(payload)
    if tool == "Bash":
        _refuse_misread_patch(_text(tool_input, "command"))
        return [(engine, as_it_is) for engine in ENTRIES]
    if tool == "apply_patch":
        return _as_file_tool(payload, "Edit", patch_paths(_text(tool_input, "command")))
    if tool == "view_image":
        return _as_file_tool(payload, "Read", [_text(tool_input, "path")])
    names = committed_names(tool) if tool.startswith(MCP_PREFIX) else ()
    return [("prod_guard", as_it_is), *(("prod_guard", {**payload, "tool_name": n}) for n in names)]


# -- the engines ------------------------------------------------------------------------------------


@contextlib.contextmanager
def _own_state(payload: Mapping[str, object], argv: Sequence[str]) -> Iterator[io.StringIO]:
    """The process as one engine expects it, with what it says on stderr. Nothing an engine reads
    or changes here reaches the next one."""
    stdin, arguments, environ = sys.stdin, sys.argv, dict(os.environ)
    sys.stdin, sys.argv = io.StringIO(json.dumps(payload)), list(argv)
    said = io.StringIO()
    try:
        with contextlib.redirect_stderr(said):
            yield said
    finally:
        sys.stdin, sys.argv = stdin, arguments
        os.environ.clear()
        os.environ.update(environ)


def _engine_refusal(engine: Engine, payload: Mapping[str, object]) -> str | None:
    """Why the engine refuses the call, or None."""
    module, arguments = ENTRIES[engine]
    with _own_state(payload, (module, *arguments)) as said:
        code = importlib.import_module(module).main()
    if code == 0:
        return None
    if code != 2:
        raise RuntimeError(f"{engine} answered {code!r}")
    return said.getvalue().strip() or f"coven: {engine} refused this call and gave no reason"


def _for_codex_home(
    payload: Mapping[str, object], codex_home: str
) -> Iterator[Mapping[str, object]]:
    """The call in the words of the rules about Claude Code's folder: a Bash command with the
    variable of the Codex home named as Claude Code's, then with the folder's name changed too."""
    if payload["tool_name"] != "Bash":
        yield payload
        return
    command = CODEX_HOME.sub(CLAUDE_HOME, _text(payload["tool_input"], "command"))
    yield {**payload, "tool_input": {"command": command}}
    folder = re.escape(os.path.basename(codex_home))
    renamed = re.sub(rf"(?<![\w.-]){folder}(?![\w.-])", CLAUDE_FOLDER, command)
    if renamed != command:
        yield {**payload, "tool_input": {"command": renamed}}


def _naming_codex(reason: str, codex_home: str) -> str:
    """A refusal by the rules about Claude Code's folder, with the Codex home named in it."""
    claude = f"Claude Code's user folder ({codex_home}) and {os.path.expanduser('~/.claude.json')}"
    return reason.replace(claude, f"the Codex home ({codex_home})").replace(
        "Claude Code's", "Codex's"
    )


def _restricted_refusal(payload: Mapping[str, object]) -> str | None:
    """Why a session with a role may not make this call, with the Codex home in the place of Claude
    Code's folder. Targets are left out: the first judgement holds their approvals."""
    import guard_config
    import prod_guard

    role = os.environ.get(prod_guard.ROLE_VAR)
    if role is None:
        return None
    try:
        config = prod_guard.read_config()
    except guard_config.ConfigError:
        return None  # the engine has refused what reaches out, as in Claude Code
    if prod_guard.off_reason(config) is not None:
        return None
    with _own_state(payload, ()):
        codex_home = os.path.abspath(prod_guard.codex_home())
        os.environ[CLAUDE_HOME] = codex_home
        now = datetime.now(UTC)
        for call in _for_codex_home(payload, codex_home):
            if reason := prod_guard.explain(call, config.store, role, now).restricted:
                return _naming_codex(reason, codex_home)
    return None


def _take_role(payload: Mapping[str, object]) -> bool:
    """Put the role that this call is judged with where every engine reads it. Returns whether coven
    knows the session."""
    import codex_thread

    try:
        thread = codex_thread.lookup(payload, os.environ)
    except codex_thread.ThreadError as error:
        raise UnreadableCallError(str(error)) from error
    role = ASSUMED_ROLE if thread is None else thread.role
    if role is not None:  # a plain session is one without the variable
        os.environ[codex_thread.ROLE_VAR] = role
    return thread is not None


def _judged(
    payload: Mapping[str, object],
) -> tuple[str, Engine | None, Mapping[str, object]] | None:
    """Why coven refuses the call to a session with the role in the environment, or None: the
    reason, the engine that gave it (None: the second judgement) and the call that it read."""
    planned = checks(payload)
    for engine, call in planned:
        if reason := _engine_refusal(engine, call):
            return reason, engine, call
    for engine, call in planned:
        if engine == "prod_guard" and (reason := _restricted_refusal(call)):
            return reason, None, call
    return None


def _guard_refused_the_role(payload: Mapping[str, object], reason: str) -> bool:
    """Whether the guard, having refused this call, refused it for the role. When it cannot say,
    the refusal stands as it is."""
    import guard_config
    import hook_support
    import prod_guard

    # A check that did not end in time is not run a second time.
    if prod_guard.TOO_SLOW in reason:
        return False
    role = os.environ[prod_guard.ROLE_VAR]
    with _own_state(payload, ()):
        try:
            try:
                config = prod_guard.read_config()
            except guard_config.ConfigError as error:
                found = prod_guard.explain_without_config(payload, error, role)
            else:
                found = prod_guard.explain(payload, config.store, role, datetime.now(UTC))
        # In here, where the traceback does not reach the real stderr in front of the refusal.
        except Exception as error:
            logging.exception("coven %s: could not explain a refusal", HOOK)
            hook_support.log_failure(HOOK, f"could not explain a refusal ({error!r})")
            return False
    return found.restricted is not None


def _is_a_limit_of_a_role(
    engine: Engine | None, payload: Mapping[str, object], reason: str
) -> bool:
    """Whether only a session with a role gets this refusal."""
    match engine:
        case None | "pm_permissions":
            return True
        case "deny_secrets":
            return False
        case "prod_guard":
            return _guard_refused_the_role(payload, reason)


def _refusal(text: str) -> str | None:
    import hook_support

    payload = hook_support.loads(text)
    if not isinstance(payload, dict):
        raise UnreadableCallError("the payload is not an object")
    is_known = _take_role(payload)
    found = _judged(payload)
    if found is None:
        return None
    reason, engine, call = found
    # The advice to start a new session helps only against a limit that a plain session is free of.
    if is_known or not _is_a_limit_of_a_role(engine, call, reason):
        return reason
    return f"{reason} {ASSUMED}"


def main() -> int:
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            refusal = _refusal(sys.stdin.read())
        except UnreadableCallError as error:
            refusal = UNCHECKED.format(cause=error)
        # An engine that exits would otherwise end the gate with its own code, 0 included.
        except (Exception, SystemExit) as error:
            cause = f"{type(error).__name__}: {error}"
            print(UNCHECKED.format(cause=cause), file=sys.stderr)  # before the traceback
            logging.exception("coven %s: internal error; blocking", HOOK)
            return 2
    if refusal is None:
        return 0
    print(refusal, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
