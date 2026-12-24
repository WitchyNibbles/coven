"""Codex SessionStart hook: put the role of the session on record (see codex_thread.py).

A restricted session says so when it starts, to the user and to the model. A plain one says nothing,
and so does a session that coven knows nothing of: codex_tool_gate.py tells it on the first refusal.

Always exits 0: a hook that blocks a session's start ends the session without a word. When the role
cannot be recorded the user is told, and the gate refuses what it cannot judge.
"""

import contextlib
import json
import logging
import os
import sys

# `-I` leaves this folder off sys.path. Its real path, because an update can point a link to it
# somewhere else in the meantime.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

HOOK = "codex-session"
RESTRICTED = "coven: restricted session (role {role!r})"
FAILED = (
    "coven: could not record the role of this session ({cause}). coven will refuse the calls of "
    "this session, or at least those that a project manager may not make."
)


def _answer(text: str) -> dict[str, object] | None:
    import codex_thread
    import hook_support

    payload = hook_support.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("the payload is not an object")
    thread = codex_thread.bind(payload, os.environ)
    if thread is None or thread.role is None:
        return None
    line = RESTRICTED.format(role=thread.role)
    context = {"hookEventName": "SessionStart", "additionalContext": line}
    return {"systemMessage": line, "hookSpecificOutput": context}


def _failure(error: BaseException) -> dict[str, object]:
    cause = f"{type(error).__name__}: {error}"
    with contextlib.suppress(Exception, SystemExit):  # hook_support may be what is broken
        import hook_support

        hook_support.log_failure(HOOK, cause)
    return {"systemMessage": FAILED.format(cause=cause)}


def main() -> int:
    try:
        answer = _answer(sys.stdin.read())
    # A sibling that exits while it is imported must not end the session either.
    except (Exception, SystemExit) as error:
        logging.exception("coven %s: could not record the role", HOOK)
        answer = _failure(error)
    if answer is not None:
        print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
