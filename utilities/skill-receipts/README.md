# Skill Receipts

I built Skill Receipts to verify whether Claude Code actually served the `model:` and `effort:` pins declared in your `SKILL.md` frontmatter.

It reads your local Claude Code session transcripts and debug logs, matches each skill invocation to its `SKILL.md` declaration, and prints an exact receipt of what was requested versus which model actually answered each turn.

## When to use it

1. **Catch silent quota and cost burn** — You pin `model: haiku` on routine skills (commit messages, formatting, log summaries) while running Opus or Sonnet in your main session. When Claude auto-invokes a skill through the `Skill` tool, it can display "Loaded skill" while still serving every turn on Opus or Sonnet, burning 5x–15x your 5-hour quota or API spend. Run `skill_receipts.py` after a session to flag every mismatch and see the workaround (`context: fork` with a pinned agent, or invoking `/skill-name` directly).
2. **Catch silent quality drops on pinned review skills** — You code on Sonnet or Haiku for speed and pin `model: opus` and `effort: high` on a `security-review` or `migration-audit` skill. Before trusting a high-stakes review, run `python3 skill_receipts.py --last` to confirm Opus actually served those turns instead of falling back to your cheaper session model.
3. **Post-update regression check** — After updating Claude Code or installing a new skill that declares `model:`, run `python3 skill_receipts.py --since 7d` (or check a headless `claude -p ... --output-format stream-json --verbose` transcript with `--fail-on-mismatch`) to verify in a second whether frontmatter pins take effect on your current version.
4. **Zero-PII bug report receipts** — Run `python3 skill_receipts.py --format markdown` to copy a clean, redacted receipt (skill name, Claude Code version, invocation path, declared pin, served models, turn counts — zero prompt text) directly into a GitHub issue or team thread instead of writing `jq` queries by hand.

## Worked examples

### Default terminal output (`text`)

```text
$ python3 skill_receipts.py --since 24h

Skill Receipts — 2 pinned skill runs (scanned ~/.claude/projects)

1. model-probe  [NOT APPLIED]
   time:        2026-12-07 14:18:04 UTC
   session:     ~/.claude/projects/-Users-you-app/9c4a12e0.jsonl (Claude Code 2.1.287)
   invoked via: Skill tool
   declared:    model=haiku, effort=low
   served:      claude-sonnet-5-5 (30/30 turns)
   effort:      cannot verify (not recorded in transcript)
   workaround:  Skill tool invocations can ignore frontmatter pins; invoke via /model-probe
                or add `context: fork` with a pinned agent in SKILL.md.

2. security-review  [APPLIED]
   time:        2026-12-07 15:02:19 UTC
   session:     ~/.claude/projects/-Users-you-app/a18f04b1.jsonl (Claude Code 2.1.287)
   invoked via: slash-command (/security-review)
   declared:    model=opus, effort=high
   served:      claude-opus-4-6 (4/4 turns)
   effort:      cannot verify (not recorded in transcript)

Summary: 1 APPLIED, 1 NOT APPLIED
```

### Redacted Markdown receipt (`--format markdown`)

```bash
python3 skill_receipts.py --last 1 --format markdown
```

```markdown
| Skill | Verdict | Invoked Via | Declared Pin | Served Models | Effort | Claude Code |
| --- | --- | --- | --- | --- | --- | --- |
| `model-probe` | **NOT APPLIED** | `Skill` tool | `model: haiku`, `effort: low` | `claude-sonnet-5-5` (30/30) | cannot verify | `2.1.287` |

- **Source:** `~/.claude/projects/-Users-you-app/9c4a12e0.jsonl` (2026-12-07 14:18:04 UTC)
- **Workaround:** Invoke via `/model-probe` directly, or add `context: fork` with a pinned agent.
```

### CI or headless regression check (`--fail-on-mismatch`)

```bash
claude -p "/model-probe summarize status" --output-format stream-json --verbose > run.jsonl
python3 skill_receipts.py --transcript run.jsonl --fail-on-mismatch
echo "exit code: $?"
# exit code: 2  (mismatch detected)
```

## Quick start / Install

Requires **Python 3.9+**. Uses the Python standard library only — zero `pip install` or external packages required.

```bash
git clone https://github.com/asyoutoshx/garage.git
python3 garage/utilities/skill-receipts/skill_receipts.py --last 5
```

Or download `skill_receipts.py` directly and run it anywhere:

```bash
python3 skill_receipts.py --since 7d
```

### Optional: install as a Claude Code skill

If you want to ask Claude Code to run Skill Receipts on request, copy this folder into your personal skills directory:

```bash
mkdir -p ~/.claude/skills/skill-receipts
cp garage/utilities/skill-receipts/skill_receipts.py garage/utilities/skill-receipts/SKILL.md ~/.claude/skills/skill-receipts/
```

