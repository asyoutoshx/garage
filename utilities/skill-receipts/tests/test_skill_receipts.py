"""Synthetic fixture tests for Skill Receipts (cases T01-T15 of TEST-PLAN.md).

Run from anywhere:  python3 -B -m unittest discover -s utilities/skill-receipts/tests -v
Every run builds its fixtures in a new temp folder; nothing outside it is touched.
"""
import sys

sys.dont_write_bytecode = True

import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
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
        self.assertFalse(sr.model_matches("claude-haiku-4-5", fx.HAIKU))  # exact IDs never match by prefix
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
        self.assertEqual((data["tool"], data["version"], data["hidden_unpinned"]), ("skill-receipts", "1.0.0", 1))
        self.assertEqual(sorted(data["runs"][0]), sorted([
            "skill", "time", "source", "claude_code_version", "invoked_via", "forked", "agent", "skill_file",
            "declared", "turns", "served", "model_check", "effort_check", "workaround", "verdict"]))

        md = self.cli("--claude-dir", self.p["claude"], "--format", "markdown").stdout
        self.assertTrue(md.startswith("| Skill | Verdict | Invoked via |"))
        self.assertIn("`~/fixture/claude/projects/-work-app/", md)
        self.assertNotIn(self.home, md)

        def skills(*args):
            return [(r["skill"], r["time"]) for r in self.json_runs("--claude-dir", self.p["claude"], *args)]
        pinned = [(s, t) for s, t, v in fx.EXPECTED if v != "NO PIN"]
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
        self.assertEqual((version.returncode, version.stdout.strip()), (0, "skill-receipts 1.0.0"))


if __name__ == "__main__":
    unittest.main()
