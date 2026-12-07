# Skill Receipts

A `SKILL.md` can pin a model and an effort level:

```yaml
model: haiku
effort: low
```

Skill Receipts tells you whether Claude Code actually served those pins. It reads your local Claude Code transcripts and prints a receipt for each skill run: how the skill was started, what its `SKILL.md` asked for, and which model answered every turn.

I built it after finding that the same skill gives different answers depending on how it starts. On Claude Code 2.1.337, a `/model-probe` slash command was served by Haiku as pinned. When Claude started the same skill through the Skill tool, every reply came from the Sonnet session model, even though the transcript said the skill had loaded with Haiku. The Claude Code docs say so too: the `model` field applies when you run the skill as `/name`, and when Claude runs the skill, the session keeps its model.

## What it is for

- **Cost.** You pin `model: haiku` on routine skills while your session runs on Opus or Sonnet. Skill Receipts shows which of those runs really used Haiku.
- **Quality.** You pin `model: opus` and `effort: high` on a review skill while you code on a faster model. Check `--last` before you trust the review.
- **After an update.** Run `--since 7d`, or check a headless run with `--fail-on-mismatch`, to see whether pins still work on your current Claude Code version.
- **Bug reports.** `--format markdown` gives a paste-ready receipt with skill names, versions, pins, models and turn counts, and no prompt text.

## Install

You need Python 3.9 or newer. Nothing else: no packages, no network. On a Mac, `python3` comes with Apple's Command Line Tools: a fresh Mac asks to install them the first time you run `python3`.

### Claude Code skill

```bash
mkdir -p ~/.claude/skills
cd ~/.claude/skills
curl -fLO https://github.com/asyoutoshx/garage/releases/download/skill-receipts-v1.0.1/skill-receipts-v1.0.1.zip
curl -fLO https://github.com/asyoutoshx/garage/releases/download/skill-receipts-v1.0.1/skill-receipts-v1.0.1.zip.sha256
shasum -a 256 -c skill-receipts-v1.0.1.zip.sha256
unzip -o skill-receipts-v1.0.1.zip
rm skill-receipts-v1.0.1.zip skill-receipts-v1.0.1.zip.sha256
```

This gives you `~/.claude/skills/skill-receipts/SKILL.md`. In Claude Code, type `/skill-receipts` (add flags after it, for example `/skill-receipts --since 7d`), or ask Claude to check your skill receipts. The skill runs the script and shows you its output. The skill pre-approves only its own script command, so that runs without a prompt.

When Claude starts the skill on its own (instead of you typing `/skill-receipts`), Claude Code asks permission first (`Execute skill: skill-receipts`), unless your permission mode approves it automatically, as auto mode does. Headless `claude -p` runs refuse unanswered prompts, so there you add `--allowedTools "Skill(skill-receipts)"`.

On Linux, use `sha256sum -c` instead of `shasum -a 256 -c`, and install `unzip` first if your system does not have it (for example `sudo apt install unzip`).

### Command line

The same folder works as a plain command, from any directory:

```bash
python3 ~/.claude/skills/skill-receipts/skill_receipts.py --last
```

Or clone the repository and run `python3 garage/skills/skill-receipts/skill_receipts.py`.

## Example

