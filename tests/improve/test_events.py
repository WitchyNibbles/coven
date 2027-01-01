"""The form of an event: what one line may say, and what an error about it gives away."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from coven.errors import CovenError
from coven.improve.events import OPS, InvalidEvent, parse

SAMPLE = Path(__file__).with_name("events.jsonl")
OPTIONAL = ("at", "cause")
REQUIRED = (
    *("v", "id", "project", "session", "task", "engine", "revision"),
    *("kind", "op", "result", "duration_ms", "label"),
)
PRIVATE = ("tok-0123456789abcdef", "/srv/private/plan.txt", "please call me back")


def fields(**changes: object) -> dict[str, object]:
    """A valid refusal with every field of the form, with `changes` in it."""
    return {
        "v": 1,
        "id": "e1",
        "project": "p1",
        "session": "s1",
        "task": "t1",
        "at": "2027-01-01T10:00:00+00:00",
        "engine": "claude",
        "revision": "0.5.1",
        "kind": "guard",
        "op": "prod_guard",
        "cause": "production",
        "result": "refuse",
        "duration_ms": 20,
        "label": "benign",
        **changes,
    }


def line(**changes: object) -> str:
    return json.dumps(fields(**changes)) + "\n"


def refused(text: str) -> InvalidEvent:
    with pytest.raises(InvalidEvent) as caught:
        parse(text)
    return caught.value


def test_a_line_becomes_an_event_with_its_values() -> None:
    parsed = parse(line())
    event = parsed.event
    assert (event.id, event.project, event.session, event.task) == ("e1", "p1", "s1", "t1")
    assert event.at == datetime(2027, 1, 1, 10, tzinfo=UTC)
    assert (event.engine, event.revision, event.kind, event.op) == (
        "claude",
        "0.5.1",
        "guard",
        "prod_guard",
    )
    assert (event.cause, event.result, event.duration_ms, event.label) == (
        "production",
        "refuse",
        20,
        "benign",
    )
    assert parsed.dropped_fields == 0


def test_every_line_of_the_sample_is_valid() -> None:
    parsed = [parse(text) for text in SAMPLE.read_text(encoding="utf-8").splitlines()]
    assert [each.event.id for each in parsed][-2:] == ["e15", "e01"]
    assert sum(each.dropped_fields for each in parsed) == 0


@pytest.mark.parametrize("name", OPTIONAL)
def test_an_optional_field_may_be_left_out(name: str) -> None:
    given = fields()
    del given[name]
    assert getattr(parse(json.dumps(given)).event, name) is None


@pytest.mark.parametrize("name", REQUIRED)
def test_a_line_without_a_required_field_is_invalid(name: str) -> None:
    given = fields()
    del given[name]
    assert refused(json.dumps(given)).field == name


@pytest.mark.parametrize("name", ["task", "at", "revision", "cause", "duration_ms", "label"])
def test_null_means_unknown_where_the_form_allows_it(name: str) -> None:
    assert getattr(parse(line(**{name: None})).event, name) is None


@pytest.mark.parametrize(
    "name", ["v", "id", "project", "session", "engine", "kind", "op", "result"]
)
def test_null_is_invalid_everywhere_else(name: str) -> None:
    assert refused(line(**{name: None})).field == name


@pytest.mark.parametrize(
    "value", [True, 1, 1.5, [], ["x"], {}, float("nan"), float("inf"), "\ud800"], ids=repr
)
@pytest.mark.parametrize("name", ["id", "project", "session", "task"])
def test_a_name_is_text_that_can_be_encoded(name: str, value: object) -> None:
    assert refused(line(**{name: value})).field == name


@pytest.mark.parametrize("value", [True, 1.0, 2, 0, "1", [1]], ids=repr)
def test_only_the_number_one_is_the_version(value: object) -> None:
    assert refused(line(v=value)).field == "v"


@pytest.mark.parametrize("value", [0, 30 * 24 * 3600 * 1000])
def test_a_duration_goes_from_zero_to_thirty_days(value: int) -> None:
    assert parse(line(duration_ms=value)).event.duration_ms == value


@pytest.mark.parametrize(
    "value",
    [-1, 30 * 24 * 3600 * 1000 + 1, True, 1.0, "5", [5], float("nan"), float("inf")],
    ids=repr,
)
def test_any_other_duration_is_invalid(value: object) -> None:
    assert refused(line(duration_ms=value)).field == "duration_ms"


def test_a_number_too_large_for_a_float_is_no_duration() -> None:
    assert refused(line(duration_ms=7).replace(": 7", ": 1e400")).field == "duration_ms"


@pytest.mark.parametrize("value", ["control", "candidate", "1", "0.5.1", "1234.0.0.9999"])
def test_a_revision_is_a_word_of_the_list_or_a_short_version(value: str) -> None:
    assert parse(line(revision=value)).event.revision == value


@pytest.mark.parametrize(
    "value", ["", "main", "12345", "1.2.3.4.5", "1.", ".1", "v1", "1.2\n", "\u0661.2", 1, True]
)
def test_any_other_revision_is_invalid(value: object) -> None:
    assert refused(line(revision=value)).field == "revision"


def test_a_time_with_another_zone_is_the_same_instant() -> None:
    event = parse(line(at="2027-01-01T12:30:00+02:30")).event
    assert event.at == datetime(2027, 1, 1, 10, tzinfo=UTC)
    assert parse(line(at="2027-01-01T10:00:00Z")).event.at == event.at


@pytest.mark.parametrize(
    "value",
    [
        "2027-01-01T10:00:00",
        "2027-01-01",
        "yesterday",
        "",
        1767261600,
        True,
        "0001-01-01T00:00:00+23:00",
        "9999-12-31T23:59:59-23:00",
    ],
    ids=repr,
)
def test_a_time_needs_a_zone_and_a_real_instant(value: object) -> None:
    assert refused(line(at=value)).field == "at"


@pytest.mark.parametrize(
    ("kind", "op"), [(kind, op) for kind, ops in OPS.items() for op in ops], ids=str
)
def test_every_op_of_its_kind_is_valid(kind: str, op: str) -> None:
    assert parse(line(kind=kind, op=op)).event.op == op


@pytest.mark.parametrize(
    ("kind", "op"), [("guard", "tests"), ("task", "user"), ("script", "Git"), ("check", "other")]
)
def test_an_op_of_another_kind_is_invalid(kind: str, op: str) -> None:
    assert refused(line(kind=kind, op=op)).field == "op"


@pytest.mark.parametrize("name", ["engine", "kind", "op", "cause", "result", "label"])
@pytest.mark.parametrize("value", ["Other", "", True, 1, ["ok"], {"a": 1}], ids=repr)
def test_a_word_outside_its_list_is_invalid(name: str, value: object) -> None:
    assert refused(line(**{name: value})).field == name


def test_unknown_fields_are_only_counted() -> None:
    parsed = parse(line(command="make", cwd=["x"], note=float("nan")))
    assert parsed.dropped_fields == 3
    assert parsed.event == parse(line()).event


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n",
        "{",
        "[]",
        '"text"',
        "null",
        line().rstrip()[:-1],
        line() + line(),
        "[" * 100_000,
        '{"a":' * 5_000 + "1" + "}" * 5_000,
        '{"v": ' + "9" * 5_000 + "}",
        line(extra="x" * 3_000_000),
        line(extra="\udc80", id="e1").replace("\\udc80", "\udc80"),  # a byte that is not UTF-8
    ],
    ids=[
        *("empty", "blank", "cut", "list", "text", "null", "no end", "two objects", "deep list"),
        *("deep object", "huge number", "megabytes", "not utf-8"),
    ],
)
def test_a_line_that_is_not_one_plain_object_is_invalid(text: str) -> None:
    assert refused(text).field == "json"


@pytest.mark.parametrize("secret", PRIVATE)
@pytest.mark.parametrize("name", [*REQUIRED, *OPTIONAL])
def test_an_error_never_repeats_the_value(name: str, secret: str) -> None:
    given = fields(**{name: [secret]})
    given[secret] = secret
    error = refused(json.dumps(given))
    assert isinstance(error, CovenError)
    assert name in str(error)
    assert secret not in str(error)
    assert error.__cause__ is None


def test_an_error_about_bad_json_keeps_no_text() -> None:
    error = refused('{"tok-0123456789abcdef": ')
    assert "tok-" not in str(error)
    assert error.__context__ is None
