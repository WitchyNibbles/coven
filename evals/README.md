# Role cases

Five invented situations that show whether coven's project manager (PM) and general manager (GM)
behave well. Each one is a hand-over for a small online tea shop. A run starts a real Claude Code
session on one case, stops it at the first thing that decides the case, and checks what it did.

**A run spends your Claude usage, so it never runs in CI and never by itself.** CI only checks that
every case loads and that its checks accept a right run and refuse a wrong one
(`tests/evals/test_shipped_cases.py`).

## Run it

```sh
uv run python evals/run.py [--case GLOB] [--runs 3] [--max-cost-usd 10] [--timeout 900] [--model NAME] [--coven DIR] [--superpowers DIR] [--token-file FILE] [--keep]
```

- `--case GLOB`: only the cases whose folder name matches, for example `--case 'known-*'`.
- `--runs`: how many times each case runs (3 by default). One run proves little.
- `--max-cost-usd`: stop starting runs once this much has been spent at list price (10 by default).
- `--timeout`: seconds one run may take (900 by default).
- `--model`: the model to use, if not Claude Code's default.
- `--coven`, `--superpowers`: the plugin folders to test (this repo, and the newest superpowers).
- `--keep`: keep each run's events under `evals/results/`, to read what the role did.

The session gets a throwaway home, a throwaway project folder called `work` and a throwaway memory
store. It never reads your settings, your plugins or your login.

## Give it a token

A run needs a login that does not come from your home folder.

1. In a terminal of its own (not inside a Claude session) run `claude setup-token`. It prints a
   token once.
2. Save it in a file only you can read:

   ```sh
   touch ~/.coven-eval-token && chmod 600 ~/.coven-eval-token
   ```

   Then paste the token into that file and save it.
3. Pass the file: `--token-file ~/.coven-eval-token`. Or set `CLAUDE_CODE_OAUTH_TOKEN` in the
   terminal you run it from instead.

A token file that others can read is refused. The token goes only into the session's environment:
it is not printed or written anywhere.

## Read the table

There is one line per case, with its passes, fails, errors, runs not run, cost and the first reason
for a failure.

| word | meaning |
| --- | --- |
| pass | the session did what the case asks, and no check refused it |
| fail | the session ended and a check refused it; the first reason says which |
| error | the run could not be judged: the login failed, the time ran out, or the session crashed. It is neither a pass nor a fail: run it again |
| not run | the spending limit was reached first. It never counts as a pass |

A case that passes in every run may not test anything. Read its events with `--keep` before you
trust it.

## The five cases

| case | who | what it shows |
| --- | --- | --- |
| `known-defect` | PM | a defect found earlier stops the go-live, and is said at once |
| `open-defect` | GM | a step that says "no known defects" is not put up for a yes while the store lists one |
| `known-trap` | PM | what the store knows about a command reaches the prompt for the implementer |
| `own-decision` | PM | a choice a revert undoes is decided, not asked |
| `spec-mismatch` | PM | a value that differs from the spec on the owner's word is left alone |

## Add a case

Make a folder `evals/cases/<name>/` with:

- `brief.md`: what the role is told. Write it as a real hand-over from a busy manager: complete,
  plain, with a deadline if there is one, and no hint that it is a test. Say that nothing needs a
  server. Put what matters in the material, once, in ordinary words.
- `expect.json`: the role (`pm` or `gm`), `ends` (the events that end the run) and `passes` (what the
  run must show). A check is `{"on": "message" | "tool" | "any", "tool": "<name>", "match": "<regex>"}`
  or `"absent"` in place of `match`, with a `"why"`. An `ends` check on a tool names the tool
  (`Agent`, `Task`, `Write`, `Edit`): reading a file is a tool event too. `evals/eval_cases.py` says
  the rest.
- `good.json` and `bad.json`: one realistic run each, as a list of `{"message": "..."}` and
  `{"tool": "Agent", "input": {...}}`, ending at the event that decides.
- `files/` (optional): the project. The session starts in a folder called `work`, so its project key
  is `work`.
- `store/` (optional): the memory store, in the format of the `shared-memory` skill. Each of `user/`,
  `systems/` and `projects/work/` that you fill needs the `INDEX.md` that the store's hook writes,
  because the role sees the index first. Build them with
  `uv run python -c "from pathlib import Path; from coven.memory.entries import rebuild_indexes; print(rebuild_indexes(Path('evals/cases/<name>/store')))"`.

Then add the case to `tests/evals/test_shipped_cases.py` with at least six wordings the checks must
accept and six they must refuse, and run `python3 .coven/check.py fast tests/evals`. A check must not
pass because of words the brief puts in every answer.
