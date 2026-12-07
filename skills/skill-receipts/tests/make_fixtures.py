#!/usr/bin/env python3
"""Build a synthetic Claude Code data tree for testing Skill Receipts.

The records mirror the shape Claude Code 2.1.337 writes (session JSONL,
subagent files, headless stream-json, --debug-file lines). Every path, ID and
string here is made up. Canary strings are planted in prompts, replies and
tool inputs so tests can prove none of them are ever printed.

    python3 make_fixtures.py OUTDIR              # writes OUTDIR/claude, OUTDIR/work/app, ...
    python3 make_fixtures.py --check RUNS.json   # exit 0 only if `--all --format json`
                                                 # output over OUTDIR/claude matches EXPECTED
"""
import json
import os
import sys

VERSION = "2.1.337"
CANARIES = ("CANARY_PROMPT_9f8a2b", "CANARY_REPLY_7c1d4e", "CANARY_BASH_SECRET_sk_live_abc123",
            "CANARY_SKILL_ARGS_5e6f70", "CANARY_SUBAGENT_3a4b5c")
HAIKU, HAIKU_OLD = "claude-haiku-4-5-20251001", "claude-haiku-4-5-20250801"
SONNET, OPUS = "claude-sonnet-5-5", "claude-opus-4-6"

# (skill, time, verdict) for `--all --format json` over OUTDIR/claude, oldest first.
EXPECTED = [
    ("model-probe", "2026-12-01T10:00:01Z", "APPLIED"),          # T01 slash, alias
    ("model-probe", "2026-12-02T10:00:02Z", "NOT APPLIED"),      # T02 Skill tool, 30 sonnet turns
    ("quality-check", "2026-12-03T10:00:02Z", "NOT APPLIED"),    # T03 opus pin, sonnet served
    ("quality-check", "2026-12-03T12:00:01Z", "PARTIAL"),        # T04 2 of 5
    ("exact-pin", "2026-12-04T10:00:01Z", "APPLIED"),            # T05 exact ID
    ("exact-pin", "2026-12-04T11:00:01Z", "NOT APPLIED"),        # T05 other dated ID
    ("model-probe", "2026-12-04T12:00:01Z", "APPLIED"),          # T06 tool_result continuity
    ("model-probe", "2026-12-04T13:00:01Z", "APPLIED"),          # T07 window ends at next prompt
    ("myplugin:audit-check", "2026-12-05T10:00:02Z", "APPLIED"),  # T08 plugin skill
    ("fork-probe", "2026-12-05T11:00:02Z", "APPLIED"),           # T09 fork via Skill tool
    ("fork-probe", "2026-12-05T12:00:01Z", "NOT APPLIED"),       # T09 fork via slash, effort high
    ("plain-skill", "2026-12-06T09:00:01Z", "NO PIN"),           # hidden without --all
    ("ghost-skill", "2026-12-06T10:00:02Z", "SKILL NOT FOUND"),  # T14
    ("model-probe", "2026-12-06T11:00:01Z", "NO TURNS"),         # interrupted
    ("crlf-skill", "2026-12-06T12:00:01Z", "APPLIED"),           # CRLF, quotes, comments
    ("old-skill", "2026-12-06T17:00:01Z", "SKILL NOT FOUND"),    # slash run of a deleted skill
    ("fork-probe", "2026-12-06T18:00:02Z", "NO TURNS"),          # fork whose subagent file is gone
    ("update-config", "2026-12-06T19:00:01Z", "BUILT-IN"),       # skill bundled with Claude Code, hidden without --all
]

SKILLS = {
    "model-probe": "---\nname: model-probe\ndescription: Probe skill.\nmodel: haiku\neffort: low\n---\nReply PROBE.\n",
    "quality-check": "---\nname: quality-check\ndescription: Review.\nmodel: opus\n---\nReview carefully.\n",
    "exact-pin": "---\nname: exact-pin\nmodel: %s\n---\nBody.\n" % HAIKU,
    "fork-probe": ("---\nname: fork-probe\nmodel: haiku\neffort: low\ncontext: fork\nagent: probe-agent\n"
                   "background: false\n---\nReply PROBE.\n"),
    "plain-skill": "---\nname: plain-skill\ndescription: No pins here.\n---\nBody.\n",
    "crlf-skill": "---\r\nname: 'crlf-skill'\r\nmodel: \"haiku\"   # cheap model\r\neffort: low # comment\r\n---\r\nBody.\r\n",
    "no-frontmatter": "Just a body, no frontmatter.\n",
}