```text
$ python3 skill_receipts.py --last 2

Skill Receipts 1.0.1: 2 skill runs (scanned 5 session files in ~/.claude/projects)

1. model-probe  [APPLIED]
   time:        2026-12-07 14:33:09 UTC
   source:      ~/.claude/projects/~-probe/0f3c9a2e-1111-4a2b-9c3d-5e6f7a8b9c0d.jsonl (Claude Code 2.1.337)
   invoked via: slash command (/model-probe)
   skill file:  ~/probe/.claude/skills/model-probe/SKILL.md
   declared:    model=haiku, effort=low
   served:      claude-haiku-5-5 (1/1 turns)
   model:       APPLIED (1 of 1 turns on haiku)
   effort:      APPLIED (1 of 1 recorded turns at low)

2. model-probe  [NOT APPLIED]
   time:        2026-12-07 14:33:38 UTC
   source:      ~/.claude/projects/~-probe/7b2d4e6f-2222-4c3d-8e9f-0a1b2c3d4e5f.jsonl (Claude Code 2.1.337)
   invoked via: Skill tool
   skill file:  ~/probe/.claude/skills/model-probe/SKILL.md
   declared:    model=haiku, effort=low
   served:      claude-sonnet-5-5 (1/1 turns)
   model:       NOT APPLIED (0 of 1 turns on haiku)
   effort:      APPLIED (1 of 1 recorded turns at low)
   fix:         Claude Code keeps the session model when Claude calls a skill through the Skill tool. Run it as /model-probe, or add `context: fork` with a pinned agent to its SKILL.md.

Summary: 1 APPLIED, 1 NOT APPLIED
```

Both fixes in that last line are tested: the same skill as `/model-probe` was served by Haiku, and a `context: fork` skill with an agent pinned to Haiku was served by Haiku even when Claude started it through the Skill tool.

Asking the model which model it is does not tell you. In my tests, Haiku answered "I'm Claude Opus 5.5", going by the model name in Claude Code's system prompt, and Claude Code showed `Loaded skill · claude-haiku-5-5` for a run that Opus answered. The model ID recorded on each reply in the transcript is what Skill Receipts reads.

## Options

| Option | What it does |
| --- | --- |
| `--claude-dir PATH` | Claude config folder (default `~/.claude`). |
| `--transcript PATH` | Check one session `.jsonl` or headless `--output-format stream-json --verbose` output. Repeatable. |
| `--debug-file PATH` | Check a Claude Code `--debug-file` log. Repeatable. |
| `--skills-dir PATH` | Extra folder to search for `SKILL.md`. Repeatable. |
| `--project PATH` | Only sessions that started in `PATH` or below. |
| `--last [N]` | Only the N most recent runs (1 if no number). |
| `--since SPEC` | Only runs since `30m`, `24h`, `7d`, `2w`, or a date like `2026-12-01`. Dates and times are UTC. Headless output has no timestamps, so those runs are kept, with a warning. |
| `--skill NAME` | Only this skill (exact name, or the part after `plugin:`). |
| `--all` | Also show skills that pin nothing (`NO PIN`) and skills built into Claude Code (`BUILT-IN`). |
| `--format FMT` | `text` (default), `markdown` or `json`. Markdown names each session file without its folders. |
| `--fail-on-mismatch` | Exit 2 if any run is `NOT APPLIED` or `PARTIAL`, and exit 1 if a transcript with skill runs could not be fully read. |
| `--version` | Print `skill-receipts 1.0.1`. |

Exit codes: `0` success, `1` bad arguments, an unreadable file, a file that is not a Claude Code transcript or debug log, or (with `--fail-on-mismatch`) a transcript that mentions skills but could not be fully read, `2` a mismatch with `--fail-on-mismatch`.

## Verdicts

| Verdict | Meaning |
| --- | --- |
| `APPLIED` | Every reply in the skill run matched the pins. |
| `NOT APPLIED` | No reply matched a pin. |
| `PARTIAL` | Some replies matched and some did not; the receipt shows `X of Y`. |
| `NO TURNS` | The skill started but no reply was recorded (for example an interrupted run). |
| `CANNOT VERIFY` | The skill pins only `effort`, and the transcript did not record effort. |
| `SKILL NOT FOUND` | The transcript ran a skill whose `SKILL.md` is not on disk now. |
| `NO PIN` | The `SKILL.md` pins neither `model` nor `effort`. Hidden unless you pass `--all`. |
| `BUILT-IN` | A skill that ships inside Claude Code, such as `/update-config`. It has no `SKILL.md` you can pin. Hidden unless you pass `--all`. |

The model and effort checks are shown on their own lines. The headline verdict is the worse of the two.

