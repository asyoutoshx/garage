# Skill Receipts: test log

Version 1.0.0, tested on Monday 7 December 2026.

## Setup

- Mac with Apple silicon, macOS 27.2.1
- Claude Code 2.1.337
- Python 3.9.6 (Apple's `/usr/bin/python3`) and Python 3.15.0 (Homebrew)

## Unit suite, T01 to T15

```bash
/usr/bin/python3 -B -m unittest discover -s utilities/skill-receipts/tests -v
python3 -B -m unittest discover -s utilities/skill-receipts/tests -v   # 3.15.0
```

Result on both: `Ran 18 tests ... OK`, none skipped. The fixtures are synthetic transcripts shaped like the files Claude Code 2.1.337 wrote in the T16 runs below.

| Case | Result |
| --- | --- |
| T01 slash command, alias pin | `APPLIED`, 2 of 2 replies on Haiku; a reply split over two transcript lines counted once |
| T02 Skill tool, pin ignored | `NOT APPLIED`, Sonnet 30 of 30, fix line printed |
| T03 opus pin in a Sonnet session | `NOT APPLIED`, Sonnet 4 of 4 |
| T04 mixed models | `PARTIAL`, 2 of 5 |
| T05 exact dated model ID | exact ID `APPLIED`; another dated Haiku ID `NOT APPLIED` |
| T06 tool results inside a run | 4 of 4 replies kept in one run |
| T07 next message ends the run | 1 reply counted, 3 later Sonnet replies not counted |
| T08 plugin skill | `myplugin:audit-check` found under `plugins/`; both `--skill` spellings select it |
| T09 `context: fork` | Skill tool fork linked by agent ID and slash fork linked by prompt ID; only subagent replies counted; effort `high` against `low` is `NOT APPLIED`; fork with a missing subagent file is `NO TURNS` |
| T10 effort not recorded | `cannot verify`, never a guess |
| T11 headless and debug input | stream-json, saved-session lookup for a slash prompt, and debug log (background requests and the next prompt excluded) all correct |
| T12 canaries | 0 of 5 canary strings in any output format |
| T13 read-only | fixture tree and the whole test home folder hash-identical after 17 option combinations; no `__pycache__` |
| T14 bad input | empty file, truncated line, non-transcript file (exit 1), missing model field (warning), missing `SKILL.md`, CRLF and quoted frontmatter, no frontmatter, missing `--claude-dir` (exit 1): no tracebacks |
| T15 formats, filters, exit codes | JSON keys, Markdown with `~` paths, `--last`, `--last 2`, `--since` (date, `24h`, `7d`), `--skill`, `--all`, `--project`; exit codes 0, 1, 2 |

I also broke the code on purpose in 13 different ways (for example counting the reply that calls the Skill tool, treating tool results as new messages, guessing effort, counting background requests in debug logs). Four of them first got through, so I added tests for those cases. Against the final code, the suite fails for all 13.

## T16, real Claude Code runs

I made a throwaway project folder under `/tmp` with two skills and one agent:

- `model-probe`: `model: haiku`, `effort: low`, body "Reply with the single word PROBE".
- `fork-probe`: the same pins plus `context: fork`, `agent: probe-agent`, `background: false`.
- `probe-agent`: `model: haiku`.

The session model was Sonnet in every run. I used `--setting-sources project` so my own settings stayed out of the test. Nothing was installed in my real skills folder.

| Way | Command | What the transcript showed | Receipt |
| --- | --- | --- | --- |
| 1. Slash command | `claude -p "/model-probe" --model sonnet` | `<command-name>/model-probe</command-name>`, then one reply from `claude-haiku-5-5` with `effort: low` | `APPLIED`, effort `APPLIED` |
| 2. Claude uses the Skill tool | `claude -p "Use the Skill tool to run the model-probe skill, then follow its instructions." --model sonnet --debug-file ...` | Skill `tool_use` with `input.skill = model-probe`; the tool result said `model: claude-haiku-5-5`, but the next reply came from `claude-sonnet-5-5` with `effort: low` | `NOT APPLIED` (0 of 1 on haiku), effort `APPLIED`, fix line printed |
| 3. Headless | `claude -p "/model-probe" --model sonnet --output-format stream-json --verbose > run.jsonl` | `system/init` with `claude_code_version 2.1.337`, one reply from `claude-haiku-5-5`; the stream does not name the slash command | read the matching saved session: `APPLIED` |
| 4a. Fork, slash | `claude -p "/fork-probe" --model sonnet` | main transcript holds `/fork-probe`; `subagents/agent-*.jsonl` reply from `claude-haiku-5-5`, `effort: low`, `attributionSkill: fork-probe` | `APPLIED`, effort `APPLIED` |
| 4b. Fork, Skill tool | `claude -p "Use the Skill tool to run the fork-probe skill ..." --model sonnet --output-format stream-json --verbose` | tool result `status: forked` with an `agentId`; that subagent replied with `claude-haiku-5-5`, `effort: low`; the main thread went on with Sonnet | `APPLIED`, effort `APPLIED` |

More checks on the same runs:

- Way 4b again with `--forward-subagent-text`: the stream then carries the subagent reply (`parent_tool_use_id` set, `claude-haiku-5-5`), and the receipt from the stream alone is `APPLIED` (effort `cannot verify`, since the stream has no effort field). Without that flag and without the saved session, the receipt is `NO TURNS` with a warning that says why.
- Debug logs: way 2 gives `NOT APPLIED` (one Sonnet request after `SkillTool returning ... for skill model-probe`; the earlier Haiku request that names the session is not counted), way 4b gives `APPLIED` (Haiku request from `agent:custom`). The way 3 debug log has no slash-command line at all, and Skill Receipts says so.
- I checked every receipt against a manual `jq` read of the same files: reply models and effort per message ID, the Skill `tool_use` and its result, and the subagent files. All five runs matched: same skill, same way it started, same replies counted, same models and effort.

What this showed about Claude Code 2.1.337:

- A slash command applies both pins. When Claude starts the skill through the Skill tool, the effort pin applies but the model pin does not, even though the transcript records the pinned model in the tool result. The Claude Code docs describe the same: the model applies when you run the skill as `/name`, and when Claude runs it, the session keeps its model.
- `context: fork` with an agent pinned to Haiku was served by Haiku in both ways, including when Claude started it through the Skill tool.

## The skill itself in Claude Code

I unzipped the release zip into the throwaway project's `.claude/skills/` folder and ran it with Haiku as the session model:

- `claude -p "/skill-receipts --claude-dir <scratch copy of the T16 transcripts> --skill model-probe --last 2"`: Claude ran the script as one command without a permission prompt (the skill's `allowed-tools` rule matched) and showed the receipt unchanged: 1 `APPLIED`, 1 `NOT APPLIED` with its fix line.
- Asking Claude in plain words to check my skill receipts: in headless mode the Skill tool was refused with `Execute skill: skill-receipts`, because headless runs cannot answer permission prompts. With `--allowedTools "Skill(skill-receipts)"` it ran the script and showed the receipt. The README says this.

## Clean install on this Mac

```bash
python3 tools/build_release.py
```

- Built with Python 3.9.6, built again with 3.9.6, and built with 3.15.0: all three zips byte-identical (`cmp`), same SHA-256.
- In a brand-new empty home folder with a stripped environment (`env -i HOME=<new folder> PATH=/usr/bin:/bin`), I followed the README: `curl -LO` the zip and its `.sha256` (from the local build, as `file://` URLs), `shasum -a 256 -c` (OK), `unzip -o` into `~/.claude/skills/`. Result: exactly `LICENSE README.md SKILL.md TEST-LOG.md skill_receipts.py`, script mode 755, the rest 644.
- With both Pythons: `--version` printed `skill-receipts 1.0.0`; `--help` exit 0; `python3 ~/.claude/skills/skill-receipts/skill_receipts.py --last` from `/` exit 0; the synthetic tree gave all 17 expected verdicts; `--fail-on-mismatch` exit 2, and 0 on a clean skill; a bad flag exit 1; 0 canary hits across text, Markdown and JSON output.
- Read-only: the installed package and the fixture tree hashed the same before and after all runs. Apple's Python wrote its own 16 startup-module caches under `~/Library/Caches/com.apple.python` (it does the same for `python3 -c pass`); with `python3 -B` the whole home folder hashed the same before and after.

## Pending: runs after publish

- GitHub Actions on Ubuntu and macOS runners: the unit suite on Python 3.9, 3.12 and Apple's Python, the zip built on Linux and macOS and compared byte for byte, and a clean install from the fresh zip.
- The release check: downloading the published zip and checksum from GitHub on fresh macOS and Ubuntu runners, installing into an empty home folder, and checking exact verdicts.
- An interactive Claude Code session in the terminal. All Claude Code runs above were headless (`claude -p`).
