# Skill Receipts — Test Plan

## How to Run

Run the automated suite with Python 3.9+ (stdlib only, no packages to install):

```bash
python3 -m unittest discover -s utilities/skill-receipts/tests -v
```

Every test runs against isolated temporary fixtures and never reads or touches your real `~/.claude` directory.

## Pass Criteria

1. All 15 automated cases (`T01`–`T15`) pass with zero skipped tests on both macOS and Ubuntu Linux (Python 3.9 and 3.12).
2. Read-only behavior and zero prompt/secret leakage are verified automatically via tree-wide SHA-256 hashes (`T13`) and planted canary strings (`T12`).
3. Real-world verification (`T16`) runs against an actual Claude Code transcript and matches manual `jq` inspection, with dated results recorded in `TEST-LOG.md`.

---

## Automated Fixture Suite (`test_skill_receipts.py`)

### Attribution & Verdicts

- **T01 — Slash-command applied (short alias):** Skill declares `model: haiku`. Triggered via `/model-probe`. Transcript serves `claude-haiku-4-5-20251001` for 2/2 turns -> `APPLIED` (`slash-command`).
- **T02 — Skill-tool silently ignored:** Skill declares `model: haiku` and `effort: low`. Triggered via the `Skill` tool (`input.skill = "model-probe"`). Transcript serves `claude-sonnet-5-5` for 30/30 turns -> `NOT APPLIED`, effort `CANNOT VERIFY`, with a `context: fork` / `/skill-name` workaround hint.
- **T03 — Quality-drop mismatch:** Skill declares `model: opus`. Triggered via the `Skill` tool inside a Sonnet session. Transcript serves `claude-sonnet-5-5` for 4/4 turns -> `NOT APPLIED`.
- **T04 — Partial match breakdown:** Skill declares `model: opus`. Transcript serves 2 turns on `claude-opus-4-6` and 3 turns on `claude-sonnet-5-5` -> `PARTIAL` with exact `2/5` matched breakdown.
- **T05 — Exact dated model ID matching:** Skill pins `model: claude-haiku-4-5-20251001`. Matches exact model ID (`APPLIED`) and rejects `claude-haiku-4-5-20250801` (`NOT APPLIED`) instead of matching loosely by family name.
- **T06 — Multi-step `tool_result` continuity:** Skill runs 3 sequential tool calls (`Read`, `Grep`, `Bash`), producing 3 `type: "user"` records carrying `tool_result` blocks between assistant replies -> all 4 assistant turns stay attributed to the same skill run.
- **T07 — Clean turn-window boundary:** After a skill finishes, the next real human text prompt closes the skill window so later assistant turns on the session model are not misattributed to the earlier skill.
- **T08 — Plugin-namespaced skill resolution:** Skill invoked as `myplugin:audit-check` resolves `SKILL.md` under `<claude-dir>/plugins/...` and filters cleanly via both `--skill audit-check` and `--skill myplugin:audit-check`.
- **T09 — Forked subagent (`context: fork`) & effort checks:** Links nested `subagents/*.jsonl` turns to the parent forked skill run and checks both model and explicit `effort` fields (`APPLIED` when matching, `NOT APPLIED` when mismatched).
- **T10 — Missing effort never guessed:** When no effort field is recorded in the transcript, effort verdict is strictly `CANNOT VERIFY` (shown as `cannot verify` in text/markdown), never `APPLIED` or `NOT APPLIED`.
- **T11 — Headless `stream-json` & `--debug-file` logs:** Accurately parses `claude -p ... --output-format stream-json --verbose` transcripts via `--transcript` and Claude Code debug logs (`SkillTool returning ... for skill <name>` + `[API:timing] dispatching to ... model=...`) via `--debug-file`.

### Privacy, Safety & Resilience

- **T12 — Zero-PII canary leakage check:** Plants unique canary strings in user prompts, assistant replies, Bash tool inputs/results, and corrupt JSONL lines, then runs `--format text`, `--format markdown`, and `--format json` (with and without `--all`). Asserts zero canary strings appear in stdout or stderr.
- **T13 — Read-only SHA-256 immutability check:** Hashes every file and records the full directory tree across `--claude-dir`, `--skills-dir`, transcripts, and debug files before and after running multiple CLI flag combinations. Asserts the tree is bit-for-bit identical.
- **T14 — Malformed, missing & schema-drift resilience:**
  - Empty `.jsonl` -> exit `0`, zero receipts.
  - Truncated/corrupt JSON line mid-file -> warns cleanly without leaking the line's contents, parses remaining valid lines, exit `0`.
  - Non-empty explicit `--transcript` with an unrecognized JSONL schema -> exit `1` (never silently reports a clean run).
  - Missing `SKILL.md` for an invoked skill -> `SKILL NOT FOUND`, no traceback.
  - CRLF frontmatter, single/double-quoted YAML values, inline comments, missing frontmatter, interrupted zero-turn runs (`NO TURNS`), and nonexistent `--claude-dir` -> handled cleanly without tracebacks.
- **T15 — CLI filters, output formats & exit codes:**
  - `--version` prints version and exits `0`.
  - `--format json` matches the documented schema (`tool`, `version`, `summary`, `warnings`, `receipts`).
  - `--format markdown` outputs paste-ready Markdown with home paths shortened to `~`.
  - `--all`, `--last`, `--last 2`, `--since 24h`, `--since 2026-12-01`, `--skill`, and `--project` filter accurately.
  - `--fail-on-mismatch` exits `0` when all pinned runs match, `2` on any `NOT APPLIED` or `PARTIAL`, and `1` on an unreadable explicit `--transcript`.

---

## Real-World Verification

- **T16 — Real Claude Code transcript & 4-way probe:**
  1. Run a temporary scratch skill (`model: haiku`, `effort: low`) inside an isolated scratch directory four ways: interactive `/skill-name`, model-invoked `Skill` tool, headless `claude -p ... --output-format stream-json --verbose`, and `context: fork`.
  2. Run `skill_receipts.py` read-only against the resulting transcripts and cross-check every receipt against manual `jq` inspection of the same JSONL files.
  3. Clean up the scratch skill and record the exact commands, Claude Code version, and output in `TEST-LOG.md`.
