# Skill Receipts: test plan

## Run it

```bash
python3 -B -m unittest discover -s utilities/skill-receipts/tests -v
```

Each run builds synthetic Claude Code data in a new temp folder with `make_fixtures.py` and points a fake `HOME` at it. Your real `~/.claude` is never read.

## Pass rule

1. Every case below passes, none skipped, on macOS and Ubuntu, on Python 3.9 and a current 3.x.
2. The release zip builds twice to the same SHA-256, and a clean install from that zip gives the exact expected verdicts.
3. The real Claude Code check (T16) matches a manual inspection of the same transcripts, with results in `TEST-LOG.md`.

## Cases

| Case | What is checked |
| --- | --- |
| T01 | `/model-probe` with `model: haiku`, served by Haiku for 2 of 2 replies: `APPLIED`. A reply split over two lines counts once. |
| T02 | The same skill started through the Skill tool, served by Sonnet for 30 of 30 replies: `NOT APPLIED`, with the fix line. |
| T03 | `model: opus` through the Skill tool in a Sonnet session: `NOT APPLIED`. |
| T04 | 2 Opus and 3 Sonnet replies: `PARTIAL`, `2 of 5`. |
| T05 | A dated model ID matches only itself; another dated Haiku ID is `NOT APPLIED`. |
| T06 | Read, Grep and Bash tool results between four replies stay inside one run. |
| T07 | Your next message ends the run; later Sonnet replies are not counted. |
| T08 | `myplugin:audit-check` finds its `SKILL.md` under `plugins/`, and `--skill audit-check` and `--skill myplugin:audit-check` both select it. |
| T09 | `context: fork` runs (Skill tool, linked by agent ID; slash command, linked by prompt ID) count only subagent replies; recorded effort `high` against `effort: low` is `NOT APPLIED`. A fork whose subagent file is missing is `NO TURNS`, not a main-thread count. |
| T10 | No effort recorded: effort is `cannot verify`, never a guess. |
| T11 | Headless `stream-json` output, its saved-session lookup for slash prompts, and `--debug-file` logs (background requests and new prompts excluded). |
| T12 | Canary strings planted in prompts, replies, tool inputs, skill arguments and subagent text never appear in any output format. |
| T13 | SHA-256 of every fixture file and the whole fake home, before and after 17 option combinations: identical. No `__pycache__` is written. |
| T14 | Empty files (warning), a truncated line mid-file, a non-transcript file (exit 1), records without a model field (warning), missing `SKILL.md`, CRLF and quoted frontmatter, no frontmatter, a missing `--claude-dir` (exit 1): no tracebacks. |
| T15 | JSON keys, Markdown with session file names only, `--last`, `--last 2`, `--since` (date, `24h`, `7d`), `--skill`, `--all`, `--project`, and exit codes 0, 1 and 2. |
| Rules | Model-family matching, exact-ID matching, `inherit`, and frontmatter parsing, tested directly. |
| R01 | The workflows pin every action to a full commit of a release that runs on Node 24, and run Python 3.9 only on runners that `setup-python` builds it for. |
| R02 | A Skill tool call that Claude Code refused (`is_error`) gives no receipt. |
| R03 | A helper subagent (for example `Explore`) started inside a normal skill is not counted as the skill's replies. |
| R04 | The default scan warns about files with skill marks but no readable records, records without a model field, and files with no records; `--fail-on-mismatch` then exits 1 instead of passing. |
| R05 | With a fake `HOME`, the home part of an encoded project folder name never appears in any output; Markdown shows only the session file name. |
| R06 | An undated ID pin (`claude-haiku-4-5`) matches its dated snapshots; a dated pin still rejects another date. |
| R07 | Odd JSON types in every field of a small session (945 variants): no traceback. |
| R08 | `--since` keeps headless runs that have no timestamp and says so. |
| R09 | A plugin with several cached versions uses the newest (`1.3.0` over `1.2.0`, `1.10.0` over `1.9.0`, newest folder time otherwise). |
| R10 | The README install notes: Command Line Tools on a fresh Mac, `unzip` on Linux, `curl -fLO`, and UTC dates for `--since`. |
| T16 | Real Claude Code: a scratch `model-probe` skill (`model: haiku`, `effort: low`) run as a slash command, through the Skill tool, headless with `stream-json`, and as `context: fork` with a pinned agent. Receipts compared with a manual read of the same transcripts. |