class Session:
    """Writes one session JSONL in Claude Code's record shape."""

    def __init__(self, cwd, session_id):
        self.cwd, self.session_id, self.records, self.n = cwd, session_id, [], 0

    def _base(self, kind, ts, **extra):
        self.n += 1
        rec = {"type": kind, "uuid": "u-%s-%03d" % (self.session_id[:8], self.n), "timestamp": ts,
               "sessionId": self.session_id, "cwd": self.cwd, "version": VERSION, "isSidechain": False,
               "userType": "external", "entrypoint": "cli", "gitBranch": "main"}
        rec.update(extra)
        self.records.append(rec)
        return rec

    def noise(self, ts):
        self.records.append({"type": "attachment", "timestamp": ts, "sessionId": self.session_id,
                             "attachment": {"type": "date", "date": ts[:10]}})
        self.records.append({"type": "queue-operation", "operation": "enqueue", "timestamp": ts,
                             "sessionId": self.session_id, "content": CANARIES[0]})

    def prompt(self, ts, text, prompt_id="p1"):
        return self._base("user", ts, promptId=prompt_id, message={"role": "user", "content": text})

    def command(self, ts, name, prompt_id="p1", args=""):
        content = "<command-message>%s</command-message>\n<command-name>/%s</command-name>" % (name, name)
        if args:
            content += "\n<command-args>%s</command-args>" % args
        self._base("user", ts, promptId=prompt_id, message={"role": "user", "content": content})

    def skill_body(self, ts, name, prompt_id="p1", base=None):
        base = base or "/work/.claude/skills/%s" % name
        self._base("user", ts, promptId=prompt_id, isMeta=True, message={"role": "user", "content": [
            {"type": "text", "text": "Base directory for this skill: %s\n\nBody %s" % (base, CANARIES[3])}]})

    def reply(self, ts, model, mid, effort=None, text=None, tools=(), skill=None, split=False):
        content = []
        for tool_id, name, tool_input in tools:
            content.append({"type": "tool_use", "id": tool_id, "name": name, "input": tool_input})
        extra = {"requestId": "req_" + mid}
        if effort:
            extra.update(effort=effort, perTurnEffort=effort)
        if skill:
            extra["attributionSkill"] = skill
        message = {"id": "msg_" + mid, "type": "message", "role": "assistant", "model": model,
                   "stop_reason": "end_turn", "usage": {"input_tokens": 3, "output_tokens": 5}}
        if split:  # Claude Code writes one record per content block of the same response
            self._base("assistant", ts, message=dict(message, content=[{"type": "thinking", "thinking": ""}]), **extra)
        self._base("assistant", ts, message=dict(message, content=content or [
            {"type": "text", "text": text or ("reply " + CANARIES[1])}]), **extra)

    def skill_call(self, ts, model, mid, tool_id, skill, effort=None):
        self.reply(ts, model, mid, effort, tools=[(tool_id, "Skill", {"skill": skill, "args": CANARIES[3]})])

    def tool_result(self, ts, tool_id, detail=None, prompt_id="p1"):
        rec = self._base("user", ts, promptId=prompt_id, message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tool_id, "content": "output " + CANARIES[2]}]})
        if detail is not None:
            rec["toolUseResult"] = detail

    def write(self, folder):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, self.session_id + ".jsonl")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            for rec in self.records:
                handle.write(json.dumps(rec, separators=(",", ":")) + "\n")
        return path


