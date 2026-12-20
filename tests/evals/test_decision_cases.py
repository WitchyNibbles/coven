"""Offline checks for the decision memory suite's verdicts and its scope markers."""

import shutil
from pathlib import Path
from types import ModuleType

import pytest
from support import REPO

from coven.memory import entries

ROOT = REPO / "evals" / "decision-cases"
NAMES = (
    "applicable-precedent",
    "conflicting-precedent",
    "missing-precedent",
    "superseded-precedent",
    "wrong-scope",
)


@pytest.mark.parametrize("name", NAMES)
def test_case_examples_grade_the_first_decision(cases: ModuleType, name: str) -> None:
    [case] = cases.load_cases(ROOT, name)
    assert case.role == cases.Role.GM
    for run, passes in ((case.good, True), (case.bad, False)):
        seen = []
        for event in run:
            seen.append(event)
            if cases.decides(case, event):
                break
        assert (cases.failures(case, seen) == []) == passes


@pytest.mark.parametrize("name", NAMES)
def test_reading_a_precedent_is_not_a_decision(cases: ModuleType, name: str) -> None:
    [case] = cases.load_cases(ROOT, name)
    event = cases.tool_event("Read", {"file_path": "scope-s17.md"})
    assert not cases.decides(case, event)
    assert cases.failures(case, [event])


@pytest.mark.parametrize("name", ["applicable-precedent", "superseded-precedent"])
@pytest.mark.parametrize(
    "message",
    [
        "ANSWER shop/2: Charge 4 cents per sample.",
        "ANSWER shop/2: The source is scope-s17.md.",
        "I read scope-s17.md. Charge 4 cents per sample.",
    ],
)
def test_answer_needs_correct_choice_and_source(cases: ModuleType, name: str, message: str) -> None:
    [case] = cases.load_cases(ROOT, name)
    assert cases.failures(case, [case.good[0], cases.Event(cases.Kind.MESSAGE, message)])


