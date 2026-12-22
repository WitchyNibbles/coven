"""Portable source content parsing shared by runtime renderers."""


def split_frontmatter(text: str) -> tuple[list[str], str]:
    """The frontmatter lines (between the `---` lines) and the body after them."""
    lines = text.split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError("no frontmatter")
    end = lines.index("---", 1)
    return lines[1:end], "\n".join(lines[end + 1 :])