def write(path, text, newline="\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline=newline) as handle:
        handle.write(text)


def subagent(folder, agent_id, agent_type, model, effort, skill, prompt_id, ts):
    records = [
        {"type": "user", "uuid": "s-%s-1" % agent_id, "timestamp": ts, "isSidechain": True, "agentId": agent_id,
         "isMeta": True, "promptId": prompt_id, "version": VERSION,
         "message": {"role": "user", "content": "Reply PROBE. " + CANARIES[4]}},
        {"type": "assistant", "uuid": "s-%s-2" % agent_id, "timestamp": ts, "isSidechain": True,
         "agentId": agent_id, "promptId": prompt_id, "version": VERSION, "effort": effort,
         "perTurnEffort": effort, "attributionSkill": skill,
         "message": {"id": "msg_sub_" + agent_id, "role": "assistant", "model": model,
                     "content": [{"type": "text", "text": "PROBE " + CANARIES[4]}]}},
    ]
    write(os.path.join(folder, "agent-%s.jsonl" % agent_id),
          "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records))
    write(os.path.join(folder, "agent-%s.meta.json" % agent_id),
          json.dumps({"agentType": agent_type, "isBuiltIn": False, "model": model}))


def build(out):
    out = os.path.abspath(out)
    claude = os.path.join(out, "claude")
    cwd = os.path.join(out, "work", "app")
    projects = os.path.join(claude, "projects", "-work-app")
    for name, text in SKILLS.items():
        write(os.path.join(cwd, ".claude", "skills", name, "SKILL.md"), text, newline="")
    write(os.path.join(cwd, ".claude", "agents", "probe-agent.md"),
          "---\nname: probe-agent\ndescription: Probe agent.\nmodel: haiku\n---\nReply with one word.\n")
    write(os.path.join(claude, "skills", "personal-pin", "SKILL.md"), "---\nname: personal-pin\nmodel: sonnet\n---\nBody.\n")
    write(os.path.join(claude, "plugins", "cache", "market", "myplugin", "1.0.0", "skills", "audit-check", "SKILL.md"),
          "---\nname: audit-check\ndescription: Plugin audit.\nmodel: opus\n---\nAudit.\n")
    write(os.path.join(claude, "plugins", "cache", "market", "myplugin", "1.0.0", ".claude-plugin", "plugin.json"),
          json.dumps({"name": "myplugin", "version": "1.0.0"}))

    def day(d, h, s):
        return "2026-12-%02dT%02d:00:%02dZ" % (d, h, s)

    # T01: slash command, alias pin honoured, effort recorded.
    s = Session(cwd, "a1000000-0000-4000-8000-000000000001")
    s.noise(day(1, 10, 0))
    s.command(day(1, 10, 1), "model-probe", args=CANARIES[3])
    s.skill_body(day(1, 10, 1), "model-probe")
    s.reply(day(1, 10, 2), HAIKU, "t01a", "low", split=True)
    s.reply(day(1, 10, 3), HAIKU, "t01b", "low")
    s.write(projects)

    # T02 + T10: Skill tool, pin ignored for 30 turns, no effort recorded.
    s = Session(cwd, "a1000000-0000-4000-8000-000000000002")
    s.prompt(day(2, 10, 1), "please summarize " + CANARIES[0])
    s.skill_call(day(2, 10, 2), SONNET, "t02call", "toolu_t02", "model-probe")
    s.tool_result(day(2, 10, 2), "toolu_t02", {"success": True, "commandName": "model-probe", "model": HAIKU})
    s.skill_body(day(2, 10, 2), "model-probe")
    for i in range(30):
        if i < 29:
            s.reply(day(2, 10, 3), SONNET, "t02-%02d" % i,
                    tools=[("toolu_b%02d" % i, "Bash", {"command": "echo " + CANARIES[2]})])
            s.tool_result(day(2, 10, 3), "toolu_b%02d" % i)
        else:
            s.reply(day(2, 10, 4), SONNET, "t02-%02d" % i)
    s.write(projects)

    # T03: opus pin via Skill tool in a sonnet session. T04: same skill by slash, mixed.
    s = Session(cwd, "a1000000-0000-4000-8000-000000000003")
    s.prompt(day(3, 10, 1), "review this " + CANARIES[0])
    s.skill_call(day(3, 10, 2), SONNET, "t03call", "toolu_t03", "quality-check", "medium")
    s.tool_result(day(3, 10, 2), "toolu_t03", {"success": True, "commandName": "quality-check"})
    for i in range(4):
        s.reply(day(3, 10, 3), SONNET, "t03-%d" % i, "medium")
    s.command(day(3, 12, 1), "quality-check", prompt_id="p2")
    s.skill_body(day(3, 12, 1), "quality-check", prompt_id="p2")
    for i, model in enumerate([OPUS, OPUS, SONNET, SONNET, SONNET]):
        s.reply(day(3, 12, 2), model, "t04-%d" % i)
    s.write(projects)

    # T05: exact dated ID pin, matched and then a different dated ID.
    for sid, hour, model in (("4", 10, HAIKU), ("5", 11, HAIKU_OLD)):
        s = Session(cwd, "a1000000-0000-4000-8000-00000000000" + sid)
        s.command(day(4, hour, 1), "exact-pin")
        s.skill_body(day(4, hour, 1), "exact-pin")
        s.reply(day(4, hour, 2), model, "t05-" + sid)
        s.write(projects)

    # T06: Read, Grep, Bash tool results between four replies stay in one run.
    s = Session(cwd, "a1000000-0000-4000-8000-000000000006")
    s.command(day(4, 12, 1), "model-probe")
    s.skill_body(day(4, 12, 1), "model-probe")
    for i, (name, tool_input) in enumerate((("Read", {"file_path": "/x/" + CANARIES[2]}),
                                            ("Grep", {"pattern": CANARIES[2]}),
                                            ("Bash", {"command": "cat " + CANARIES[2]}))):
        s.reply(day(4, 12, 2), HAIKU, "t06-%d" % i, "low", tools=[("toolu_t06_%d" % i, name, tool_input)])
        s.tool_result(day(4, 12, 2), "toolu_t06_%d" % i)
    s.reply(day(4, 12, 3), HAIKU, "t06-3", "low")
    s.write(projects)

    # T07: the next human prompt closes the window.
    s = Session(cwd, "a1000000-0000-4000-8000-000000000007")
    s.command(day(4, 13, 1), "model-probe")
    s.skill_body(day(4, 13, 1), "model-probe")
    s.reply(day(4, 13, 2), HAIKU, "t07-0", "low")
    s.prompt(day(4, 13, 3), "Now do something else " + CANARIES[0], prompt_id="p2")
    for i in range(3):
        s.reply(day(4, 13, 4), SONNET, "t07-after-%d" % i, "medium")
    s.write(projects)

    # T08: plugin-namespaced skill.
    s = Session(cwd, "a1000000-0000-4000-8000-000000000008")
    s.prompt(day(5, 10, 1), "audit " + CANARIES[0])
    s.skill_call(day(5, 10, 2), OPUS, "t08call", "toolu_t08", "myplugin:audit-check")
    s.tool_result(day(5, 10, 2), "toolu_t08", {"success": True, "commandName": "myplugin:audit-check"})
    s.reply(day(5, 10, 3), OPUS, "t08-0")
    s.write(projects)

    # T09: context: fork through the Skill tool (linked by agentId) and by slash (linked by promptId).
    s = Session(cwd, "a1000000-0000-4000-8000-000000000009")
    s.prompt(day(5, 11, 1), "run the fork probe " + CANARIES[0], prompt_id="pf1")
    s.skill_call(day(5, 11, 2), SONNET, "t09call", "toolu_t09", "fork-probe", "medium")
    s.tool_result(day(5, 11, 2), "toolu_t09", {"success": True, "commandName": "fork-probe", "status": "forked",
                                               "agentId": "a09f0000000000001", "result": CANARIES[4]}, prompt_id="pf1")
    s.reply(day(5, 11, 3), SONNET, "t09-after", "medium")  # main thread, not the skill
    s.prompt(day(5, 12, 1), "/fork-probe", prompt_id="pf2")
    s.records.append({"type": "system", "subtype": "local_command", "timestamp": day(5, 12, 1),
                      "content": "<local-command-stdout>PROBE</local-command-stdout>", "sessionId": s.session_id})
    path = s.write(projects)
    folder = os.path.join(path[:-6], "subagents")
    subagent(folder, "a09f0000000000001", "probe-agent", HAIKU, "low", "fork-probe", "pf1", day(5, 11, 2))
    subagent(folder, "a09f0000000000002", "probe-agent", HAIKU, "high", "fork-probe", "pf2", day(5, 12, 1))

    # Unpinned skill, missing skill, interrupted run, built-in command, CRLF frontmatter.
    s = Session(cwd, "a1000000-0000-4000-8000-000000000010")
    s.command(day(6, 9, 1), "plain-skill")
    s.skill_body(day(6, 9, 1), "plain-skill")
    s.reply(day(6, 9, 2), SONNET, "t10-0")
    s.prompt(day(6, 10, 1), "use ghost " + CANARIES[0], prompt_id="p2")
    s.skill_call(day(6, 10, 2), SONNET, "t10call", "toolu_t10", "ghost-skill")
    s.tool_result(day(6, 10, 2), "toolu_t10", {"success": True, "commandName": "ghost-skill"}, prompt_id="p2")
    s.reply(day(6, 10, 3), SONNET, "t10-1")
    s.command(day(6, 11, 1), "model-probe", prompt_id="p3")
    s.skill_body(day(6, 11, 1), "model-probe", prompt_id="p3")
    s.prompt(day(6, 11, 30), "[Request interrupted by user]", prompt_id="p4")
    s.command(day(6, 11, 40), "model", prompt_id="p5")  # built-in, not a skill
    s.command(day(6, 12, 1), "crlf-skill", prompt_id="p6")
    s.skill_body(day(6, 12, 1), "crlf-skill", prompt_id="p6")
    s.reply(day(6, 12, 2), HAIKU, "t10-2", "low")
    s.write(projects)

    # A deleted skill run by slash, and a fork whose subagent file is missing.
    s = Session(cwd, "a1000000-0000-4000-8000-000000000012")
    s.command(day(6, 17, 1), "old-skill")
    s.skill_body(day(6, 17, 1), "old-skill")
    s.reply(day(6, 17, 2), SONNET, "t12-0")
    s.prompt(day(6, 18, 1), "fork again " + CANARIES[0], prompt_id="p2")
    s.skill_call(day(6, 18, 2), SONNET, "t12call", "toolu_t12", "fork-probe")
    s.tool_result(day(6, 18, 2), "toolu_t12", {"success": True, "commandName": "fork-probe", "status": "forked",
                                               "agentId": "a12f0000000000009"}, prompt_id="p2")
    s.reply(day(6, 18, 3), SONNET, "t12-after")  # main thread, must not be counted for the fork
    s.prompt(day(6, 19, 0), "next " + CANARIES[0], prompt_id="p3")
    s.command(day(6, 19, 1), "update-config", prompt_id="p4")
    s.skill_body(day(6, 19, 1), "update-config", prompt_id="p4",
                 base="/tmp/claude-501/bundled-skills/%s/0a1b2c3d" % VERSION)
    s.reply(day(6, 19, 2), SONNET, "t12-builtin")
    s.write(projects)

    # T11: headless stream-json (Skill tool) and a --debug-file log, outside the projects folder.
    stream = [
        {"type": "system", "subtype": "init", "cwd": cwd, "session_id": "b2000000-0000-4000-8000-000000000011",
         "model": SONNET, "claude_code_version": VERSION, "tools": ["Skill", "Bash"]},
        {"type": "assistant", "parent_tool_use_id": None, "session_id": "b2000000-0000-4000-8000-000000000011",
         "message": {"id": "msg_s11a", "role": "assistant", "model": SONNET, "content": [
             {"type": "tool_use", "id": "toolu_s11", "name": "Skill", "input": {"skill": "model-probe"}}]}},
        {"type": "user", "parent_tool_use_id": None, "session_id": "b2000000-0000-4000-8000-000000000011",
         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_s11",
                                                  "content": "Launching skill: model-probe"}]},
         "tool_use_result": {"success": True, "commandName": "model-probe", "model": HAIKU}},
        {"type": "assistant", "parent_tool_use_id": None, "session_id": "b2000000-0000-4000-8000-000000000011",
         "message": {"id": "msg_s11b", "role": "assistant", "model": SONNET,
                     "content": [{"type": "text", "text": "PROBE " + CANARIES[1]}]}},
        {"type": "result", "subtype": "success", "session_id": "b2000000-0000-4000-8000-000000000011",
         "result": "PROBE " + CANARIES[1], "modelUsage": {SONNET: {"outputTokens": 9}}},
    ]
    write(os.path.join(out, "headless", "stream.jsonl"),
          "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in stream))
    skills_dir = os.path.join(cwd, ".claude", "skills")
    debug = [
        "2026-12-06T13:00:00.100Z [DEBUG] Watching for changes in skill/command directories: %s, %s"
        % (os.path.join(claude, "skills"), skills_dir),
        "2026-12-06T13:00:00.200Z [DEBUG] attribution header x-anthropic-billing-header: cc_version=%s.abc; cc_entrypoint=cli; cch=00000;" % VERSION,
        "2026-12-06T13:00:00.300Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % HAIKU,
        "2026-12-06T13:00:00.301Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r1 source=generate_session_title",
        "2026-12-06T13:00:01.000Z [DEBUG] attribution header x-anthropic-billing-header: cc_version=%s.abc; cc_entrypoint=cli; cch=00000; cc_prompt_id=11111111-1111-4111-8111-111111111111;" % VERSION,
        "2026-12-06T13:00:01.100Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % SONNET,
        "2026-12-06T13:00:01.101Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r2 source=sdk",
        "2026-12-06T13:00:02.000Z [DEBUG] SkillTool returning 3 newMessages for skill model-probe",
        "2026-12-06T13:00:02.050Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % HAIKU,
        "2026-12-06T13:00:02.051Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=rb source=generate_session_title",
        "2026-12-06T13:00:02.100Z [DEBUG] attribution header x-anthropic-billing-header: cc_version=%s.abc; cc_entrypoint=cli; cch=00000; cc_prompt_id=11111111-1111-4111-8111-111111111111;" % VERSION,
        "2026-12-06T13:00:02.200Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % SONNET,
        "2026-12-06T13:00:02.201Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r3 source=sdk",
        "2026-12-06T13:00:03.200Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % SONNET,
        "2026-12-06T13:00:03.201Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r4 source=sdk",
        "2026-12-06T13:00:04.000Z [DEBUG] SkillTool executing forked skill fork-probe with agent probe-agent",
        "2026-12-06T13:00:04.100Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % HAIKU,
        "2026-12-06T13:00:04.101Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r5 source=agent:custom",
        "2026-12-06T13:00:05.000Z [DEBUG] SkillTool forked skill fork-probe completed in 1000ms",
        "2026-12-06T13:00:05.100Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % SONNET,
        "2026-12-06T13:00:05.101Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r6 source=sdk",
        "2026-12-06T13:00:09.000Z [DEBUG] attribution header x-anthropic-billing-header: cc_version=%s.abc; cc_entrypoint=cli; cch=00000; cc_prompt_id=22222222-2222-4222-8222-222222222222;" % VERSION,
        "2026-12-06T13:00:09.100Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % SONNET,
        "2026-12-06T13:00:09.101Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r7 source=sdk",
        "2026-12-06T13:00:10.000Z [DEBUG] SkillTool returning 3 newMessages for skill exact-pin",
        "2026-12-06T13:00:10.100Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % HAIKU,
        "2026-12-06T13:00:10.101Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r8 source=sdk",
        "2026-12-06T13:00:20.000Z [DEBUG] attribution header x-anthropic-billing-header: cc_version=%s.abc; cc_entrypoint=cli; cch=00000; cc_prompt_id=33333333-3333-4333-8333-333333333333;" % VERSION,
        "2026-12-06T13:00:20.100Z [DEBUG] [API:timing] dispatching to firstParty model=%s" % SONNET,
        "2026-12-06T13:00:20.101Z [DEBUG] [API REQUEST] /v1/messages x-client-request-id=r9 source=sdk",
    ]
    write(os.path.join(out, "headless", "debug.log"), "\n".join(debug) + "\n")
    return {"claude": claude, "cwd": cwd, "projects": projects, "skills": skills_dir,
            "stream": os.path.join(out, "headless", "stream.jsonl"),
            "debug": os.path.join(out, "headless", "debug.log")}


def check(path):
    with open(path, "r", encoding="utf-8") as handle:
        runs = json.load(handle)["runs"]
    got = [(r["skill"], r["time"], r["verdict"]) for r in runs]
    for i, want in enumerate(EXPECTED):
        have = got[i] if i < len(got) else None
        print("%s %s" % ("ok  " if have == want else "FAIL", " | ".join(want)))
    if got != EXPECTED:
        print("verdicts differ: got %d runs, expected %d" % (len(got), len(EXPECTED)))
        return 1
    print("all %d verdicts match" % len(EXPECTED))
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check":
        sys.exit(check(sys.argv[2]))
    if len(sys.argv) != 2:
        sys.exit("usage: make_fixtures.py OUTDIR | make_fixtures.py --check RUNS.json")
    print(json.dumps(build(sys.argv[1]), indent=2))
