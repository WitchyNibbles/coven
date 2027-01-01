# A rule of one project

When reviews of a repo keep making the same correction, let the repo's own tests make it. Such a rule
belongs to that project. It is not part of the standard: `.coven/` does not change, and no other repo
gets it.

## Choose the cheapest form

1. **Change the interface**, if the wrong way can be removed: a required argument, a narrower type, one
   function in place of two.
2. **A test of the behaviour**, if the mistake shows in a result. Add a nearby case too, so that a fix
   for the reported case alone still fails.
3. **A test that reads the code**, if the mistake is in what the code names, as in the example below.

A matter of taste stays in review. Start from a correction you can point to (two review comments, a
ticket), and write that in the rule's docstring.

## Example: views do not send HTTP themselves

`tests/test_imports.py` in the project. Nothing else is set up: `check.py full` and CI run it, and
`check.py fast` does when you name the file.

```python
"""ORD001: the order views send HTTP through the integration client, which retries and times out."""

import ast
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BANNED = frozenset({"httpx", "requests"})
ADVICE = "Send HTTP via integrations.services.OrderClient so retries and timeouts are consistent."


def view_files() -> list[Path]:
    """Every module of the views, one added tomorrow included."""
    return sorted([*ROOT.glob("orders/views.py"), *ROOT.glob("orders/views/**/*.py")])


def imports(tree: ast.Module) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from ((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield node.lineno, node.module


def findings() -> list[str]:
    found = []
    for path in view_files():
        name = path.relative_to(ROOT).as_posix()
        for line, module in imports(ast.parse(path.read_bytes(), filename=name)):
            if module.partition(".")[0] in BANNED:
                found.append(f"ORD001 {name}:{line}: {ADVICE}")
    return found


def test_the_rule_covers_the_views() -> None:
    assert view_files(), "ORD001 covers no file: correct the paths in view_files()"


def test_views_do_not_import_an_http_library() -> None:
    found = findings()
    assert not found, "\n" + "\n".join(found)
```

What to keep when you write your own:

- The message has a code, the file and line, what to do instead, and why.
- The files come from a pattern, so a new module is covered. When no file matches at all, the test
  fails. Nothing tells you when only some of the files moved: correct the paths in the same change.
- A file that does not parse stops the test with its name. Do not catch that error.
- Say what the rule does not see. This one reads only imports that are written out: it misses
  `importlib.import_module("requests")`, a helper in another module that sends the request, and the
  library passed on by another module (`from integrations.services import requests`).

Before you commit, see it fail on a real or made-up case and pass with the fix.

## Remove it

A rule that no longer fits is deleted in a normal pull request that says why. Do not weaken it with
a list of exceptions. Move a rule into coven's standard only when several projects have needed the same
one, and do that in coven.
