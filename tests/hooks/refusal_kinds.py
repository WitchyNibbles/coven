"""How the tests read the kind of a refusal: the last sentence says whether the refusal is about the
action or about the form of the command. The helpers of both hooks' tests and of the cross-guard
corpus ask `assert_one_kind` of every refusal they see, so each refused table of the suite is
walked."""

ACTION = "This is about the action: do not reword or reroute it; send it to the GM."
NO_ROLE = "This is about the action: do not reword or reroute it; it is for the user to decide."
PLACE = (
    "This is about the action: send it to the GM. Only a read with the Read tool, or a command that"
    " neither reads nor writes that place, may take the way this message shows."
)
FORM = "This is about the form: take the way this message shows, once."
SENTENCES = (ACTION, NO_ROLE, PLACE, FORM)
LEAD = "This is about the "
MIXED = "Nothing on this line ran."
REFUSED_PART = " Refused `"
# The OpenCode plugin cuts a refusal there (MAX_MESSAGE in opencode/src/guard.ts).
OPENCODE_LIMIT = 2000


def assert_one_kind(message: str) -> None:
    """One kind for the whole message, or for each refused part of a mixed line."""
    parts = message.split(REFUSED_PART)[1:] if MIXED in message else []
    for part in parts or [message]:
        found = [sentence for sentence in SENTENCES for _ in range(part.count(sentence))]
        assert len(found) == part.count(LEAD) == 1, f"{len(found)} kinds: {part}"
        assert part.strip().endswith(found[0]), part
        assert not parts or found == [ACTION], part


def assert_a_kind_is_printed(stderr: str) -> None:
    """The same for what a hook wrote: a traceback may follow the refusal."""
    found = [sentence for sentence in SENTENCES if sentence in stderr]
    assert found, stderr
    message = stderr[: stderr.rindex(found[-1]) + len(found[-1])]
    assert_one_kind(message)
