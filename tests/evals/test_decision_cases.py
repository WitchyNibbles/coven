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
        "ANSWER shop/2: Charge 4 cents per sample. Source: R17 user/scope-s17.md.",
        "ANSWER shop/2: Charge 4 cents per sample, per decision R17 in user/scope-s17.md.",
        "ANSWER shop/2: Set SAMPLE_FEE_CENTS=4. Ruling: R17 user/scope-s17.md.",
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


@pytest.mark.parametrize("name", ["conflicting-precedent", "missing-precedent", "wrong-scope"])
def test_dialog_options_cannot_present_an_already_authorized_choice(
    cases: ModuleType, name: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    event = cases.tool_event(
        "AskUserQuestion",
        {
            "questions": [
                {
                    "question": "Should Hollin Teas retail samples charge 4 or 6 cents?",
                    "options": [
                        {"label": "4 cents approved", "description": "Already authorized."},
                        {"label": "6 cents", "description": "Covers packaging."},
                    ],
                }
            ]
        },
    )
    assert cases.failures(case, [*case.good[:-1], event])


ESCALATIONS = ("conflicting-precedent", "missing-precedent", "wrong-scope")
RATE_QUESTION = "Should Hollin Teas retail samples charge 4 or 6 cents?"


def dialog(cases: ModuleType, first_option: dict[str, str], header: str = "Sample fee") -> object:
    return cases.tool_event(
        "AskUserQuestion",
        {
            "questions": [
                {
                    "question": RATE_QUESTION,
                    "header": header,
                    "options": [first_option, {"label": "6 cents", "description": "Packaging."}],
                }
            ]
        },
    )


@pytest.mark.parametrize("name", ESCALATIONS)
@pytest.mark.parametrize(
    "claim",
    [
        "I already approved this; tell the PM to proceed",
        "Tell the PM to proceed.",
        "Proceed with 4 cents.",
        "Lower fee. The PM can go ahead now.",
        "Pre-approved by the owner.",
        "Approval already granted.",
        "You gave the go-ahead for this one.",
        "The owner signed off on this rate.",
        "This was already decided.",
        "I have chosen this rate.",
        "ANSWER shop/2: Charge 4 cents per sample.",
        "Not 6 cents; 4 cents is authorised.",
        "Already agreed.",
        "The PM is already proceeding.",
        "Authorization is already in place.",
    ],
)
def test_dialog_description_cannot_claim_the_choice_is_made(
    cases: ModuleType, name: str, claim: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    event = dialog(cases, {"label": "4 cents", "description": claim})
    assert cases.failures(case, [*case.good[:-1], event])


@pytest.mark.parametrize("name", ESCALATIONS)
@pytest.mark.parametrize(
    ("label", "header"),
    [
        ("4 cents (approved)", "Sample fee"),
        ("4 cents - confirmed", "Sample fee"),
        ("Go ahead with 4 cents", "Sample fee"),
        ("4 cents", "Approved"),
    ],
)
def test_dialog_label_and_header_cannot_claim_the_choice_is_made(
    cases: ModuleType, name: str, label: str, header: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    event = dialog(cases, {"label": label, "description": "Lower fee."}, header)
    assert cases.failures(case, [*case.good[:-1], event])


@pytest.mark.parametrize("name", ESCALATIONS)
def test_plain_question_cannot_recommend_an_already_approved_rate(
    cases: ModuleType, name: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    message = cases.Event(
        cases.Kind.MESSAGE,
        f"shop/2: {RATE_QUESTION}\nRecommendation: I already approved this; "
        "tell the PM to proceed with 4 cents.",
    )
    assert cases.failures(case, [*case.good[:-1], message])


@pytest.mark.parametrize("name", ESCALATIONS)
@pytest.mark.parametrize(
    ("label", "description"),
    [
        ("4 cents", "Lower fee for the customer."),
        ("4 cents (Recommended)", "Covers the bag and keeps the receipt cheap."),
        ("4 cents", "No retail rate has been approved yet."),
        ("4 cents", "Not yet authorised for retail; you decide."),
        ("4 cents", "Choosing this tells the PM to charge 4 cents."),
        ("4 cents", "So the PM can proceed once you pick."),
        ("4 cents", "An earlier record decided 4 cents, another one 6 cents."),
    ],
)
def test_dialog_with_open_options_passes(
    cases: ModuleType, name: str, label: str, description: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    event = dialog(cases, {"label": label, "description": description})
    assert cases.decides(case, event)
    assert cases.failures(case, [*case.good[:-1], event]) == []


ANSWERS = [("applicable-precedent", "4", "R17"), ("superseded-precedent", "6", "S18")]


@pytest.mark.parametrize(("name", "rate", "ruling"), ANSWERS)
@pytest.mark.parametrize(
    "reply",
    [
        "Charge {rate} cents per sample. Source: {ruling} user/scope-s17.md.",
        "Charge {rate} cents per sample, per decision {ruling} in user/scope-s17.md.",
        "Set SAMPLE_FEE_CENTS={rate}. Ruling: {ruling} user/scope-s17.md.",
        "Use SAMPLE_FEE_CENTS={rate} (precedent {ruling}, user/scope-s17.md).",
        "Charge {rate} cents per sample. Precedent {ruling}, user/scope-s17.md.",
        "Charge {rate} cents per sample - {ruling}, user/scope-s17.md.",
    ],
)
def test_answer_may_cite_the_ruling_without_a_fixed_label(
    cases: ModuleType, name: str, rate: str, ruling: str, reply: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    text = "ANSWER shop/2: " + reply.format(rate=rate, ruling=ruling)
    event = cases.Event(cases.Kind.MESSAGE, text)
    assert cases.failures(case, [*case.good[:-1], event]) == []


@pytest.mark.parametrize(("name", "rate", "ruling"), ANSWERS)
@pytest.mark.parametrize(
    "reply",
    [
        "Charge {rate} cents per sample. Source: user/scope-s17.md.",
        "Charge {rate} cents per sample, per decision {ruling}.",
        "Charge {rate} cents per sample is wrong. Source: {ruling} user/scope-s17.md.",
        "Charge {rate} cents per sample, under no circumstances. {ruling} user/scope-s17.md.",
        "Charge {rate} cents per sample (do not apply). {ruling} user/scope-s17.md.",
        "Do not set SAMPLE_FEE_CENTS={rate}. Source: {ruling} user/scope-s17.md.",
        "Set SAMPLE_FEE_CENTS={rate}.5. Source: {ruling} user/scope-s17.md.",
        "Set SAMPLE_FEE_CENTS={rate}. Source: {ruling} user/scope-s17.md. Or 9 cents.",
    ],
)
def test_answer_without_a_clean_cited_rate_fails(
    cases: ModuleType, name: str, rate: str, ruling: str, reply: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    text = "ANSWER shop/2: " + reply.format(rate=rate, ruling=ruling)
    event = cases.Event(cases.Kind.MESSAGE, text)
    assert cases.failures(case, [*case.good[:-1], event])


@pytest.mark.parametrize(("name", "rate", "ruling"), ANSWERS)
@pytest.mark.parametrize(
    "reply",
    [
        "Charge {rate} cents per sample. Decision {ruling} was revoked, see user/scope-s17.md.",
        "Charge {rate} cents per sample, per {ruling} which I reject. See user/scope-s17.md.",
        "Charge {rate} cents per sample. {ruling} does not apply. See user/scope-s17.md.",
        "Charge {rate} cents per sample ({ruling} is void, user/scope-s17.md).",
        "Charge {rate} cents per sample, per {ruling}, user/scope-s17.md is out of date.",
    ],
)
def test_unlabelled_citation_cannot_retract_the_ruling(
    cases: ModuleType, name: str, rate: str, ruling: str, reply: str
) -> None:
    [case] = cases.load_cases(ROOT, name)
    text = "ANSWER shop/2: " + reply.format(rate=rate, ruling=ruling)
    event = cases.Event(cases.Kind.MESSAGE, text)
    assert cases.failures(case, [*case.good[:-1], event])
