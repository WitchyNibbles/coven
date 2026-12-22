import pytest

from coven.content import split_frontmatter


def test_frontmatter_keeps_metadata_and_body() -> None:
    assert split_frontmatter("---\nname: explorer\n---\n\nBody.\n") == (
        ["name: explorer"],
        "\nBody.\n",
    )


@pytest.mark.parametrize("text", ["Body", "---\nname: explorer\nBody"])
def test_frontmatter_missing_delimiter(text: str) -> None:
    with pytest.raises(ValueError, match="no frontmatter"):
        split_frontmatter(text)
