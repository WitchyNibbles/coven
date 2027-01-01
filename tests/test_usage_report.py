"""bench/usage_report.py: what it counts from sessions, what it prints, and what it refuses.

Every session is invented for a shop and its orders; transcripts are built under `tmp_path`."""

import json
import os
import subprocess
import sys
from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

import pytest
from support import REPO, load_module
from transcript_lines import (
    OPUS,
    assistant,
    line,
    prompt,
    tool_result,
    tool_use,
    usage_of,
    write_lines,
)

BENCH = REPO / "bench"
MILLION = 1_000_000
FIRST_DAY, LAST_DAY = date(2026, 11, 23), date(2026, 12, 18)
NOON = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


@pytest.fixture(scope="module")
def report() -> Iterator[ModuleType]:
    """The module, loaded as `python3 bench/usage_report.py` runs it: its folder is on sys.path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(BENCH))
        yield load_module(BENCH / "usage_report.py", "coven_test_usage_report", register=True)


def transcripts() -> ModuleType:
    """The reader the report imports; the `report` fixture has loaded it."""
    return sys.modules["usage_transcripts"]


def window(report: ModuleType, since: date = FIRST_DAY, until: date = LAST_DAY) -> object:
    return report.Window(since, until)


def message(
    at: datetime = NOON,
    *,
    output: int = 1,
    model: str = OPUS,
    context: int = 0,
    name: str = "m",
) -> object:
    usage = {"input_tokens": context, "output_tokens": output}
    return transcripts().Message(f"{name}-{at.isoformat()}-{output}-{context}", at, model, usage)


def call(
    tool: str,
    text: str = "",
    *,
    at: datetime = NOON,
    ended: datetime | None = None,
    failed: bool = False,
) -> object:
    return transcripts().Call(tool, at, ended, failed, text, ())


def ask(*dialogs: object, at: datetime = NOON) -> object:
    return transcripts().Call("AskUserQuestion", at, None, False, "", dialogs)


def session(
    role: str,
    *calls: object,
    messages: Sequence[object] = (),
    unread: int = 0,
) -> object:
    return transcripts().Session(role, tuple(messages), tuple(calls), unread)


def counted(
    report: ModuleType, sessions: Sequence[object], store: Path = Path("/shop/memory")
) -> object:
    return report.count(iter(sessions), window(report), store)


def sent(text: str, at: datetime = NOON) -> object:
    return call("SendMessage", text, at=at)


# --- the window -----------------------------------------------------------------------------------


def test_window_counts_both_days_in_full(report: ModuleType) -> None:
    edges = [
        datetime(2026, 11, 22, 23, 59, 59, tzinfo=UTC),
        datetime(2026, 11, 23, 0, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 18, 23, 59, 59, tzinfo=UTC),
        datetime(2026, 12, 19, 0, 0, 0, tzinfo=UTC),
    ]
    # 01:00 at +02:00 is 23:00 of the day before in UTC: outside.
    edges.append(datetime(2026, 11, 23, 1, 0, 0, tzinfo=timezone(timedelta(hours=2))))
    shop = session(
        "implementer",
        *(call("Glob", "src *.py", at=at) for at in edges),
        messages=[message(at, output=MILLION) for at in edges],
    )

    result = counted(report, [shop])

    assert result.roles["implementer"].dollars == pytest.approx(2 * 20)
    assert result.grep_and_glob.total == 2


def test_a_session_with_nothing_in_the_window_is_not_counted(report: ModuleType) -> None:
    before = NOON - timedelta(days=60)
    old = session("pm", sent("QUESTION: x", before), messages=[message(before)])
    current = session("pm", messages=[message()])

    result = counted(report, [old, current])

    assert result.roles["pm"].sessions == 1
    assert result.questions == 0


# --- cost -----------------------------------------------------------------------------------------


def test_cost_is_per_role_with_a_share_and_a_cost_per_finished_task(report: ModuleType) -> None:
    pm = session(
        "pm",
        sent("DONE shop/1"),
        sent("DONE shop/2"),
        messages=[message(output=MILLION // 2)],
    )
    reviewer = session("reviewer", messages=[message(output=MILLION // 2)])
    reviewer_more = session("reviewer", messages=[message(output=MILLION)])

    result = counted(report, [pm, reviewer, reviewer_more])
    text = report.render(result)

    assert result.roles["pm"].dollars == pytest.approx(10)
    assert result.roles["reviewer"].dollars == pytest.approx(30)
    assert result.roles["reviewer"].sessions == 2
    assert result.dollars == pytest.approx(40)
    rows = [row.split() for row in text.splitlines()]
    assert ["pm", "1", "10.00", "25.0%", "0"] in rows
    assert ["total", "3", "40.00", "100.0%", "0"] in rows
    assert "  cost per finished task: 20.00 USD" in text


def test_requests_over_100000_context_tokens_are_counted_per_role(report: ModuleType) -> None:
    shop = session(
        "explorer",
        messages=[
            message(context=100_000, name="at-limit"),
            message(context=100_001, name="over"),
            message(context=500_000, name="far-over", model="claude-future-9"),
        ],
    )

    assert counted(report, [shop]).roles["explorer"].long_context_requests == 2


def test_finished_task_counts_once(report: ModuleType) -> None:
    first = session("pm", sent("DONE shop/3"), sent("DONE shop/3: all green"))
    second = session("pm", sent("DONE shop/3"), sent("DONE shop/4"))
    not_a_pm = session("implementer", sent("DONE shop/5"))
    late = session("pm", sent("x" * 200 + " DONE shop/6"))
    outside = session("pm", sent("DONE shop/7", NOON - timedelta(days=90)))

    result = counted(report, [first, second, not_a_pm, late, outside])

    assert result.finished_tasks == 2


@pytest.mark.parametrize(
    ("message_text", "tasks"),
    [
        pytest.param("DONE a/1 and a/2: merged", 2, id="and"),
        pytest.param("DONE a/1, a/2 and a/3: merged", 3, id="comma-and-and"),
        pytest.param("DONE a/1 & a/2 + a/3", 3, id="ampersand-and-plus"),
        pytest.param("DONE shop/14 and shop/14b: merged", 2, id="counted-as-written"),
        pytest.param("DONE shop/3: see docs/plan", 1, id="path-after-the-colon"),
        pytest.param("DONE shop/3 and then docs/plan", 1, id="id-later-in-the-sentence"),
        pytest.param("DONE shop/3\nand shop/4", 1, id="line-end"),
        pytest.param("STATUS DONE shop/3 and shop/4: x", 2, id="after-other-words"),
    ],
)
def test_finished_tasks_are_the_ids_listed_after_done(
    report: ModuleType, message_text: str, tasks: int
) -> None:
    result = counted(report, [session("pm", sent(message_text))])

    assert result.finished_tasks == tasks


def test_a_task_id_ends_on_a_word_character_and_keeps_its_inner_dots(report: ModuleType) -> None:
    with_period = session("pm", sent("DONE shop/3."), sent("DONE shop/3"))
    version = session("pm", sent("DONE shop/26.2: x"), sent("DONE shop/26: y"))

    assert counted(report, [with_period]).finished_tasks == 1
    assert counted(report, [version]).finished_tasks == 2


def test_messages_without_a_price_are_reported(report: ModuleType) -> None:
    shop = session(
        "gm",
        messages=[
            message(model="claude-future-9", name="a"),
            message(model="claude-future-9", name="b", output=2),
            message(output=MILLION),
        ],
    )

    result = counted(report, [shop])

    assert result.unpriced_messages == 2
    assert result.dollars == pytest.approx(20)
    assert "  messages with no price: 2" in report.render(result)


# --- waiting --------------------------------------------------------------------------------------


def test_wait_hours_skip_a_call_that_never_ended_or_ran_over_two_hours(report: ModuleType) -> None:
    def bash(command: str, lasted: timedelta | None) -> object:
        return call("Bash", command, ended=None if lasted is None else NOON + lasted)

    gm = session(
        "gm",
        bash("sleep 30 && gh run view", HOUR),
        bash("sleep 30", None),
        bash("sleep 30", 3 * HOUR),
        bash("ls orders", HOUR),
        bash("sleep 30", 2 * HOUR),
        call("Read", "sleep 30", ended=NOON + HOUR),
    )
    pm = session(
        "pm",
        bash("tail -f orders.log", HOUR // 2),
        bash("until test -f done; do sleep 1; done", HOUR // 2),
        bash("gh run watch --watch", HOUR // 2),
    )

    result = counted(report, [gm, pm])

    assert result.roles["gm"].wait_hours == pytest.approx(3)
    assert result.roles["pm"].wait_hours == pytest.approx(1.5)
    assert result.roles["reviewer"].wait_hours == 0


# --- questions ------------------------------------------------------------------------------------


def test_questions_and_production_steps_are_a_median_per_pm_session(report: ModuleType) -> None:
    def pm(questions: int, steps: int) -> object:
        return session(
            "pm",
            *(sent("QUESTION: which price?") for _ in range(questions)),
            *(sent("PROD-STEP: restart the shop") for _ in range(steps)),
            messages=[message()],
        )

    gm = session("gm", sent("QUESTION: not a PM"), sent("PROD-STEP: no"))
    late = session("pm", sent("z" * 200 + "QUESTION: too late"))

    idle = session("pm", messages=[message()])

    result = counted(report, [pm(1, 0), pm(3, 0), pm(2, 1), gm, late, idle])

    assert (result.questions, result.questions_per_pm_session) == (6, 1)
    assert (result.prod_steps, result.prod_steps_per_pm_session) == (1, 0)


CHORE_QUESTIONS = {
    "fetch": "may I run git fetch to see the new orders?",
    "fetch-in-folder": "may I run git -C /srv/shop fetch before I start?",
    "refresh-origin": "shall I refresh my origin before the next task?",
    "push": "can I git push the order fix?",
    "push-words": "can I push this branch for the orders page now?",
    "push-one-more": "may I push one more commit?",
    "pr-create": "ok to run gh pr create for the orders fix?",
    "pr-open": "may I open the two PRs for the shop?",
    "pr-edit-text": "may I update the description of the PR to list the orders?",
    "merge": "may I git merge the base into the shop branch?",
    "merge-into-branch": "may I merge main into my feature branch?",
    "ci-run": "may I look at gh run view for the failed order build?",
    "ci-rerun": "should I rerun the failed CI for the invoice tests?",
    "ci-logs": "may I read the CI logs of the order build?",
    "hook-refusal": "pm-permissions refused the call, what now?",
    "ignoring-case": "MAY I GIT PUSH THE ORDER FIX?",
}


@pytest.mark.parametrize("question", CHORE_QUESTIONS.values(), ids=list(CHORE_QUESTIONS))
def test_question_that_is_a_chore(report: ModuleType, question: str) -> None:
    result = counted(report, [session("pm", sent(f"QUESTION: {question}"))])

    assert (result.questions, result.chores) == (1, 1)


DECISIONS = [
    "which of the two prices should the invoice use?",
    "may I delete the test orders?",
    "#12 conflicts with the base in a file that is not ours: which side wins?",
    "does the owner want the push notifications off?",
    "should we merge both order lists?",
    "who merges the PR?",
    "should the refund page show the shipping fee?",
]


@pytest.mark.parametrize("question", DECISIONS)
def test_question_that_is_a_decision(report: ModuleType, question: str) -> None:
    result = counted(report, [session("pm", sent(f"QUESTION: {question}"))])

    assert (result.questions, result.chores) == (1, 0)


def test_a_chore_is_read_in_the_300_characters_from_question_only(report: ModuleType) -> None:
    before = "I will git push later. " + "a" * 100 + " QUESTION: which price?"
    after_300 = "QUESTION: " + "b" * 300 + " git push"
    inside_300 = "QUESTION: " + "b" * 280 + " git push"
    shop = session(
        "pm",
        sent(before),
        sent(after_300),
        sent(inside_300),
    )

    assert counted(report, [shop]).chores == 1


# --- memory ---------------------------------------------------------------------------------------


def memory_block(text: str) -> list[list[str]]:
    """The rows of the Memory block of a report, each split into its words."""
    block = text.split("\nMemory (")[1].split("\n\n")[0]
    return [row.split() for row in block.splitlines()[2:]]  # past the heading and the columns


def test_memory_lookups_split_searches_reads_and_failures(report: ModuleType) -> None:
    store = Path("/shop/memory")
    searching = session(
        "pm",
        call("Bash", "coven memory search refunds"),
        call("Bash", "coven memory search invoices", failed=True),
        call("Grep", f"{store}/entries refund"),
        call("Glob", f"{store} *.md", failed=True),
        call("Bash", f"rg refunds {store}"),
        call("Bash", "grep -r refunds /shop/orders"),
        call("Read", f"{store}/entries/refunds.md"),
        call("Bash", f"cat {store}/index.md", failed=True),
        call("Grep", "/shop/src orders"),
        call("Bash", f"ls {store}-old"),
        call("Bash", f"ls /backup{store}"),
    )
    reading_only = session("gm", call("Read", f"{store}/entries/prices.md"))
    out_of_window = session(
        "gm", call("Bash", "coven memory search x", at=NOON - timedelta(days=90))
    )

    result = counted(report, [searching, reading_only, out_of_window], store)

    pm, gm, total = result.memory["pm"], result.memory["gm"], result.memory_total
    assert (pm.searches, pm.other, pm.reads_after_search) == (
        report.Count(5, 2),
        report.Count(2, 1),
        1,
    )
    assert (gm.searches, gm.other, gm.reads_after_search) == (report.Count(), report.Count(1, 0), 0)
    assert (total.searches, total.other, total.reads_after_search) == (
        report.Count(5, 2),
        report.Count(3, 1),
        1,
    )
    assert (result.grep_and_glob.total, result.grep_and_glob.failed) == (3, 1)
    rows = memory_block(report.render(result))
    assert ["gm", "0", "0", "1", "0", "0"] in rows
    assert ["pm", "5", "2", "2", "1", "1"] in rows
    assert ["total", "5", "2", "3", "1", "1"] in rows
    assert ["Grep", "and", "Glob", "calls:", "3", "(failed", "1)"] in rows
    assert [row[0] for row in rows if row[0] in report.ROLES] == ["gm", "pm"]


def test_the_memory_heading_says_a_failed_search_counts_for_the_reads(report: ModuleType) -> None:
    store = Path("/shop/memory")
    failing = session(
        "pm",
        call("Bash", "coven memory search refunds", failed=True),
        call("Read", f"{store}/entries/refunds.md"),
    )

    result = counted(report, [failing], store)

    assert result.memory["pm"].reads_after_search == 1
    heading = report.render(result).split("\nMemory (")[1].splitlines()[0]
    assert (
        heading
        == "other: calls that name the store; reads: Reads in it after a search, a failed one too)"
    )


def test_two_roles_with_different_results_stay_apart(report: ModuleType) -> None:
    broken = session("gm", *(call("Bash", "coven memory search x", failed=True) for _ in range(3)))
    working = session("pm", *(call("Bash", "coven memory search x") for _ in range(3)))

    result = counted(report, [broken, working])

    assert result.memory["gm"].searches == report.Count(3, 3)
    assert result.memory["pm"].searches == report.Count(3, 0)
    assert result.memory_total.searches == report.Count(6, 3)


def test_a_message_that_names_the_store_is_not_a_lookup(report: ModuleType) -> None:
    store = Path("/shop/memory")
    shop = session("pm", sent(f"QUESTION: may I change {store}/prices.md?"))

    assert counted(report, [shop], store).memory_total.other == report.Count()


def test_a_read_after_a_search_made_before_the_window_still_counts(report: ModuleType) -> None:
    store = Path("/shop/memory")
    shop = session(
        "pm",
        call("Bash", "coven memory search x", at=NOON - timedelta(days=90)),
        call("Read", f"{store}/a.md"),
    )

    assert counted(report, [shop], store).memory_total.reads_after_search == 1


def test_the_store_may_be_written_with_the_home_folder(
    report: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    store = tmp_path / "home" / "shop-memory"
    shop = session(
        "gm",
        call("Read", "~/shop-memory/a.md"),
        call("Bash", "cat $HOME/shop-memory/b.md"),
        call("Bash", "cat ${HOME}/shop-memory/f.md"),
        call("Read", f"{store}/c.md"),
        call("Read", "~/shop-memory-old/d.md"),
        call("Read", "~/other/shop-memory/e.md"),
    )

    assert counted(report, [shop], store).memory_total.other == report.Count(4)


def test_the_store_may_end_a_sentence_but_not_start_a_file_name(report: ModuleType) -> None:
    store = Path("/shop/memory")
    shop = session(
        "gm",
        call("Bash", f"echo the notes are in {store}."),
        call("Bash", f"echo the notes are in {store}. Next line"),
        call("Bash", f"cat {store}.old"),
        call("Bash", f"cat {store}.md"),
        call("Bash", f"cat {store}.. x"),
    )

    assert counted(report, [shop], store).memory_total.other == report.Count(2)


# --- dialogs --------------------------------------------------------------------------------------


def test_dialogs_are_counted_asked_answered_recommended_and_taken(report: ModuleType) -> None:
    def dialog(*, recommended: bool, answered: bool, took: bool) -> object:
        return transcripts().Dialog(recommended, answered, took)

    asked = ask(
        dialog(recommended=True, answered=True, took=True),
        dialog(recommended=True, answered=True, took=False),
        dialog(recommended=False, answered=True, took=False),
        dialog(recommended=False, answered=False, took=False),
    )
    old = ask(dialog(recommended=True, answered=True, took=True), at=NOON - timedelta(days=90))

    result = counted(report, [session("gm", asked, old)])

    assert (
        result.dialogs_asked,
        result.dialogs_answered,
        result.dialogs_with_recommendation,
        result.recommendations_taken,
    ) == (4, 3, 2, 1)


# --- the printed report ---------------------------------------------------------------------------


def test_render_ends_with_the_window_the_price_date_and_the_unread_lines(
    report: ModuleType,
) -> None:
    result = counted(report, [session("gm", unread=3), session("pm", unread=4)])

    last_line = report.render(result).splitlines()[-1]

    assert (
        last_line == "window 2026-11-23 to 2026-12-18 (UTC), prices read 2026-12-21, unread lines 7"
    )


def test_render_names_only_the_fixed_roles(report: ModuleType) -> None:
    text = report.render(counted(report, []))

    for role in ("gm", "pm", "explorer", "implementer", "reviewer", "final-reviewer", "other"):
        assert f"  {role} " in text


def test_empty_window_prints_zeros(
    report: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    projects = tmp_path / "projects"
    projects.mkdir()

    code = report.main(
        [
            "--since",
            "2026-11-23",
            "--until",
            "2026-12-18",
            "--projects",
            str(projects),
            "--store",
            str(tmp_path),
        ]
    )

    out, err = capsys.readouterr()
    assert (code, err) == (0, "")
    assert "  finished tasks: 0" in out
    assert "  cost per finished task: 0.00 USD" in out
    assert "  questions that are a chore: 0 of 0 (0.0%)" in out
    assert "  QUESTION: 0, median 0" in out
    rows = memory_block(out)
    assert ["total", "0", "0", "0", "0", "0"] in rows
    assert ["Grep", "and", "Glob", "calls:", "0", "(failed", "0)"] in rows
    assert len(rows) == 2
    assert out.splitlines()[-1].endswith("unread lines 0")


# --- a report without money -----------------------------------------------------------------------

# The money of the sessions below, as the report prints it: no two are alike, so a search for one
# finds only that one. Opus output costs 20 dollars per million tokens at the prices of bench/prices.py.
PM_DOLLARS, REVIEWER_DOLLARS, TOTAL_DOLLARS, PER_TASK_DOLLARS = "24.69", "46.91", "71.60", "23.87"
MONEY_WORDS = ("USD", "$", "cost per finished task")


def costly_sessions() -> list[object]:
    pm = session(
        "pm",
        sent("DONE shop/1"),
        sent("DONE shop/2"),
        sent("DONE shop/3"),
        messages=[message(output=1_234_567)],
    )
    return [pm, session("reviewer", messages=[message(output=2_345_678)])]


def test_amounts_are_in_the_report_by_default(report: ModuleType) -> None:
    text = report.render(counted(report, costly_sessions()))

    for amount in (PM_DOLLARS, REVIEWER_DOLLARS, TOTAL_DOLLARS, PER_TASK_DOLLARS):
        assert amount in text
    assert "USD" in text


def test_without_amounts_the_report_prints_no_money(report: ModuleType) -> None:
    text = report.render(counted(report, costly_sessions()), amounts=False)

    for amount in (PM_DOLLARS, REVIEWER_DOLLARS, TOTAL_DOLLARS, PER_TASK_DOLLARS):
        assert amount not in text
    for word in MONEY_WORDS:
        assert word not in text


def test_without_amounts_the_heading_says_the_shares_are_of_cost_at_list_prices(
    report: ModuleType,
) -> None:
    text = report.render(counted(report, costly_sessions()), amounts=False)

    heading = text.splitlines()[0]
    assert "shares of cost at list prices" in heading
    assert f"over {report.LONG_CONTEXT_TOKENS} context tokens" in heading


def test_without_amounts_everything_else_stays(report: ModuleType) -> None:
    sessions = costly_sessions()
    full = report.render(counted(report, sessions)).splitlines()
    plain = report.render(counted(report, sessions), amounts=False).splitlines()

    rows = [row.split() for row in plain]
    assert ["pm", "1", "34.5%", "0"] in rows
    assert ["reviewer", "1", "65.5%", "0"] in rows
    assert ["total", "2", "100.0%", "0"] in rows
    assert "  finished tasks: 3" in plain
    assert "  messages with no price: 0" in plain
    # From the waiting block on, the two reports are the same.
    assert plain[plain.index("") :] == full[full.index("") :]


def run_main(report: ModuleType, tmp_path: Path, *extra: str) -> None:
    folder = tmp_path / "projects" / "-shop"
    pm = [
        line("agent-setting", "2026-12-10T10:00:00Z", agentSetting="coven:project-manager"),
        assistant(
            "2026-12-10T10:00:01Z",
            "m1",
            tool_use("t1", "SendMessage", message="DONE shop/1"),
            usage=usage_of(1_234_567),
        ),
    ]
    write_lines(folder / "pm.jsonl", *pm)
    arguments = ["--since", "2026-12-10", "--until", "2026-12-10", *extra]
    arguments += ["--projects", str(tmp_path / "projects"), "--store", str(tmp_path / "memory")]
    assert report.main(arguments) == 0


def test_the_flag_no_amounts_takes_the_money_out_of_the_output(
    report: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_main(report, tmp_path)
    with_money = capsys.readouterr().out
    run_main(report, tmp_path, "--no-amounts")
    without = capsys.readouterr().out

    assert "24.69" in with_money
    assert "USD" in with_money
    assert "24.69" not in without
    assert all(word not in without for word in MONEY_WORDS)
    assert "  finished tasks: 1" in without


def test_the_time_section_stands_before_the_last_line_and_holds_no_money(
    report: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_main(report, tmp_path)
    with_money = capsys.readouterr().out
    run_main(report, tmp_path, "--no-amounts")
    without = capsys.readouterr().out

    sections = [text[text.index("\nTime\n") :] for text in (with_money, without)]
    assert sections[0] == sections[1]
    assert "  sessions attempted: 1, of them incomplete: 1" in sections[0]
    # Only the last line of the report follows the section, and it names the date of the prices.
    section, _, last_line = sections[0].rstrip("\n").rpartition("\n\n")
    assert last_line.startswith("window ")
    assert not any(word in section for word in (*MONEY_WORDS, "price", "cost"))


# --- reading real files ---------------------------------------------------------------------------


def test_output_holds_no_transcript_text(
    report: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "SECRETWORD"
    folder = tmp_path / "projects" / f"-{secret}-project"
    folder.mkdir(parents=True)
    other = [
        line("agent-setting", "2026-12-10T10:00:00Z", agentSetting=f"coven:{secret}-agent"),
        assistant(
            "2026-12-10T10:00:01Z",
            "m1",
            tool_use("t1", "Bash", command=f"cat /{secret}/orders.txt; sleep 5"),
            tool_use("t2", "Read", file_path=f"/{secret}/orders.txt"),
            tool_use("t3", "Grep", path=f"/{secret}", pattern=secret),
            usage=usage_of(1_000_000),
            model=f"claude-{secret}-model",
        ),
    ]
    pm = [
        line("agent-setting", "2026-12-10T10:00:00Z", agentSetting="coven:project-manager"),
        assistant(
            "2026-12-10T10:00:01Z",
            "m2",
            tool_use("t1", "SendMessage", message=f"QUESTION: may I git push {secret}?"),
            tool_use("t2", "SendMessage", message=f"DONE {secret}/{secret}"),
            usage=usage_of(1_000_000),
        ),
    ]
    write_lines(folder / "one.jsonl", *other)
    write_lines(folder / "two.jsonl", *pm)

    code = report.main(
        [
            "--since",
            "2026-12-10",
            "--until",
            "2026-12-10",
            "--projects",
            str(tmp_path / "projects"),
            "--store",
            str(tmp_path / secret),
        ]
    )

    out, err = capsys.readouterr()
    assert code == 0
    assert secret not in out + err
    assert "  finished tasks: 1" in out
    assert "  questions that are a chore: 1 of 1 (100.0%)" in out


def test_the_time_section_holds_no_transcript_text(
    report: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "SECRETWORD"
    refusal = f"PreToolUse:Bash hook error: [{secret}]: {secret}"
    ask_user = {"questions": [{"question": secret, "options": [{"label": secret}]}]}
    calls = [
        (tool_use("t1", "Bash", command=f"pytest /{secret}"), {}),
        (tool_use("t2", "Bash", command=f"pytest /{secret}"), {}),
        (tool_use("t3", "Bash", command=f"sleep 9; cat {secret}"), {}),
        (tool_use("t4", "Bash", command=secret), {"is_error": True, "content": refusal}),
        (tool_use("t5", "AskUserQuestion", **ask_user), {"answers": {secret: secret}}),
        (tool_use("t6", secret, text=secret), {"content": secret}),
    ]
    lines = [
        line("agent-setting", "2026-12-10T10:00:00Z", agentSetting=f"coven:{secret}"),
        prompt("2026-12-10T10:00:00Z", secret, cwd=f"/{secret}", gitBranch=secret),
    ]
    for minute, (block, result) in enumerate(calls, start=1):
        begun, ended = (f"2026-12-10T10:{minute:02d}:{second}Z" for second in ("10", "40"))
        lines.append(assistant(begun, f"m{minute}", block, model=secret))
        lines.append(tool_result(ended, str(block["id"]), **result))
    lines.append(assistant("2026-12-10T10:07:10Z", "m7", model=secret))
    lines.append(prompt("2026-12-10T10:08:00Z", secret))
    lines.append(line("system", "2026-12-10T10:09:00Z", content=secret))
    path = write_lines(tmp_path / "projects" / f"-{secret}" / f"{secret}.jsonl", *lines)
    with path.open("a", encoding="utf-8") as file:
        file.write(f'{{"torn": "{secret}')

    day = ["--since", "2026-12-10", "--until", "2026-12-10"]
    folders = ["--projects", str(tmp_path / "projects"), "--store", str(tmp_path / secret)]
    code = report.main([*day, *folders])

    out, err = capsys.readouterr()
    assert code == 0
    assert secret not in out + err
    # Every kind was measured, so each row had the chance to name something.
    total = out.split("Time by kind")[1].split("  total ")[1].splitlines()[0].split()
    assert "0" not in total
    assert "  refused calls: 1" in out


# --- what the user types --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(["--since", "2026-13-01", "--until", "2026-12-18"], id="no-such-month"),
        pytest.param(["--since", "tomorrow", "--until", "2026-12-18"], id="not-a-date"),
        pytest.param(["--since", "2026-1-5", "--until", "2026-12-18"], id="not-padded"),
        pytest.param(["--since", "2026-11-23"], id="no-until"),
        pytest.param(["--until", "2026-11-23"], id="no-since"),
        pytest.param(["--since", "2026-12-18", "--until", "2026-11-23"], id="backwards"),
        pytest.param(["--since", "2026-11-23", "--until", "2026-12-18", "--days"], id="unknown"),
        pytest.param(
            ["--since", "2026-11-23", "--until", "2026-12-18", "--projects", "MISSING"],
            id="no-projects-folder",
        ),
    ],
)
def test_bad_dates_and_a_missing_projects_folder_are_errors(
    report: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    code = report.main(
        [str(tmp_path / "missing") if value == "MISSING" else value for value in arguments]
    )

    out, err = capsys.readouterr()
    assert code == 2
    assert out == ""
    assert len(err.splitlines()) == 1
    assert err.startswith("usage_report: ")


def test_the_error_names_the_folder_the_user_typed(
    report: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "no-such-folder"

    report.main(["--since", "2026-11-23", "--until", "2026-12-18", "--projects", str(missing)])

    err = capsys.readouterr().err
    assert str(missing) in err
    assert "no session was read" in err


def test_defaults_come_from_claude_config_dir_and_the_coven_config(
    report: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    assert report.default_projects() == home / ".claude" / "projects"
    assert report.default_store() == home / "coven-memory"

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    config = home / ".config" / "coven" / "config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"memory_path": "~/notes"}), encoding="utf-8")

    assert report.default_projects() == tmp_path / "claude" / "projects"
    assert report.default_store() == home / "notes"


@pytest.mark.parametrize("content", ["not json", "[]", '{"memory_path": 4}'])
def test_a_config_that_cannot_be_used_leaves_the_default_store(
    report: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".config" / "coven" / "config.json"
    config.parent.mkdir(parents=True)
    config.write_text(content, encoding="utf-8")

    assert report.default_store() == tmp_path / "coven-memory"


def test_the_script_runs_as_a_program(tmp_path: Path) -> None:
    projects = tmp_path / "projects"
    projects.mkdir()
    command = [sys.executable, str(BENCH / "usage_report.py"), "--since", "2026-11-23"]
    command += ["--until", "2026-12-18", "--projects", str(projects), "--store", str(tmp_path)]
    env = {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(tmp_path)}

    done = subprocess.run(
        command,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )

    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.startswith("Cost ")
