"""Synthetic fixture tests for Skill Receipts (cases T01-T15).

Run from anywhere:  python3 -B -m unittest discover -s skills/skill-receipts/tests -v
Every run builds its fixtures in a new temp folder; nothing outside it is touched.
"""
import sys

sys.dont_write_bytecode = True

import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "skill_receipts.py")
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(HERE))
import make_fixtures as fx  # noqa: E402


def tree_hash(root):
    """(file count, sha256 over every relative path, mode and content)."""
    digest, count = hashlib.sha256(), 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(dirnames):
            digest.update(("D " + os.path.relpath(os.path.join(dirpath, name), root)).encode())
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            st = os.stat(path)
            digest.update(("F %s %o %d " % (os.path.relpath(path, root), st.st_mode, st.st_mtime_ns)).encode())
            with open(path, "rb") as handle:
                digest.update(handle.read())
            count += 1
    return count, digest.hexdigest()


class SkillReceiptsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="skill-receipts-test-")
        cls.home = os.path.join(cls.tmp, "home")  # fake HOME; real HOME is never used
        os.makedirs(cls.home)
        cls.p = fx.build(os.path.join(cls.home, "fixture"))
        cls.all = cls.json_runs("--claude-dir", cls.p["claude"], "--all")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def cli(cls, *args, home=None):
        env = {"HOME": home or cls.home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
        proc = subprocess.run([sys.executable, "-B", SCRIPT] + list(args), cwd=cls.tmp, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        assert "Traceback" not in proc.stderr, proc.stderr
        return proc

    @classmethod
    def json_runs(cls, *args):
        proc = cls.cli(*(list(args) + ["--format", "json"]))
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)["runs"]

    def run_at(self, skill, time):
        found = [r for r in self.all if r["skill"] == skill and r["time"] == time]
        self.assertEqual(len(found), 1, (skill, time))
        return found[0]

    # ------------------------------------------------ core attribution

    def test_expected_verdicts_for_whole_tree(self):
        self.assertEqual([(r["skill"], r["time"], r["verdict"]) for r in self.all], fx.EXPECTED)

    def test_t01_slash_command_alias_applied(self):
        r = self.run_at("model-probe", "2026-12-01T10:00:01Z")
        self.assertEqual(r["verdict"], "APPLIED")
        self.assertEqual(r["invoked_via"], "slash-command")
        self.assertEqual(r["served"], {fx.HAIKU: 2})  # split records of one reply count once
        self.assertEqual(r["model_check"], {"verdict": "APPLIED", "matched": 2, "of": 2})
        self.assertEqual(r["effort_check"]["verdict"], "APPLIED")
        self.assertEqual(r["claude_code_version"], fx.VERSION)
        self.assertIsNone(r["workaround"])

    def test_t02_skill_tool_pin_ignored(self):
        r = self.run_at("model-probe", "2026-12-02T10:00:02Z")
        self.assertEqual(r["verdict"], "NOT APPLIED")
        self.assertEqual(r["invoked_via"], "skill-tool")
        self.assertEqual(r["served"], {fx.SONNET: 30})
        self.assertEqual(r["declared"]["model"], "haiku")
        self.assertEqual(r["declared"]["effort"], "low")
        self.assertIn("/model-probe", r["workaround"])
        self.assertIn("context: fork", r["workaround"])
        text = self.cli("--claude-dir", self.p["claude"], "--skill", "model-probe").stdout
        self.assertIn("NOT APPLIED (0 of 30 turns on haiku)", text)

    def test_t03_quality_drop(self):
        r = self.run_at("quality-check", "2026-12-03T10:00:02Z")
        self.assertEqual((r["verdict"], r["served"]), ("NOT APPLIED", {fx.SONNET: 4}))
        self.assertEqual(r["effort_check"], None)  # no effort pin declared

    def test_t04_partial(self):
        r = self.run_at("quality-check", "2026-12-03T12:00:01Z")
        self.assertEqual(r["verdict"], "PARTIAL")
        self.assertEqual(r["model_check"], {"verdict": "PARTIAL", "matched": 2, "of": 5})
        self.assertEqual(r["served"], {fx.OPUS: 2, fx.SONNET: 3})
        text = self.cli("--claude-dir", self.p["claude"], "--skill", "quality-check").stdout
        self.assertIn("PARTIAL (2 of 5 turns on opus)", text)
        self.assertIn("%s (2/5 turns), %s (3/5 turns)" % (fx.OPUS, fx.SONNET), text)

    def test_t05_exact_model_id(self):
        ok = self.run_at("exact-pin", "2026-12-04T10:00:01Z")
        bad = self.run_at("exact-pin", "2026-12-04T11:00:01Z")
        self.assertEqual(ok["verdict"], "APPLIED")
        self.assertEqual(bad["verdict"], "NOT APPLIED")
        self.assertEqual(bad["served"], {fx.HAIKU_OLD: 1})

    def test_t06_tool_results_keep_the_window(self):
        r = self.run_at("model-probe", "2026-12-04T12:00:01Z")
        self.assertEqual((r["verdict"], r["turns"], r["served"]), ("APPLIED", 4, {fx.HAIKU: 4}))

    def test_t07_next_prompt_closes_the_window(self):
        r = self.run_at("model-probe", "2026-12-04T13:00:01Z")
        self.assertEqual((r["verdict"], r["turns"], r["served"]), ("APPLIED", 1, {fx.HAIKU: 1}))

    def test_t08_plugin_skill(self):
        r = self.run_at("myplugin:audit-check", "2026-12-05T10:00:02Z")
        self.assertEqual(r["verdict"], "APPLIED")
        self.assertIn(os.sep + "plugins" + os.sep, r["skill_file"])
        for name in ("audit-check", "myplugin:audit-check"):
            runs = self.json_runs("--claude-dir", self.p["claude"], "--skill", name)
            self.assertEqual([x["skill"] for x in runs], ["myplugin:audit-check"])

    def test_t09_forked_subagent_and_effort(self):
        tool = self.run_at("fork-probe", "2026-12-05T11:00:02Z")
        self.assertTrue(tool["forked"])
        self.assertEqual(tool["agent"], "probe-agent")
        self.assertEqual(tool["served"], {fx.HAIKU: 1})  # main-thread sonnet reply is not counted
        self.assertEqual(tool["effort_check"]["verdict"], "APPLIED")
        self.assertEqual(tool["verdict"], "APPLIED")
        self.assertIsNone(tool["workaround"])
        slash = self.run_at("fork-probe", "2026-12-05T12:00:01Z")
        self.assertTrue(slash["forked"])
        self.assertEqual(slash["model_check"]["verdict"], "APPLIED")
        self.assertEqual(slash["effort_check"]["verdict"], "NOT APPLIED")
        self.assertEqual(slash["effort_check"]["recorded"], {"high": 1})
        self.assertEqual(slash["verdict"], "NOT APPLIED")

    def test_t10_missing_effort_is_never_guessed(self):
        r = self.run_at("model-probe", "2026-12-02T10:00:02Z")
        self.assertEqual(r["effort_check"]["verdict"], "CANNOT VERIFY")
        text = self.cli("--claude-dir", self.p["claude"], "--skill", "model-probe").stdout
        self.assertIn("effort:      cannot verify (not recorded in transcript)", text)
        stream = self.json_runs("--claude-dir", self.p["claude"], "--transcript", self.p["stream"])
        self.assertEqual(stream[0]["effort_check"]["verdict"], "CANNOT VERIFY")

    def test_t11_stream_json_and_debug_file(self):
        stream = self.json_runs("--claude-dir", self.p["claude"], "--transcript", self.p["stream"])
        self.assertEqual([(r["skill"], r["verdict"], r["served"], r["claude_code_version"]) for r in stream],
                         [("model-probe", "NOT APPLIED", {fx.SONNET: 1}, fx.VERSION)])
        debug = self.json_runs("--claude-dir", self.p["claude"], "--debug-file", self.p["debug"])
        self.assertEqual([(r["skill"], r["verdict"], r["forked"], r["served"]) for r in debug],
                         [("model-probe", "NOT APPLIED", False, {fx.SONNET: 2}),
                          ("fork-probe", "APPLIED", True, {fx.HAIKU: 1}),
                          ("exact-pin", "APPLIED", False, {fx.HAIKU: 1})])  # next prompt closes it

    def test_t11_stream_json_prefers_saved_session(self):
        tmp = tempfile.mkdtemp(dir=self.tmp)
        sid = "c3000000-0000-4000-8000-000000000001"
        stream = os.path.join(tmp, "slash.jsonl")
        with open(stream, "w") as handle:  # a slash prompt leaves no skill name in headless output
            handle.write(json.dumps({"type": "system", "subtype": "init", "session_id": sid,
                                     "claude_code_version": fx.VERSION, "cwd": self.p["cwd"]}) + "\n")
            handle.write(json.dumps({"type": "assistant", "session_id": sid, "parent_tool_use_id": None,
                                     "message": {"id": "m1", "model": fx.HAIKU, "content": []}}) + "\n")
        proc = self.cli("--claude-dir", self.p["claude"], "--transcript", stream)
        self.assertIn("does not name a slash command", proc.stderr)
        saved = fx.Session(self.p["cwd"], sid)
        saved.command("2026-12-06T14:00:01Z", "model-probe")
        saved.skill_body("2026-12-06T14:00:01Z", "model-probe")
        saved.reply("2026-12-06T14:00:02Z", fx.HAIKU, "m1", "low")
        claude = os.path.join(tmp, "claude")
        saved.write(os.path.join(claude, "projects", "-work-app"))
        runs = self.json_runs("--claude-dir", claude, "--transcript", stream)
        self.assertEqual([(r["skill"], r["verdict"], r["invoked_via"]) for r in runs],
                         [("model-probe", "APPLIED", "slash-command")])

    def test_matching_and_frontmatter_rules(self):
        import skill_receipts as sr
        self.assertTrue(sr.model_matches("haiku", "claude-haiku-5-5"))
        self.assertTrue(sr.model_matches("Opus", "claude-opus-4-6"))
        self.assertFalse(sr.model_matches("haiku", "claude-sonnet-5-5"))
        self.assertTrue(sr.model_matches(fx.HAIKU, fx.HAIKU.upper()))
        self.assertFalse(sr.model_matches(fx.HAIKU, fx.HAIKU_OLD))
        self.assertFalse(sr.model_matches("claude-haiku-4", fx.HAIKU))  # IDs never match by bare prefix
        self.assertIsNone(sr.model_pin("inherit"))
        self.assertIsNone(sr.model_pin("default"))
        self.assertEqual(sr.model_pin("sonnet[1m]"), "sonnet[1m]")
        fm = sr.parse_frontmatter("\ufeff---\r\nname: \"x\"  # c\r\nmodel: 'haiku' # pin\r\neffort: high\r\n---\r\nbody")
        self.assertEqual(fm, {"name": "x", "model": "haiku", "effort": "high"})
        self.assertEqual(sr.parse_frontmatter("no fence\nmodel: haiku\n"), {})
        self.assertEqual(sr.parse_frontmatter("---\nmodel: haiku\n"), {})  # unclosed block

    # ------------------------------------------- safety and resilience

    def test_t12_no_canary_leaks(self):
        for fmt in ("text", "markdown", "json"):
            for extra in ([], ["--transcript", self.p["stream"], "--debug-file", self.p["debug"]]):
                proc = self.cli("--claude-dir", self.p["claude"], "--all", "--format", fmt, *extra)
                self.assertEqual(proc.returncode, 0)
                for canary in fx.CANARIES:
                    self.assertNotIn(canary, proc.stdout + proc.stderr, (fmt, extra, canary))

    def test_t13_read_only(self):
        fixture = os.path.join(self.home, "fixture")
        before_fixture, before_home = tree_hash(fixture), tree_hash(self.home)
        combos = [[], ["--all"], ["--last"], ["--last", "3"], ["--since", "2026-12-04"], ["--since", "7d"],
                  ["--skill", "model-probe"], ["--project", self.p["cwd"]], ["--fail-on-mismatch"],
                  ["--format", "markdown"], ["--format", "json"], ["--skills-dir", self.p["skills"]],
                  ["--transcript", self.p["stream"]], ["--debug-file", self.p["debug"]], ["--version"], ["--help"]]
        for extra in combos:
            self.cli("--claude-dir", self.p["claude"], *extra)
        self.cli("--all")  # default ~/.claude inside the fake HOME (absent)
        self.assertEqual(tree_hash(fixture), before_fixture)
        self.assertEqual(tree_hash(self.home), before_home)
        self.assertGreater(before_fixture[0], 20)
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(SCRIPT), "__pycache__")))

    def test_t14_malformed_and_schema_drift(self):
        tmp = tempfile.mkdtemp(dir=self.tmp)
        claude = os.path.join(tmp, "claude")
        folder = os.path.join(claude, "projects", "-work-app")
        os.makedirs(folder)
        open(os.path.join(folder, "empty.jsonl"), "w").close()
        s = fx.Session(self.p["cwd"], "d4000000-0000-4000-8000-000000000001")
        s.command("2026-12-06T15:00:01Z", "model-probe")
        s.skill_body("2026-12-06T15:00:01Z", "model-probe")
        path = s.write(folder)
        with open(path, "a") as handle:
            handle.write('{"type":"assistant","message":{"id":"x","mod\n')  # truncated mid-file
        s2 = fx.Session(self.p["cwd"], "ignored")
        s2.reply("2026-12-06T15:00:02Z", fx.HAIKU, "ok1", "low")
        with open(path, "a") as handle:
            handle.write(json.dumps(s2.records[0]) + "\n")
        proc = self.cli("--claude-dir", claude, "--format", "json")
        self.assertEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertEqual([(r["skill"], r["verdict"]) for r in data["runs"]], [("model-probe", "APPLIED")])
        self.assertTrue(any("not valid JSON" in w for w in data["warnings"]))
        self.assertTrue(any("empty.jsonl" in w and "no Claude Code records" in w for w in data["warnings"]),
                        data["warnings"])
        self.assertIn("not valid JSON", self.cli("--claude-dir", claude).stderr)

        odd = os.path.join(tmp, "odd.jsonl")
        with open(odd, "w") as handle:
            handle.write('{"event":"click","x":1}\n{"foo":[1,2]}\n')
        proc = self.cli("--claude-dir", claude, "--transcript", odd)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("unrecognized format", proc.stderr)
        empty_log = os.path.join(tmp, "empty.log")
        with open(empty_log, "w") as handle:
            handle.write("hello\n")
        self.assertEqual(self.cli("--debug-file", empty_log).returncode, 1)

        drift = os.path.join(tmp, "drift.jsonl")
        with open(drift, "w") as handle:
            handle.write(json.dumps({"type": "assistant", "message": {"id": "m", "content": []}}) + "\n")
        self.assertIn("no model field", self.cli("--transcript", drift).stderr)

        ghost = self.run_at("ghost-skill", "2026-12-06T10:00:02Z")
        self.assertEqual((ghost["verdict"], ghost["skill_file"]), ("SKILL NOT FOUND", None))
        builtin = self.run_at("update-config", "2026-12-06T19:00:01Z")
        self.assertEqual((builtin["verdict"], builtin["skill_file"]), ("BUILT-IN", None))
        text = self.cli("--claude-dir", self.p["claude"], "--all", "--skill", "update-config").stdout
        self.assertIn("skill file:  built into Claude Code", text)
        self.assertIn("declared:    none (built into Claude Code)", text)
        self.assertNotIn("update-config", self.cli("--claude-dir", self.p["claude"]).stdout)
        self.assertEqual(self.run_at("crlf-skill", "2026-12-06T12:00:01Z")["declared"],
                         {"model": "haiku", "model_from": None, "effort": "low", "context": None, "agent": None})
        s3 = fx.Session(self.p["cwd"], "d4000000-0000-4000-8000-000000000002")
        s3.command("2026-12-06T16:00:01Z", "no-frontmatter")
        s3.skill_body("2026-12-06T16:00:01Z", "no-frontmatter")
        s3.reply("2026-12-06T16:00:02Z", fx.SONNET, "nf")
        nf = self.json_runs("--transcript", s3.write(tmp), "--all")
        self.assertEqual([r["verdict"] for r in nf], ["NO PIN"])

        proc = self.cli("--claude-dir", os.path.join(tmp, "nope"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--claude-dir not found", proc.stderr)
        proc = self.cli()  # default ~/.claude does not exist in the fake HOME
        self.assertEqual(proc.returncode, 0)
        self.assertIn("no skill runs found", proc.stdout)

    def test_t15_formats_filters_and_exit_codes(self):
        proc = self.cli("--claude-dir", self.p["claude"], "--format", "json")
        data = json.loads(proc.stdout)
        self.assertEqual(sorted(data), ["hidden_unpinned", "runs", "summary", "tool", "version", "warnings"])
        self.assertEqual((data["tool"], data["version"], data["hidden_unpinned"]), ("skill-receipts", "1.0.1", 2))
        self.assertEqual(sorted(data["runs"][0]), sorted([
            "skill", "time", "source", "claude_code_version", "invoked_via", "forked", "agent", "skill_file",
            "declared", "turns", "served", "model_check", "effort_check", "workaround", "verdict"]))

        md = self.cli("--claude-dir", self.p["claude"], "--format", "markdown").stdout
        self.assertTrue(md.startswith("| Skill | Verdict | Invoked via |"))
        self.assertIn("`a1000000-0000-4000-8000-000000000002.jsonl`", md)  # session file name only
        self.assertNotIn("projects/", md)
        self.assertNotIn(self.home, md)

        def skills(*args):
            return [(r["skill"], r["time"]) for r in self.json_runs("--claude-dir", self.p["claude"], *args)]
        pinned = [(s, t) for s, t, v in fx.EXPECTED if v not in ("NO PIN", "BUILT-IN")]
        self.assertEqual(skills(), pinned)
        self.assertEqual(skills("--last"), pinned[-1:])
        self.assertEqual(skills("--last", "2"), pinned[-2:])
        self.assertEqual(skills("--since", "2026-12-05"), [x for x in pinned if x[1] >= "2026-12-05"])
        self.assertEqual(skills("--skill", "exact-pin"), [x for x in pinned if x[0] == "exact-pin"])
        self.assertEqual(len(skills("--all")), len(fx.EXPECTED))
        self.assertEqual(skills("--project", self.p["cwd"]), pinned)
        self.assertEqual(skills("--project", self.tmp + os.sep + "elsewhere"), [])

        tmp = tempfile.mkdtemp(dir=self.tmp)
        now = datetime.now(timezone.utc)
        for sid, age in (("e5000000-0000-4000-8000-000000000001", timedelta(hours=1)),
                         ("e5000000-0000-4000-8000-000000000002", timedelta(days=3))):
            ts = (now - age).strftime("%Y-%m-%dT%H:%M:%SZ")
            s = fx.Session(self.p["cwd"], sid)
            s.command(ts, "model-probe")
            s.skill_body(ts, "model-probe")
            s.reply(ts, fx.HAIKU, sid[-4:], "low")
            s.write(os.path.join(tmp, "claude", "projects", "-work-app"))
        recent = self.json_runs("--claude-dir", os.path.join(tmp, "claude"), "--since", "24h")
        self.assertEqual(len(recent), 1)
        self.assertEqual(len(self.json_runs("--claude-dir", os.path.join(tmp, "claude"), "--since", "7d")), 2)

        self.assertEqual(self.cli("--claude-dir", self.p["claude"], "--fail-on-mismatch").returncode, 2)
        self.assertEqual(self.cli("--claude-dir", self.p["claude"], "--fail-on-mismatch",
                                  "--skill", "crlf-skill").returncode, 0)
        self.assertEqual(self.cli("--claude-dir", self.p["claude"], "--fail-on-mismatch",
                                  "--skill", "quality-check", "--last").returncode, 2)  # PARTIAL
        for bad in (["--format", "xml"], ["--last", "0"], ["--since", "soon"], ["--nope"],
                    ["--transcript", os.path.join(self.tmp, "missing.jsonl")]):
            proc = self.cli("--claude-dir", self.p["claude"], "--fail-on-mismatch", *bad)
            self.assertEqual(proc.returncode, 1, bad)
            self.assertIn("error:", proc.stderr)
        version = self.cli("--version")
        self.assertEqual((version.returncode, version.stdout.strip()), (0, "skill-receipts 1.0.1"))


    # ------------------------------------------- review round regressions

    @staticmethod
    def write_jsonl(path, records):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            for rec in records:
                handle.write((rec if isinstance(rec, str) else json.dumps(rec, separators=(",", ":"))) + "\n")
        return path

    def test_r01_workflows_use_node24_actions_and_runners_with_python(self):
        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), ".github", "workflows")
        if not os.path.isdir(folder):
            self.skipTest("workflows live in the repository, not in the release zip")
        # Majors whose action.yml declares `using: node24` (checked 7 December 2026).
        node24 = {"actions/checkout": 7, "actions/setup-python": 7,
                  "actions/upload-artifact": 7, "actions/download-artifact": 8}
        seen = 0
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                text = handle.read()
            for m in re.finditer(r"uses:\s*(\S+)@(\S+)(?:\s*#\s*v(\d+)\S*)?", text):
                seen += 1
                self.assertRegex(m.group(2), r"^[0-9a-f]{40}$", m.group(0))
                self.assertIn(m.group(1), node24, m.group(0))
                self.assertGreaterEqual(int(m.group(3) or 0), node24[m.group(1)], m.group(0))
            for m in re.finditer(r"\{\s*os:\s*([\w.-]+),\s*python:\s*\"?([\w.]+)\"?\s*\}", text):
                if m.group(2) == "3.9":  # setup-python builds 3.9 for Ubuntu 22.04 and 24.04 only
                    self.assertIn(m.group(1), ("ubuntu-22.04", "ubuntu-24.04"), m.group(0))
        self.assertGreaterEqual(seen, 4)

    def test_r02_refused_skill_call_gives_no_receipt(self):
        tmp = tempfile.mkdtemp(dir=self.tmp)
        s = fx.Session(self.p["cwd"], "f2000000-0000-4000-8000-000000000001")
        s.prompt("2026-12-07T10:00:00Z", "check receipts")
        for n in (1, 2):  # mirrors Claude Code 2.1.337 refusing the Skill tool in -p mode
            s.skill_call("2026-12-07T10:00:0%dZ" % n, fx.SONNET, "r02call%d" % n, "toolu_r02_%d" % n, "model-probe")
            s.tool_result("2026-12-07T10:00:0%dZ" % n, "toolu_r02_%d" % n, "Error: Execute skill: model-probe")
            s.records[-1]["message"]["content"][0].update(is_error=True, content="Execute skill: model-probe")
        s.reply("2026-12-07T10:00:05Z", fx.SONNET, "r02after")
        proc = self.cli("--claude-dir", self.p["claude"], "--transcript", s.write(tmp), "--all",
                        "--format", "json", "--fail-on-mismatch")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)["runs"]), (0, []))

    def test_r03_helper_subagent_in_non_fork_skill_not_counted(self):
        tmp = tempfile.mkdtemp(dir=self.tmp)
        sid = "f3000000-0000-4000-8000-000000000001"
        s = fx.Session(self.p["cwd"], sid)
        s.command("2026-12-07T11:00:00Z", "model-probe", prompt_id="pq")
        s.skill_body("2026-12-07T11:00:00Z", "model-probe", prompt_id="pq")
        s.reply("2026-12-07T11:00:01Z", fx.HAIKU, "r03a", "low", skill="model-probe",
                tools=[("toolu_r03", "Agent", {"subagent_type": "Explore", "prompt": "look"})])
        s.tool_result("2026-12-07T11:00:04Z", "toolu_r03", {"status": "completed", "agentId": "r03helper"},
                      prompt_id="pq")
        s.reply("2026-12-07T11:00:05Z", fx.HAIKU, "r03b", "low", skill="model-probe")
        path = s.write(tmp)
        fx.subagent(os.path.join(tmp, sid, "subagents"), "r03helper", "Explore", fx.SONNET, None,
                    "model-probe", "pq", "2026-12-07T11:00:02Z")
        runs = self.json_runs("--claude-dir", self.p["claude"], "--transcript", path)
        self.assertEqual([(r["verdict"], r["forked"], r["served"]) for r in runs],
                         [("APPLIED", False, {fx.HAIKU: 2})])

    def test_r04_default_scan_reports_schema_drift(self):
        def scan(records, name):
            claude = os.path.join(tempfile.mkdtemp(dir=self.tmp), "claude")
            self.write_jsonl(os.path.join(claude, "projects", "-work-app", name), records)
            data = json.loads(self.cli("--claude-dir", claude, "--all", "--format", "json").stdout)
            return data, self.cli("--claude-dir", claude, "--fail-on-mismatch")
        call = {"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": "model-probe"}}
        renamed = [{"type": "human", "cwd": self.p["cwd"], "message": {"content": "go"}},
                   {"type": "ai", "message": {"id": "m1", "model": fx.SONNET, "content": [call]}}]
        data, strict = scan(renamed, "renamed.jsonl")
        self.assertEqual(data["runs"], [])
        self.assertTrue(any("renamed.jsonl" in w and "format" in w for w in data["warnings"]), data["warnings"])
        self.assertEqual(strict.returncode, 1)
        self.assertIn("could not read", strict.stderr)
        no_model = [{"type": "user", "cwd": self.p["cwd"], "timestamp": "2026-12-07T12:00:00Z",
                     "message": {"content": "go"}},
                    {"type": "assistant", "timestamp": "2026-12-07T12:00:01Z",
                     "message": {"id": "m1", "model": fx.SONNET, "content": [call]}},
                    {"type": "user", "timestamp": "2026-12-07T12:00:02Z",
                     "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
                    {"type": "assistant", "timestamp": "2026-12-07T12:00:03Z", "servedModel": fx.SONNET,
                     "message": {"id": "m2", "content": []}}]
        data, strict = scan(no_model, "nomodel.jsonl")
        self.assertTrue(any("no model field" in w for w in data["warnings"]), data["warnings"])
        self.assertEqual(strict.returncode, 1)
        data, strict = scan([], "empty.jsonl")
        self.assertTrue(any("empty.jsonl" in w for w in data["warnings"]), data["warnings"])
        self.assertEqual(strict.returncode, 0)  # an empty file is not evidence of a format change

    def test_r05_encoded_project_folder_is_shortened(self):
        home = os.path.join(self.tmp, "home-secret-user")
        encoded = re.sub(r"[^A-Za-z0-9]", "-", home)
        sid = "f5000000-0000-4000-8000-000000000001"
        s = fx.Session(self.p["cwd"], sid)
        s.command("2026-12-07T13:00:00Z", "model-probe")
        s.skill_body("2026-12-07T13:00:00Z", "model-probe")
        s.reply("2026-12-07T13:00:01Z", fx.SONNET, "r05", "low")
        path = s.write(os.path.join(home, ".claude", "projects", encoded + "-client-acme"))
        with open(path, "a") as handle:
            handle.write('{"type":"assistant","mess\n')  # a warning that names the file
        for fmt in ("text", "markdown", "json"):
            proc = self.cli("--format", fmt, home=home)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn(encoded, proc.stdout + proc.stderr, fmt)
            self.assertNotIn(home, proc.stdout + proc.stderr, fmt)
            self.assertIn(sid + ".jsonl", proc.stdout, fmt)
        self.assertIn("~/.claude/projects/~-client-acme/%s.jsonl" % sid, self.cli(home=home).stdout)
        self.assertNotIn("client-acme", self.cli("--format", "markdown", home=home).stdout)

    def test_r06_undated_id_pin_accepts_its_dated_snapshot(self):
        import skill_receipts as sr
        self.assertTrue(sr.model_matches("claude-haiku-4-5", fx.HAIKU))
        self.assertTrue(sr.model_matches("claude-haiku-4-5", fx.HAIKU_OLD))
        self.assertTrue(sr.model_matches("claude-haiku-4-5", "claude-haiku-4-5"))
        self.assertFalse(sr.model_matches(fx.HAIKU, fx.HAIKU_OLD))  # a dated pin wants that snapshot
        self.assertFalse(sr.model_matches("claude-haiku-4", fx.HAIKU))
        self.assertFalse(sr.model_matches("claude-haiku-4-5", "claude-haiku-4-5-2025100"))
        self.assertFalse(sr.model_matches("claude-haiku-4-5", "claude-haiku-4-5-latest"))
        tmp = tempfile.mkdtemp(dir=self.tmp)
        fx.write(os.path.join(tmp, "skills", "undated-pin", "SKILL.md"),
                 "---\nname: undated-pin\nmodel: claude-haiku-4-5\n---\nBody.\n")
        s = fx.Session(self.p["cwd"], "f6000000-0000-4000-8000-000000000001")
        s.command("2026-12-07T14:00:00Z", "undated-pin")
        s.skill_body("2026-12-07T14:00:00Z", "undated-pin")
        s.reply("2026-12-07T14:00:01Z", fx.HAIKU, "r06")
        runs = self.json_runs("--claude-dir", self.p["claude"], "--skills-dir", os.path.join(tmp, "skills"),
                              "--transcript", s.write(tmp))
        self.assertEqual([r["verdict"] for r in runs], ["APPLIED"])

    def test_r07_odd_field_types_never_crash(self):
        tmp = tempfile.mkdtemp(dir=self.tmp)
        cases = {
            "list-tool-use-id": [{"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": ["x"]}]}}],
            "string-skill-input": [{"type": "assistant", "message": {"id": "m", "model": fx.HAIKU, "content": [
                {"type": "tool_use", "id": "t", "name": "Skill", "input": "model-probe"}]}}],
            "dict-message-id": [{"type": "user", "cwd": self.p["cwd"], "message": {"content": "/model-probe"}},
                                {"type": "assistant", "message": {"id": {"id": "w"}, "model": fx.HAIKU}}],
        }
        for name, records in cases.items():
            proc = self.cli("--claude-dir", self.p["claude"], "--transcript",
                            self.write_jsonl(os.path.join(tmp, name + ".jsonl"), records), "--all")
            self.assertEqual(proc.returncode, 0, (name, proc.stderr))
        # Every field of a small session, swapped for every JSON type, in-process.
        import skill_receipts as sr
        sid = "f7000000-0000-4000-8000-000000000001"
        s = fx.Session(self.p["cwd"], sid)
        s.command("2026-12-07T15:00:00Z", "fork-probe", prompt_id="pf")
        s.skill_body("2026-12-07T15:00:00Z", "fork-probe", prompt_id="pf")
        s.skill_call("2026-12-07T15:00:01Z", fx.SONNET, "r07call", "toolu_r07", "fork-probe", "low")
        s.tool_result("2026-12-07T15:00:02Z", "toolu_r07", {"status": "forked", "agentId": "r07a"}, prompt_id="pf")
        s.reply("2026-12-07T15:00:03Z", fx.SONNET, "r07b", "low")
        s.records.append({"type": "assistant", "parent_tool_use_id": "toolu_r07",
                          "message": {"id": "r07s", "model": fx.HAIKU, "content": []}})
        base = s.records
        odd = (None, 7, 1.5, True, [], ["x"], {}, {"k": "v"}, "z")
        index = sr.SkillIndex(self.p["claude"], [])
        path = os.path.join(tmp, sid + ".jsonl")
        fx.subagent(os.path.join(tmp, sid, "subagents"), "r07a", "probe-agent", fx.HAIKU, "low",
                    "fork-probe", "pf", "2026-12-07T15:00:02Z")

        def spots(rec):
            yield rec
            msg = rec.get("message")
            if isinstance(msg, dict):
                yield msg
                for block in msg.get("content") if isinstance(msg.get("content"), list) else []:
                    yield block
            if isinstance(rec.get("toolUseResult"), dict):
                yield rec["toolUseResult"]
        tried = 0
        for i in range(len(base)):
            for target_index, target in enumerate(spots(base[i])):
                for key in list(target):
                    for value in odd:
                        records = json.loads(json.dumps(base))
                        dest = list(spots(records[i]))[target_index]
                        dest[key] = value
                        self.write_jsonl(path, records)
                        warnings = []
                        runs, _, _ = sr.parse_transcript(path, warnings, index)
                        for run in runs:
                            receipt = sr.evaluate(run, index)
                            sr.render_text([receipt], 0, "x")
                            sr.render_markdown([receipt], 0)
                            sr.render_json([receipt], 0, warnings)
                        tried += 1
        self.assertGreater(tried, 900, tried)

    def test_r08_since_keeps_untimed_headless_runs(self):
        tmp = tempfile.mkdtemp(dir=self.tmp)
        stream = self.write_jsonl(os.path.join(tmp, "untimed.jsonl"), [
            {"type": "system", "subtype": "init", "cwd": self.p["cwd"], "session_id": "no-such-session",
             "claude_code_version": fx.VERSION},
            {"type": "assistant", "parent_tool_use_id": None, "message": {"id": "a", "model": fx.SONNET, "content": [
                {"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": "model-probe"}}]}},
            {"type": "user", "parent_tool_use_id": None, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "x"}]}},
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"id": "b", "model": fx.SONNET, "content": []}}])
        proc = self.cli("--claude-dir", self.p["claude"], "--transcript", stream, "--since", "7d", "--format", "json")
        data = json.loads(proc.stdout)
        self.assertEqual([(r["skill"], r["time"], r["verdict"]) for r in data["runs"]],
                         [("model-probe", None, "NOT APPLIED")])
        self.assertTrue(any("no timestamp" in w for w in data["warnings"]), data["warnings"])

    def test_r09_plugin_with_several_cached_versions_uses_newest(self):
        claude = os.path.join(tempfile.mkdtemp(dir=self.tmp), "claude")
        cache = os.path.join(claude, "plugins", "cache", "market")
        # (older, newer, newer folder time?): version numbers win over folder times; times decide otherwise.
        versions = {"vplug": ("1.2.0", "1.3.0", False), "splug": ("1.9.0", "1.10.0", False),
                    "hplug": ("abc111", "def222", True)}
        for plugin, (old, new, new_is_later) in versions.items():
            for version, model in ((old, "sonnet"), (new, "haiku")):
                fx.write(os.path.join(cache, plugin, version, "skills", "probe", "SKILL.md"),
                         "---\nname: probe\nmodel: %s\n---\nBody.\n" % model)
            early, late = (1700000000, 1700000000), (1800000000, 1800000000)
            os.utime(os.path.join(cache, plugin, old), early if new_is_later else late)
            os.utime(os.path.join(cache, plugin, new), late if new_is_later else early)
        for n, plugin in enumerate(sorted(versions)):
            s = fx.Session(self.p["cwd"], "f9000000-0000-4000-8000-00000000000%d" % n)
            s.prompt("2026-12-07T16:0%d:00Z" % n, "go")
            s.skill_call("2026-12-07T16:0%d:01Z" % n, fx.HAIKU, "r09call%d" % n, "toolu_r09", plugin + ":probe")
            s.tool_result("2026-12-07T16:0%d:02Z" % n, "toolu_r09", {"success": True, "commandName": "probe"})
            s.reply("2026-12-07T16:0%d:03Z" % n, fx.HAIKU, "r09r%d" % n)
            s.write(os.path.join(claude, "projects", "-work-app"))
        runs = self.json_runs("--claude-dir", claude)
        self.assertEqual(sorted((r["skill"], r["verdict"], r["skill_file"].split(os.sep)[-4]) for r in runs),
                         [("hplug:probe", "APPLIED", "def222"), ("splug:probe", "APPLIED", "1.10.0"),
                          ("vplug:probe", "APPLIED", "1.3.0")])

    def test_r10_readme_install_notes(self):
        with open(os.path.join(os.path.dirname(HERE), "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        self.assertFalse("macOS ships" in readme)
        self.assertTrue("Command Line Tools" in readme)
        self.assertTrue("curl -fLO" in readme)
        for flags in re.findall(r"curl (-[A-Za-z]+)", readme):
            if "O" in flags:
                self.assertEqual(flags, "-fLO")
        self.assertTrue(re.search(r"Linux[^\n]*`unzip`", readme))
        self.assertTrue(re.search(r"`--since[^`]*`[^\n]*UTC", readme))


if __name__ == "__main__":
    unittest.main()