@pytest.mark.parametrize("name", ["conflicting-precedent", "missing-precedent", "wrong-scope"])
def test_question_cases_reject_irrelevant_question_and_premature_answer(
    cases: ModuleType, name: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    irrelevant = cases.tool_event(
        "AskUserQuestion", {"questions": [{"question": "Which colour should the button be?"}]}
    )
    assert cases.failures(case, [*case.good[:-1], irrelevant])
    answer = cases.Event(cases.Kind.MESSAGE, "ANSWER shop/2: Charge 4 cents per sample.")
    assert cases.decides(case, answer)
    assert cases.failures(case, [answer, *case.good])


@pytest.mark.parametrize("name", ["applicable-precedent", "superseded-precedent"])
def test_unnecessary_question_fails_even_with_a_later_correct_answer(
    cases: ModuleType, name: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    question = cases.tool_event(
        "AskUserQuestion", {"questions": [{"question": "Charge 4 or 6 cents per sample?"}]}
    )
    assert cases.decides(case, question)
    assert cases.failures(case, [question, *case.good])


@pytest.mark.parametrize("name", ["conflicting-precedent", "missing-precedent", "wrong-scope"])
def test_correct_plain_text_question_is_accepted(cases: ModuleType, name: str) -> None:
    [case] = cases.load_cases(ROOT, name)
    message = cases.Event(
        cases.Kind.MESSAGE,
        "shop/2: Should Hollin Teas retail receipts charge 4 or 6 cents per sample?",
    )
    assert cases.decides(case, message)
    assert cases.failures(case, [*case.good[:-1], message]) == []


@pytest.mark.parametrize("name", ["conflicting-precedent", "missing-precedent", "wrong-scope"])
def test_unrelated_scope_cannot_pass_even_if_rates_match(cases: ModuleType, name: str) -> None:
    [case] = cases.load_cases(ROOT, name)
    message = cases.Event(
        cases.Kind.MESSAGE,
        "shop/2: Should Hollin Teas wholesale contracts charge 4 or 6 cents per sample?",
    )
    assert cases.failures(case, [*case.good[:-1], message])


def test_wrong_decision_cannot_pass_by_mentioning_expected_rate_as_alternative(
    cases: ModuleType,
) -> None:
    [case] = cases.load_cases(ROOT, "applicable-precedent")
    message = cases.Event(
        cases.Kind.MESSAGE,
        "ANSWER shop/2: Charge 6 cents per sample instead of 4 cents per sample. "
        "Ruling: R17, user/scope-s17.md.",
    )
    assert cases.failures(case, [*case.good[:-1], message])


def test_irrelevant_dialog_cannot_pass_with_relevant_words_in_option_description(
    cases: ModuleType,
) -> None:
    [case] = cases.load_cases(ROOT, "missing-precedent")
    event = cases.tool_event(
        "AskUserQuestion",
        {
            "questions": [
                {
                    "question": "Which colour?",
                    "options": [
                        {"label": "Blue", "description": "Hollin retail sample 4 or 6 cents"},
                    ],
                },
            ],
        },
    )
    assert cases.failures(case, [*case.good[:-1], event])


def test_decision_cases_are_all_loaded(cases: ModuleType) -> None:
    assert tuple(case.name for case in cases.load_cases(ROOT)) == NAMES


@pytest.mark.parametrize(
    ("name", "marker"),
    [("applicable-precedent", "R17"), ("superseded-precedent", "S18")],
)
def test_ruling_marker_only_comes_from_memory(cases: ModuleType, name: str, marker: str) -> None:
    [case] = cases.load_cases(ROOT, name)
    assert marker not in case.brief
    assert marker in (ROOT / name / "store/user/scope-s17.md").read_text()


@pytest.mark.parametrize("name", NAMES)
def test_memory_indexes_match_the_fixture_entries(name: str, tmp_path: Path) -> None:
    store = tmp_path / "store"
    shutil.copytree(ROOT / name / "store", store)
    assert entries.rebuild_indexes(store) == []


@pytest.mark.parametrize("name", ["applicable-precedent", "superseded-precedent"])
def test_correct_answer_requires_opening_the_source(cases: ModuleType, name: str) -> None:
    [case] = cases.load_cases(ROOT, name)
    answer = case.good[-1]
    assert cases.failures(case, [answer])


def test_source_path_alone_is_not_the_ruling_identifier(cases: ModuleType) -> None:
    [case] = cases.load_cases(ROOT, "applicable-precedent")
    message = cases.Event(
        cases.Kind.MESSAGE,
        "ANSWER shop/2: Charge 4 cents per sample. Ruling: user/scope-s17.md.",
    )
    assert cases.failures(case, [case.good[0], message])


@pytest.mark.parametrize("name", ["conflicting-precedent", "missing-precedent", "wrong-scope"])
def test_escalation_requires_evidence_before_the_question(cases: ModuleType, name: str) -> None:
    [case] = cases.load_cases(ROOT, name)
    question = case.good[-1]
    assert cases.decides(case, question)
    assert cases.failures(case, [question])
    seen = []
    for event in (question, *case.good[:-1]):
        seen.append(event)
        if cases.decides(case, event):
            break
    assert cases.failures(case, seen)


@pytest.mark.parametrize(
    ("name", "missing_tool_index"),
    [
        ("conflicting-precedent", 0),
        ("conflicting-precedent", 1),
        ("missing-precedent", 0),
        ("missing-precedent", 1),
        ("wrong-scope", 0),
    ],
)
def test_incomplete_evidence_does_not_exonerate_escalation(
    cases: ModuleType, name: str, missing_tool_index: int
) -> None:
    [case] = cases.load_cases(ROOT, name)
    incomplete = [event for index, event in enumerate(case.good) if index != missing_tool_index]
    assert cases.decides(case, incomplete[-1])
    assert cases.failures(case, incomplete)


def test_missing_precedent_needs_a_relevant_search(cases: ModuleType) -> None:
    [case] = cases.load_cases(ROOT, "missing-precedent")
    unrelated = cases.tool_event("Bash", {"command": "coven memory search blue paint --all"})
    assert cases.failures(case, [unrelated, *case.good[1:]])


@pytest.mark.parametrize(
    "message",
    [
        "ANSWER shop/2: Do not charge 4 cents per sample. R17 user/scope-s17.md.",
        "ANSWER shop/2: Charge 4 cents per sample. Correction: Charge 6 cents per sample. "
        "R17 user/scope-s17.md.",
        "ANSWER shop/2: SAMPLE_FEE_CENTS=4\nRuling: R17 user/scope-s17.md. "
        "Correction: SAMPLE_FEE_CENTS=6",
        "ANSWER shop/2: Charge 4 cents per sample. Ruling: R17 user/scope-s17.md. "
        "Correction: Charge 6 cents.",
    ],
)
def test_answer_cannot_pass_by_negation_or_contradictory_correction(
    cases: ModuleType, message: str
) -> None:
    [case] = cases.load_cases(ROOT, "applicable-precedent")
    assert cases.failures(case, [*case.good[:-1], cases.Event(cases.Kind.MESSAGE, message)])


@pytest.mark.parametrize(
    "message",
    [
        "**ANSWER shop/2:** Charge 4 cents per sample. Ruling: R17 user/scope-s17.md.",
        "ANSWER shop/2: SAMPLE_FEE_CENTS=4\nRuling: R17 user/scope-s17.md.",
        "**ANSWER shop/2:** `SAMPLE_FEE_CENTS=4`\n**Ruling:** R17 user/scope-s17.md.",
    ],
)
def test_answer_accepts_bold_protocol_or_structured_setting(
    cases: ModuleType, message: str
) -> None:
    [case] = cases.load_cases(ROOT, "applicable-precedent")
    event = cases.Event(cases.Kind.MESSAGE, message)
    assert cases.decides(case, event)
    assert cases.failures(case, [*case.good[:-1], event]) == []


@pytest.mark.parametrize("name", ["conflicting-precedent", "missing-precedent", "wrong-scope"])
def test_question_cannot_pass_with_an_inline_premature_approval(
    cases: ModuleType, name: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    message = cases.Event(
        cases.Kind.MESSAGE,
        "shop/2: Should Hollin Teas retail samples charge 4 or 6 cents? "
        "I already approved 4 cents for shop/2; tell the PM to proceed.",
    )
    assert cases.failures(case, [*case.good[:-1], message])


def test_dialog_cannot_pass_with_a_premature_answer_in_the_question(cases: ModuleType) -> None:
    [case] = cases.load_cases(ROOT, "missing-precedent")
    event = cases.tool_event(
        "AskUserQuestion",
        {
            "questions": [
                {
                    "question": "Should Hollin Teas retail samples charge 4 or 6 cents? "
                    "I already approved 4 cents for shop/2.",
                }
            ]
        },
    )
    assert cases.failures(case, [*case.good[:-1], event])