## How it decides

- **Finding skills.** It reads frontmatter from `~/.claude/skills/**/SKILL.md`, `<project>/.claude/skills/**/SKILL.md` and `<project>/.agents/skills/**/SKILL.md` (for the session's folder and its parents), `~/.claude/plugins/**/SKILL.md` (the newest version folder when a plugin has several cached versions), and any `--skills-dir`. For a `context: fork` skill without its own `model`, the pinned model of its `agent` counts.
- **Finding runs.** A `/name` slash command, a `Skill` tool call (including `plugin:name`), and `context: fork` runs, which are matched to their file under `subagents/`. A `Skill` tool call that Claude Code refused (for example a permission prompt nobody answered) is not a run.
- **Which replies count.** Every assistant reply from the moment the skill starts until your next real message. Tool results do not end a run. One reply split over several transcript lines counts once. For a forked skill only the subagent's replies count. Helper subagents that a normal skill starts (for example an `Explore` agent) are not counted as the skill's replies.
- **Matching models.** `haiku`, `sonnet`, `opus` and `fable` match any model ID of that family. A dated ID such as `claude-haiku-4-5-20251001` must match exactly, so a different dated version is flagged. An ID without a date, such as `claude-haiku-4-5`, matches itself and its dated versions (`claude-haiku-4-5-20251001`). `inherit` is not a pin.
- **Effort.** Compared only where the transcript records an effort level for a reply. Claude Code 2.1.337 records it on each reply in session transcripts; headless stream output and debug logs do not, so there it says `cannot verify`. It never guesses.
- **Headless runs.** Headless output does not name a slash command given as the prompt, so for a `stream-json` file Skill Receipts reads the matching saved session from `~/.claude/projects` when it exists. Forked subagent replies appear in headless output only with `--forward-subagent-text`.
- **Debug logs.** Only Skill tool runs appear in a debug log (`SkillTool returning ... for skill`, `SkillTool executing forked skill ...`); requests are counted from the `[API:timing] dispatching ... model=` lines of the main conversation or the forked agent. Slash commands are not logged there.

## What it reads, and what it never does

- It only reads. It never creates, changes or deletes a file, and makes no network calls. My tests hash every fixture file and the whole test home folder before and after every option combination.
- One note on Apple's `/usr/bin/python3`: the interpreter itself caches 16 of its own startup modules in `~/Library/Caches/com.apple.python` the first time it runs (`python3 -c pass` does the same). Skill Receipts adds nothing to that. Run `python3 -B` if you want even that off.
- It prints only skill names, timestamps, how a skill started, the Claude Code version, the declared pins, model IDs and turn counts. It never prints prompts, replies, file contents or tool inputs. Paths in your home folder are shortened to `~`, including the home part of Claude Code's project folder names (`~/.claude/projects/~-myapp/...`).

## Limits

- It covers local Claude Code transcripts and debug logs only. It does not watch live traffic or change Claude Code.
- Pins are read from each `SKILL.md` as it is now. If you edited a skill after running it, the receipt compares against the new pins.
- The transcript format is internal to Claude Code and can change. If assistant records lose their model field, or a session file has no records Skill Receipts can read, it warns; a file you pass by name with no transcript records exits `1`, and so does any unreadable skill run under `--fail-on-mismatch`, instead of a clean pass.
- I tested against Claude Code 2.1.337 on macOS.

## Tests

The test suite lives in the [repository](https://github.com/asyoutoshx/garage/tree/main/skills/skill-receipts). From a clone, run:

```bash
python3 -B -m unittest discover -s skills/skill-receipts/tests -v
```

The suite builds synthetic transcripts that mirror what Claude Code 2.1.337 writes, then checks every verdict, filter, format and exit code, plants canary strings to prove nothing private is printed, and hashes the fixtures to prove nothing is written.

## License

MIT. The license text ships as `LICENSE` in the release zip and sits at the top of the repository.
