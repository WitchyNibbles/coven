# The GM asks through the question tool. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the general manager asks every pending decision through `AskUserQuestion`, keeps commands,
drafts and results in the chat, and falls back to today's text form where the tool is missing.

**Architecture:** one new section in `skills/manager/SKILL.md` plus a pointer to it from every
sentence that asks the user to decide. The OpenCode override keeps its text and gets the new
source hash; `opencode/content/` is regenerated.

**Tech Stack:** Markdown skill text, pytest text tests.

**Spec:** `docs/specs/2026-12-18-gm-asks-with-question-tool-design.md`

## Global Constraints

- Checks: `python3 .coven/check.py fast <tests>` while working; no suppressions, no weakened
  rules, never `--no-verify`.
- Commits carry no `Co-Authored-By` trailer and no "Generated with" line.
- No personal identifiers, user names, hosts or work paths in tracked files.
- CHANGELOG: add `## Unreleased` above `## 0.3.0`, one short bullet in the file's style.
- Skill prose: plain, short sentences, no new jargon; the section name is exactly
  `## Asking the user` and the pointer text is `(Asking the user)`.
- After any change to `skills/manager/SKILL.md`: update the sha256 in the first line of
  `opencode/overrides/skills/manager/SKILL.md`, then `uv run python -m coven.opencode.content`.

## Review Focus

- A place in the skill that still asks the user to decide but does not point to the section.
- The production-step flow: the commands must still be shown in full in the chat, not only inside
  the dialog.
- Instruction-type asks (`/rename gm`, trusting a workspace, `claude attach`) wrongly turned into
  dialog questions.
- Existing tests that pin exact sentences of the manager (`tests/test_skills_text.py`) broken by a
  reworded sentence: keep each pinned sentence, or say why it changed.
- The OpenCode content: no `AskUserQuestion` reaches `opencode/content/`.

---

### Task 1: the manager asks through the question tool

**Files:**
- Modify: `skills/manager/SKILL.md`
- Modify: `opencode/overrides/skills/manager/SKILL.md` (first line's sha256 only)
- Regenerate: `opencode/content/` (`uv run python -m coven.opencode.content`)
- Test: `tests/test_skills_text.py`, `tests/oc/test_oc_content.py`
- Modify: `CHANGELOG.md`

**Interfaces:** none (text only).

- [ ] **Step 1: Write the failing tests** in `tests/test_skills_text.py`:
  - `test_the_gm_asks_decisions_with_the_question_tool`: `section_of(body("manager"),
    "## Asking the user", <next heading>)` names `AskUserQuestion`, "At most four questions per
    call", `(Recommended)`, and that the chat keeps commands, drafts, links, results and the
    `Waiting on you` line while the dialog carries the decision only.
  - `test_the_gm_clears_pm_traffic_before_opening_the_dialog`: the section says the open dialog
    holds the whole turn, to reply to every PM message waiting first, and to leave the questions in
    the chat when the user may not answer soon and a PM, timer or scheduled step needs the GM.
  - `test_the_gm_asks_in_the_chat_without_the_tool`: the section keeps the text form where the
    tool is not available (a background session, another harness).
  - `test_every_decision_the_gm_asks_points_to_the_question_tool`, parametrized over an anchor
    phrase of each place in the spec's "The places that ask" list: the paragraph or list item that
    holds the anchor also holds `Asking the user`.
  - In `tests/oc/test_oc_content.py`, `test_opencode_manager_keeps_the_text_form`: the rendered
    manager has no `AskUserQuestion` and still holds `Checked: <every source`.
- [ ] **Step 2: Run them; the new manager tests fail, the OpenCode guard passes.**
- [ ] **Step 3: Write the section and the pointers** per the spec; keep every sentence other tests
  pin, or change those tests only where the spec changes the behaviour they pin, and say so.
- [ ] **Step 4: Update the override hash, regenerate the content, run**
  `python3 .coven/check.py fast tests/test_skills_text.py tests/oc/test_oc_content.py tests/test_plugin_structure.py`:
  pass.
- [ ] **Step 5: CHANGELOG bullet; commit** `feat(manager): ask the user's decisions through the
  question tool`.
