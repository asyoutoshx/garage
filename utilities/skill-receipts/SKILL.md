---
name: skill-receipts
description: Verify whether Claude Code applied the model and effort pins declared in SKILL.md frontmatter by running the read-only skill_receipts.py CLI on local session transcripts. Use when the user asks to check skill model receipts, audit whether a skill actually ran on Haiku/Sonnet/Opus, catch silent model fallbacks, or generate a redacted bug-report receipt.
---

# Skill Receipts

Run the bundled, read-only `skill_receipts.py` script to verify whether recent Claude Code skill runs honored their `model:` and `effort:` frontmatter pins.

## Rules

- **100% read-only:** Never edit, create, or delete transcript files, debug logs, or `SKILL.md` files.
- **Do not read raw transcripts directly:** Do not open or dump `~/.claude/projects/**/*.jsonl` files or quote user prompts, assistant replies, or tool inputs. Rely strictly on the redacted output from `skill_receipts.py`.
- **Offline only:** Do not install packages or make network calls (`skill_receipts.py` uses Python 3.9+ stdlib only).

## How to run

Locate `skill_receipts.py` alongside this `SKILL.md` file (for example `~/.claude/skills/skill-receipts/skill_receipts.py` or `utilities/skill-receipts/skill_receipts.py`), then run it with `python3` using flags that match the user's request:

- Recent skill runs (default quick check):
  ```bash
  python3 <skill-dir>/skill_receipts.py --last 5
  ```
- Only the most recent skill run:
  ```bash
  python3 <skill-dir>/skill_receipts.py --last
  ```
- Runs within a time window:
  ```bash
  python3 <skill-dir>/skill_receipts.py --since 7d
  ```
- Specific skill (exact name or suffix after `plugin:`):
  ```bash
  python3 <skill-dir>/skill_receipts.py --skill <name>
  ```
- Include unpinned skills (`NO PIN`):
  ```bash
  python3 <skill-dir>/skill_receipts.py --last 10 --all
  ```
- Paste-ready redacted table for a GitHub issue or team thread:
  ```bash
  python3 <skill-dir>/skill_receipts.py --last 5 --format markdown
  ```
- Explicit transcript or debug log:
  ```bash
  python3 <skill-dir>/skill_receipts.py --transcript <path.jsonl>
  python3 <skill-dir>/skill_receipts.py --debug-file <debug.log>
  ```

## How to summarize the receipt

Present a concise summary built strictly from the script output:

1. **Overall counts:** Number of `APPLIED`, `NOT APPLIED`, `PARTIAL`, `SKILL NOT FOUND`, and `NO TURNS` runs.
2. **Per-run receipt:** Skill name, verdict, invocation path (`slash-command`, `Skill` tool, or forked run), declared `model:` / `effort:` pin, actual served model(s) with turn counts, and effort status (note clearly when `cannot verify` because effort is not logged in the transcript).
3. **Workaround on mismatch:** When a `Skill` tool invocation shows `NOT APPLIED` or `PARTIAL`, surface the script's workaround: invoke the skill directly as `/<skill-name>`, or set `context: fork` with a pinned agent in its `SKILL.md`.
4. **Exit code context:** If `--fail-on-mismatch` was requested, report whether the script exited `0` (all matched), `2` (mismatches found), or `1` (usage/path/schema warning).
