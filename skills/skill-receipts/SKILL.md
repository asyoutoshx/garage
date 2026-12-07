---
name: skill-receipts
description: Check whether Claude Code actually served the model and effort pinned in each skill's SKILL.md, by running the bundled read-only skill_receipts.py on local session transcripts. Use when asked to check skill receipts, to verify that a skill really ran on Haiku, Sonnet, Opus or Fable, to catch a skill silently running on the session model, or to make a redacted receipt for a bug report.
argument-hint: "[--last N] [--since 7d] [--skill NAME] [--all] [--format markdown]"
allowed-tools: Bash(python3 "${CLAUDE_SKILL_DIR}/skill_receipts.py" *)
---

# Skill Receipts

Run the bundled script. It only reads files, makes no network calls, and never prints prompts or replies.

Arguments from the user: `$ARGUMENTS`

1. Run exactly this command on its own, with the user's arguments above in place of `--last 5` if they gave any. Do not add pipes, `echo`, `&&` or anything else to it: the pre-approved permission covers only this command.

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/skill_receipts.py" --last 5
   ```

   Useful flags: `--since 7d`, `--skill NAME`, `--all` (also show skills with no pin), `--format markdown` (paste-ready receipt), `--transcript FILE`, `--debug-file FILE`, `--fail-on-mismatch`.

2. Show the receipt exactly as the script printed it, in a code block (or as-is for `--format markdown`). Do not shorten paths or drop lines. The exit code is in the tool result.

3. Below it, add a short summary built only from the script output:
   - how many runs were APPLIED, NOT APPLIED, PARTIAL, NO TURNS, CANNOT VERIFY or SKILL NOT FOUND;
   - for every NOT APPLIED or PARTIAL run, the `fix:` line the script printed;
   - say plainly when effort shows `cannot verify`.

Rules:
- Do not open, read or quote transcript files under `~/.claude/projects` yourself. Use only the script output.
- Do not edit any SKILL.md or transcript file, and do not install anything.
- If the script exits with code 1, show its error message. Exit code 2 only means `--fail-on-mismatch` found a mismatch.