Then ask Claude Code to check your recent skill receipts (or run `/skill-receipts`). The included `SKILL.md` instructs Claude Code to execute the read-only script and summarize its output without reading raw transcript prompt text.

## CLI reference

```text
python3 skill_receipts.py [options]
```

| Option | Description |
| --- | --- |
| `--claude-dir PATH` | Claude config directory (default: `~/.claude`). |
| `--transcript PATH` | Inspect a specific session JSONL or headless `stream-json` file (repeatable). |
| `--debug-file PATH` | Inspect a Claude Code `--debug-file` log to cross-check `SkillTool` and API timing lines (repeatable). |
| `--skills-dir PATH` | Extra directory to scan for `SKILL.md` files (repeatable). |
| `--project PATH` | Filter sessions to a specific project path. |
| `--last [N]` | Show only the most recent `N` skill runs (defaults to `1` when passed bare). |
| `--since SPEC` | Filter runs by age or date (e.g., `24h`, `7d`, `2026-12-01`). |
| `--skill NAME` | Filter by skill name (exact name or suffix after `plugin:`). |
| `--all` | Include unpinned skills (`NO PIN`), which are hidden by default. |
| `--format FMT` | Output format: `text` (default), `markdown`, or `json`. |
| `--fail-on-mismatch` | Exit with code `2` if any pinned skill is `NOT APPLIED` or `PARTIAL`. |
| `--version` | Print version and exit. |

### Skill discovery & matching rules

- **Where `SKILL.md` is scanned:** `<claude-dir>/skills/**/SKILL.md`, `<project>/.claude/skills/**/SKILL.md`, `<project>/.agents/skills/**/SKILL.md`, `<claude-dir>/plugins/**/SKILL.md`, plus any `--skills-dir` paths.
- **Turn attribution:** Tracks slash-command invocations (`/skill-name`), model-invoked `Skill` tool calls (including `plugin:skill-name`), and `context: fork` runs (`subagents/*.jsonl`). Attributes every assistant turn until the next genuine human user turn (ignoring `tool_result` wrapper records) or session end.
- **Model matching:** Short family aliases (`haiku`, `sonnet`, `opus`, `fable`) match any served model ID containing that family token. Exact dated model IDs (e.g., `claude-haiku-4-5-20251001`) require an exact case-insensitive match so version mismatches are flagged explicitly.
- **Effort matching:** Checked only when an explicit effort field exists in the transcript or forked subagent record; otherwise reported as `cannot verify (not recorded in transcript)`.

### Verdicts

| Verdict | Meaning |
| --- | --- |
| `APPLIED` | 100% of assistant turns in the skill window matched the declared `model:` pin. |
| `NOT APPLIED` | 0% of assistant turns matched (shows served model IDs and workaround hint when triggered via `Skill` tool). |
| `PARTIAL` | Mixed models inside the same skill window (shows exact `X/Y` breakdown per model). |
| `NO PIN` | Skill ran, but its `SKILL.md` declares neither `model:` nor `effort:` (shown only with `--all`). |
| `SKILL NOT FOUND` | Transcript invoked a skill whose `SKILL.md` could not be found on disk. |
| `NO TURNS` | Skill was invoked, with zero assistant turns recorded afterwards (e.g., interrupted run). |

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success (and no mismatches if `--fail-on-mismatch` is set). |
| `1` | Usage error, unreadable explicit path, or unrecognized transcript schema (when an explicit file has zero recognizable records). |
| `2` | `--fail-on-mismatch` triggered by one or more `NOT APPLIED` or `PARTIAL` runs. |

## Tests

Automated synthetic fixture tests covering attribution, exact vs. alias matching, tool-call continuity, zero-PII canary leakage, read-only immutability, malformed log handling, and exit codes live in [`tests/`](tests/).

Real-run verification logs against live Claude Code transcripts (including a 4-way probe comparing slash commands, `Skill` tool invocations, headless `stream-json`, and `context: fork` runs against manual `jq` inspection) will be published in `tests/TEST-LOG.md` before release.

## Safety & limits

- **100% read-only and offline:** Never creates, modifies, or deletes any files on your machine, and makes zero network requests.
- **Zero prompt or secret leakage:** Never prints user prompts, assistant replies, file contents, or arbitrary tool inputs — only skill names, timestamps, invocation paths, Claude Code versions (when present), declared pins, served model IDs, and turn counts, with home paths shortened to `~`.
- **Effort checking is partial:** Claude Code does not log thinking or effort levels on every transcript turn. Wherever that field is absent, Skill Receipts reports `cannot verify` rather than guessing.
- **Unofficial local log format:** Covers local Claude Code transcripts and debug logs only (it does not intercept live network traffic or patch Claude Code). If a future Claude Code update changes the internal JSONL schema, Skill Receipts emits an unrecognized-format warning instead of falsely reporting a clean run.

## License

MIT.
