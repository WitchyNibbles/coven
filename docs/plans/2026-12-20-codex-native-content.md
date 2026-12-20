# Codex native content Implementation Plan (M1a)

> **For agentic workers:** Use coven:subagent-driven-development or a single-owner execution process with independent review.

**Goal:** Distribute a native Codex development plugin and native role definitions, with no custom runtime or authentication.

**Architecture:** A local marketplace contains a Codex plugin with generated skills. Separate native role TOML files have Coven-specific names. Render these from existing canonical source text when portable; use explicit Codex overrides where runtime semantics differ. The installer uses native Codex plugin commands documented from M0 and a non-destructive copy of role files for the first milestone. A later setup/doctor milestone manages ownership and validates the whole configuration.

**Tech Stack:** Python standard library, TOML/JSON/Markdown, native Codex 0.179.0.

**Spec:** docs/specs/2026-12-20-codex-support-design.md, M1 development content. This is intentionally a first independently testable slice. M1b owns automated setup/undo and doctor; M2 owns enforced guard/role isolation; M3 owns persistent GM/PM workflow. M1a does not claim that Codex is a protected PM runtime.

## Global constraints

- Work in feat/codex-native after M0 evidence. Keep source Claude Code and OpenCode content unchanged.
- Namespaced role identifiers `coven-explorer`, `coven-implementer`, `coven-reviewer`, `coven-final-reviewer` avoid generic role collisions.
- Native Codex tool permissions are inherited from the parent. Reviewer/explorer non-editing instructions are behavioral only; do not promise OS read-only enforcement.
- Use current native plugin/marketplace layout proved in M0. Do not copy credentials, modify installed user plugins, or silently change user's default model.
- Omit unavailable GM/PM, protected production and SDD-specific session features from the first package. Document exactly which skills/workflows are supported. Native software roles have a direct local and delegate-review workflow, with no invented compatibility layer.
- No live model calls in this milestone. Real discovery smoke test uses a throwaway configuration and never touches user's credentials.

## Review focus

- Generated output from a modified source is stale until regenerated and drift is detected.
- TOML roles preserve actual developer instructions and escape all characters correctly, including apostrophes, newline, backslashes.
- Native role names do not collide with existing generic roles.
- Missing source or bad metadata gives actionable failure rather than a partial or misdeclared package.
- The package contains only explicitly supported skills; no references to nonexistent tools or falsely advertised role isolation.

### Task 1: the source-to-native-content renderer and local plugin

**Files:** src/coven/codex/__init__.py, src/coven/codex/content.py, codex/content/ (generated marketplace, plugin manifest, skills and native roles), codex/overrides/ (runtime-specific references, source hashes when a full source file is overridden), tests/codex/test_content.py, codex/README.md. If an exact shared parser already exists, extract its portable part at the second use with tests and a separate commit. Avoid duplicating an entire generator.

**Interfaces:** `python -m coven.codex.content` renders to `codex/content`; `render_content(repo: Path, out: Path) -> None` builds deterministic output. Use `tomllib` in tests to validate generated roles and parse their descriptions/instructions. Output marketplace uses the M0 native manifest layout. Package name `coven`, marketplace name `coven-native`. Separate role files are under `codex/content/agents/`. Portable skills at minimum `clean-code`, `ceo-review`, `office-hours`, and `grill-me`; include `project-standard` if its dependency references are valid on Codex. Add a native local development skill: test-first, one owner or bounded parallel delegation with native spawn/message/wait/close, independent review when required, verified receipt and repo full checks. Native role files use canonical bodies, rewriting only runtime-specific instructions/role names. Model/effort should inherit the user's Codex selection unless a tested Codex setting is explicitly justified. Do not include an unusable skill reference in role bodies.

- [ ] Write failing tests for deterministic marketplace/plugin layout, source skill list (supported names), native role IDs and exact metadata/instructions, TOML validity with special characters, missing file/metadata failure and committed regeneration parity. Check every Coven skill/role reference resolves or is explicitly documented as an optional external dependency.
- [ ] Implement the minimal renderer with the existing repo paths and portable helpers. Generate the native package using M0-tested JSON manifests and role TOML. Adapt native roles for direct and delegated work, preserve test and evidence requirements. Provide native local-development skill (canonical native-specific text, use name `native-development`); use actual native agent tool semantics and preserve scope and risk review.
- [ ] Document exact local plugin installation, update and removal commands from M0 and role copy instructions that refuse overwriting an existing different file. Explain which parts work without Claude Code and how to select/use the four role IDs. Document behavioral review restriction and no guard/PM support yet.
- [ ] Regenerate and run `python3 .coven/check.py fast tests/codex tests/test_privacy.py` and commit. Run offline native discovery smoke test (M0 method) after the output is built. Independent review before full check and PR.
