"""Codex PreToolUse hook: the secrets check and the production guard on every call Codex shows.

The engines (deny_secrets.py, pm_permissions.py and prod_guard.py) read calls as Claude Code
describes them. This gate says each Codex call in those words and runs the engines in this process.
Exit 2 with the reason on stderr refuses the call; whatever goes wrong here refuses it too. Nothing
is ever printed on stdout, where one stray line in front of a JSON answer lets the call run.

What Codex means by a path or a name differs from what the engines read (seen with Codex CLI
0.179.0; `codex/probes/native_runtime.py` checks it, cases `mcp-names` and `patch-paths`):

- In the path of `apply_patch` and `view_image`, `~` and `$VAR` are plain names and `..` goes as
  text, before links are followed. Tabs and line ends anywhere in it are dropped.
- An MCP tool's name has `_` for all but ASCII letters, digits and `_`, may hold a hash and may be
  cut.

A session with a role is judged a second time, with the Codex home in the place of Claude Code's
user folder, so that the rules that close the one close the other. The first time comes with the
environment as it is: approvals name the command as written, and the user's own Claude Code folder
stays closed too.
"""

import contextlib
import importlib
import io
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

type Engine = Literal["deny_secrets", "pm_permissions", "prod_guard"]

UNCHECKED = "coven: could not check this call ({cause}); blocking"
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
MCP_PREFIX = "mcp__"
SEPARATORS = re.compile(r"[^A-Za-z0-9]+")
NAME_HASH = re.compile(r"[0-9a-f]{12}")
# Codex cuts a tool's name at 128 characters, less one or two underscores.
MAY_BE_CUT = 120
CODEX_HOME = re.compile(r"(?<![A-Za-z0-9_])CODEX_HOME(?![A-Za-z0-9_])")
CLAUDE_HOME = "CLAUDE_CONFIG_DIR"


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
    """The file Codex opens for `path`, and where links lead from there when that is elsewhere."""
    joined = os.path.join(cwd, path)
    if CONTROL.search(joined):  # Codex drops some of them: `a<newline>b` is the file `ab`
        raise UnreadableCallError(f"a control character in the path {joined!r}")
    named = os.path.normpath(joined)
    return tuple(dict.fromkeys((named, os.path.realpath(named))))


def _refuse_misread_patch(command: str) -> None:
    """Refuse a patch in a shell command when the guard, which reads it as shell text, would take
    one of its paths for another file than Codex does."""
    for path in _header_paths(command):
        if not SHELL_PATH.fullmatch(path) or ".." in path.split("/"):
            raise UnreadableCallError(f"a shell command patches {path!r}: use the apply_patch tool")


# -- names of MCP tools -----------------------------------------------------------------------------


def _name_words(name: str) -> str:
    """What Codex keeps of a tool's name: its words, without the hashes Codex adds."""
    words = SEPARATORS.split(name)
    return "_".join(word for word in words if word and not NAME_HASH.fullmatch(word))


def same_tool(call: str, committed: str) -> bool:
    """Whether Codex may call the tool `committed` by the name `call`. A few neighbours match too:
    names that differ in their separators only."""
    called, named = _name_words(call), _name_words(committed)
    return called == named or (len(call) >= MAY_BE_CUT and named.startswith(called))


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


def _for_codex_home(payload: Mapping[str, object]) -> Mapping[str, object]:
    """The call with the variable of the Codex home named as Claude Code's."""
    if payload["tool_name"] != "Bash":
        return payload
    command = CODEX_HOME.sub(CLAUDE_HOME, _text(payload["tool_input"], "command"))
    return {**payload, "tool_input": {"command": command}}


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
        codex_home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
        os.environ[CLAUDE_HOME] = codex_home
        now = datetime.now(UTC)
        return prod_guard.explain(_for_codex_home(payload), config.store, role, now).restricted


def _refusal(text: str) -> str | None:
    import hook_support

    payload = hook_support.loads(text)
    if not isinstance(payload, dict):
        raise UnreadableCallError("the payload is not an object")
    planned = checks(payload)
    for engine, call in planned:
        if reason := _engine_refusal(engine, call):
            return reason
    for engine, call in planned:
        if engine == "prod_guard" and (reason := _restricted_refusal(call)):
            return reason
    return None


def main() -> int:
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            refusal = _refusal(sys.stdin.read())
        except UnreadableCallError as error:
            refusal = UNCHECKED.format(cause=error)
        # An engine that exits would otherwise end the gate with its own code, 0 included.
        except (Exception, SystemExit) as error:
            logging.exception("coven codex-tool-gate: internal error; blocking")
            refusal = UNCHECKED.format(cause=f"{type(error).__name__}: {error}")
    if refusal is None:
        return 0
    print(refusal, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
