"""Automated test suite for Skill Receipts (Cases T01-T15).

Pure Python stdlib unittest suite (Python >=3.9). Exercises the CLI strictly
via subprocess against isolated temporary fixture directories. Never touches
real user directories or ~/.claude.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "skill_receipts.py"

REQUIRED_TOP_LEVEL_KEYS = {
    "tool",
    "version",
    "summary",
    "warnings",
    "receipts",
}

REQUIRED_SUMMARY_KEYS = {
    "total",
    "applied",
    "not_applied",
    "partial",
    "no_pin",
    "skill_not_found",
    "no_turns",
}

REQUIRED_RECEIPT_KEYS = {
    "skill",
    "timestamp",
    "source",
    "session_model",
    "claude_version",
    "declared_model",
    "declared_effort",
    "served_models",
    "matched_turns",
    "total_turns",
    "model_verdict",
    "effort_verdict",
    "served_efforts",
    "workaround",
    "transcript",
}


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _write_text(path: Path, content: str, newline: Optional[str] = "\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline=newline) as handle:
        handle.write(content)
    return path


def _write_jsonl(path: Path, records: Sequence[Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: List[str] = []
    for record in records:
        if isinstance(record, str):
            lines.append(record)
        else:
            lines.append(json.dumps(record, separators=(",", ":")))
    body = ("\n".join(lines) + "\n") if lines else ""
    path.write_text(body, encoding="utf-8")
    return path


def _write_skill(
    root: Path,
    rel_dir: str,
    *,
    name: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    context: Optional[str] = None,
    agent: Optional[str] = None,
    raw_content: Optional[str] = None,
    crlf: bool = False,
) -> Path:
    skill_path = root / rel_dir / "SKILL.md"
    if raw_content is not None:
        return _write_text(skill_path, raw_content, newline="" if crlf else "\n")

    lines = ["---"]
    if name is not None:
        lines.append(f"name: {name}")
    if model is not None:
        lines.append(f"model: {model}")
    if effort is not None:
        lines.append(f"effort: {effort}")
    if context is not None:
        lines.append(f"context: {context}")
    if agent is not None:
        lines.append(f"agent: {agent}")
    lines.extend(["---", "", "# Fixture Skill", "Synthetic instructions."])
    sep = "\r\n" if crlf else "\n"
    return _write_text(skill_path, sep.join(lines) + sep, newline="")


def _user_text(
    *,
    uuid: str,
    session_id: str,
    timestamp: str,
    text: str,
    cwd: str = "/tmp/demo-project",
    version: str = "2.1.287",
    is_sidechain: bool = False,
    agent_id: Optional[str] = None,
) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "type": "user",
        "uuid": uuid,
        "parentUuid": None,
        "sessionId": session_id,
        "timestamp": timestamp,
        "cwd": cwd,
        "version": version,
        "isSidechain": is_sidechain,
        "message": {
            "role": "user",
            "content": text,
        },
    }
    if agent_id is not None:
        record["agentId"] = agent_id
    return record


def _slash_command(
    *,
    uuid: str,
    session_id: str,
    timestamp: str,
    skill_name: str,
    args: str = "",
    cwd: str = "/tmp/demo-project",
    version: str = "2.1.287",
) -> Dict[str, Any]:
    content = (
        f"<command-message>{skill_name}</command-message>\n"
        f"<command-name>/{skill_name}</command-name>\n"
        f"<command-args>{args}</command-args>"
    )
    return _user_text(
        uuid=uuid,
        session_id=session_id,
        timestamp=timestamp,
        text=content,
        cwd=cwd,
        version=version,
    )


def _assistant_turn(
    *,
    uuid: str,
    msg_id: str,
    session_id: str,
    timestamp: str,
    model: str,
    content: Any = "Done.",
    cwd: str = "/tmp/demo-project",
    version: str = "2.1.287",
    effort: Optional[str] = None,
    is_sidechain: bool = False,
    agent_id: Optional[str] = None,
) -> Dict[str, Any]:
    if isinstance(content, str):
        blocks: Any = [{"type": "text", "text": content}]
    else:
        blocks = content
    message: Dict[str, Any] = {
        "id": msg_id,
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": blocks,
    }
    record: Dict[str, Any] = {
        "type": "assistant",
        "uuid": uuid,
        "parentUuid": None,
        "sessionId": session_id,
        "timestamp": timestamp,
        "cwd": cwd,
        "version": version,
        "isSidechain": is_sidechain,
        "message": message,
    }
    if effort is not None:
        record["effort"] = effort
        message["effort"] = effort
    if agent_id is not None:
        record["agentId"] = agent_id
    return record


def _tool_use_turn(
    *,
    uuid: str,
    msg_id: str,
    session_id: str,
    timestamp: str,
    model: str,
    tool_id: str,
    tool_name: str,
    tool_input: Dict[str, Any],
    cwd: str = "/tmp/demo-project",
    version: str = "2.1.287",
    effort: Optional[str] = None,
) -> Dict[str, Any]:
    return _assistant_turn(
        uuid=uuid,
        msg_id=msg_id,
        session_id=session_id,
        timestamp=timestamp,
        model=model,
        content=[
            {
                "type": "tool_use",
                "id": tool_id,
                "name": tool_name,
                "input": tool_input,
            }
        ],
        cwd=cwd,
        version=version,
        effort=effort,
    )


def _tool_result_record(
    *,
    uuid: str,
    session_id: str,
    timestamp: str,
    tool_use_id: str,
    content: str = "ok",
    cwd: str = "/tmp/demo-project",
    version: str = "2.1.287",
    tool_use_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "type": "user",
        "uuid": uuid,
        "parentUuid": None,
        "sessionId": session_id,
        "timestamp": timestamp,
        "cwd": cwd,
        "version": version,
        "isSidechain": False,
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "content": content,
                }
            ],
        },
    }
    if tool_use_result is not None:
        record["toolUseResult"] = tool_use_result
    return record


def _served_model_names(served_models: Any) -> List[str]:
    if isinstance(served_models, dict):
        return list(served_models.keys())
    if isinstance(served_models, list):
        names: List[str] = []
        for item in served_models:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict) and "model" in item:
                names.append(str(item["model"]))
        return names
    return []


def _served_model_count(served_models: Any, model_id: str) -> Optional[int]:
    if isinstance(served_models, dict):
        val = served_models.get(model_id)
        return int(val) if val is not None else None
    return None


def _snapshot_tree(root: Path) -> List[Tuple[str, str, Optional[str]]]:
    """Return deterministic (relpath, kind, sha256) snapshot for read-only verification."""
    snapshot: List[Tuple[str, str, Optional[str]]] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_dir():
            snapshot.append((rel, "dir", None))
        else:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            snapshot.append((rel, "file", digest))
    return snapshot


class SkillReceiptsTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.claude_dir = self.root / ".claude"
        self.skills_dir = self.claude_dir / "skills"
        self.projects_dir = self.claude_dir / "projects"
        self.claude_dir.mkdir(parents=True, exist_ok=True)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.projects_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(
        self,
        args: Sequence[str],
        *,
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["HOME"] = str(self.root)
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def run_json(
        self,
        args: Sequence[str],
        *,
        expected_code: int = 0,
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> Tuple[Dict[str, Any], subprocess.CompletedProcess]:
        proc = self.run_cli(
            [*args, "--format", "json"],
            env_overrides=env_overrides,
        )
        self.assertEqual(
            proc.returncode,
            expected_code,
            f"Unexpected exit code {proc.returncode} (expected {expected_code}).\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertNotIn("Traceback", proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIsInstance(data, dict)
        self.assertEqual(data.get("tool"), "skill-receipts")
        self.assertTrue(REQUIRED_TOP_LEVEL_KEYS.issubset(data.keys()))
        self.assertTrue(REQUIRED_SUMMARY_KEYS.issubset(data["summary"].keys()))
        for receipt in data["receipts"]:
            self.assertTrue(
                REQUIRED_RECEIPT_KEYS.issubset(receipt.keys()),
                f"Receipt missing keys: {REQUIRED_RECEIPT_KEYS - set(receipt.keys())}",
            )
        return data, proc


class TestSkillReceipts(SkillReceiptsTestBase):
    # ------------------------------------------------------------------
    # T01 — Slash-command applied (short alias)
    # ------------------------------------------------------------------
    def test_t01_slash_command_applied_alias(self) -> None:
        _write_skill(self.skills_dir, "model-probe", name="model-probe", model="haiku")
        base = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
        records = [
            _slash_command(
                uuid="u1",
                session_id="sess-t01",
                timestamp=_iso_utc(base),
                skill_name="model-probe",
            ),
            _assistant_turn(
                uuid="a1",
                msg_id="msg-t01-1",
                session_id="sess-t01",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                model="claude-haiku-4-5-20251001",
                content="Step 1 complete.",
            ),
            _assistant_turn(
                uuid="a2",
                msg_id="msg-t01-2",
                session_id="sess-t01",
                timestamp=_iso_utc(base + timedelta(seconds=4)),
                model="claude-haiku-4-5-20251001",
                content="Step 2 complete.",
            ),
        ]
        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t01.jsonl", records)

        data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(data["summary"]["total"], 1)
        self.assertEqual(data["summary"]["applied"], 1)
        self.assertEqual(len(data["receipts"]), 1)

        receipt = data["receipts"][0]
        self.assertEqual(receipt["skill"], "model-probe")
        self.assertIn("slash", str(receipt["source"]).lower())
        self.assertEqual(receipt["declared_model"], "haiku")
        self.assertEqual(receipt["model_verdict"], "APPLIED")
        self.assertEqual(receipt["matched_turns"], 2)
        self.assertEqual(receipt["total_turns"], 2)
        self.assertIn("claude-haiku-4-5-20251001", _served_model_names(receipt["served_models"]))

    # ------------------------------------------------------------------
    # T02 — Skill-tool silently ignored (cost-burn scenario)
    # ------------------------------------------------------------------
    def test_t02_skill_tool_silently_ignored_cost_burn(self) -> None:
        _write_skill(
            self.skills_dir,
            "model-probe",
            name="model-probe",
            model="haiku",
            effort="low",
        )
        base = datetime(2026, 12, 6, 12, 10, 0, tzinfo=timezone.utc)
        records: List[Dict[str, Any]] = [
            _user_text(
                uuid="u0",
                session_id="sess-t02",
                timestamp=_iso_utc(base),
                text="Run the model probe.",
            ),
            _tool_use_turn(
                uuid="a0",
                msg_id="msg-t02-invoke",
                session_id="sess-t02",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-sonnet-5-5",
                tool_id="toolu_skill_t02",
                tool_name="Skill",
                tool_input={"skill": "model-probe"},
            ),
            _tool_result_record(
                uuid="u1",
                session_id="sess-t02",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                tool_use_id="toolu_skill_t02",
                content="Loaded skill: model-probe",
            ),
        ]
        for idx in range(30):
            ts = base + timedelta(seconds=3 + idx * 2)
            if idx < 29:
                records.append(
                    _tool_use_turn(
                        uuid=f"a-{idx}",
                        msg_id=f"msg-t02-{idx}",
                        session_id="sess-t02",
                        timestamp=_iso_utc(ts),
                        model="claude-sonnet-5-5",
                        tool_id=f"toolu_work_{idx}",
                        tool_name="Read",
                        tool_input={"file_path": f"/tmp/demo-project/file_{idx}.py"},
                    )
                )
                records.append(
                    _tool_result_record(
                        uuid=f"ur-{idx}",
                        session_id="sess-t02",
                        timestamp=_iso_utc(ts + timedelta(seconds=1)),
                        tool_use_id=f"toolu_work_{idx}",
                        content="file content",
                    )
                )
            else:
                records.append(
                    _assistant_turn(
                        uuid=f"a-{idx}",
                        msg_id=f"msg-t02-{idx}",
                        session_id="sess-t02",
                        timestamp=_iso_utc(ts),
                        model="claude-sonnet-5-5",
                        content="All 30 steps finished.",
                    )
                )

        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t02.jsonl", records)

        data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(data["summary"]["not_applied"], 1)
        self.assertEqual(len(data["receipts"]), 1)

        receipt = data["receipts"][0]
        self.assertEqual(receipt["skill"], "model-probe")
        self.assertEqual(receipt["declared_model"], "haiku")
        self.assertEqual(receipt["declared_effort"], "low")
        self.assertEqual(receipt["model_verdict"], "NOT APPLIED")
        self.assertEqual(receipt["effort_verdict"], "CANNOT VERIFY")
        self.assertEqual(receipt["matched_turns"], 0)
        self.assertEqual(receipt["total_turns"], 30)
        self.assertIn("claude-sonnet-5-5", _served_model_names(receipt["served_models"]))
        workaround = str(receipt["workaround"] or "")
        self.assertTrue(workaround.strip(), "Expected workaround hint for Skill-tool NOT APPLIED")
        self.assertTrue(
            "fork" in workaround.lower() or "/model-probe" in workaround or "/skill" in workaround.lower(),
            f"Workaround hint did not mention fork or slash invocation: {workaround!r}",
        )

        text_proc = self.run_cli(["--claude-dir", str(self.claude_dir), "--format", "text"])
        self.assertEqual(text_proc.returncode, 0)
        self.assertIn("NOT APPLIED", text_proc.stdout)
        self.assertTrue(
            "fork" in text_proc.stdout.lower() or "/model-probe" in text_proc.stdout,
            f"Expected workaround hint in text output:\n{text_proc.stdout}",
        )

    # ------------------------------------------------------------------
    # T03 — Quality-drop mismatch
    # ------------------------------------------------------------------
    def test_t03_quality_drop_mismatch(self) -> None:
        _write_skill(self.skills_dir, "security-review", name="security-review", model="opus")
        base = datetime(2026, 12, 6, 12, 20, 0, tzinfo=timezone.utc)
        records: List[Dict[str, Any]] = [
            _user_text(
                uuid="u0",
                session_id="sess-t03",
                timestamp=_iso_utc(base),
                text="Check auth middleware.",
            ),
            _assistant_turn(
                uuid="a0",
                msg_id="msg-t03-pre",
                session_id="sess-t03",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-sonnet-5-5",
                content="Let me run the security-review skill.",
            ),
            _tool_use_turn(
                uuid="a1",
                msg_id="msg-t03-invoke",
                session_id="sess-t03",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                model="claude-sonnet-5-5",
                tool_id="toolu_skill_t03",
                tool_name="Skill",
                tool_input={"skill": "security-review"},
            ),
            _tool_result_record(
                uuid="u1",
                session_id="sess-t03",
                timestamp=_iso_utc(base + timedelta(seconds=3)),
                tool_use_id="toolu_skill_t03",
                content="Loaded skill: security-review",
            ),
        ]
        for idx in range(4):
            records.append(
                _assistant_turn(
                    uuid=f"a-skill-{idx}",
                    msg_id=f"msg-t03-s-{idx}",
                    session_id="sess-t03",
                    timestamp=_iso_utc(base + timedelta(seconds=4 + idx)),
                    model="claude-sonnet-5-5",
                    content=f"Review pass {idx + 1}.",
                )
            )

        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t03.jsonl", records)

        data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(len(data["receipts"]), 1)
        receipt = data["receipts"][0]
        self.assertEqual(receipt["skill"], "security-review")
        self.assertEqual(receipt["declared_model"], "opus")
        self.assertEqual(receipt["model_verdict"], "NOT APPLIED")
        self.assertEqual(receipt["matched_turns"], 0)
        self.assertEqual(receipt["total_turns"], 4)
        self.assertIn("claude-sonnet-5-5", _served_model_names(receipt["served_models"]))

    # ------------------------------------------------------------------
    # T04 — Partial match with exact breakdown
    # ------------------------------------------------------------------
    def test_t04_partial_match_breakdown(self) -> None:
        _write_skill(self.skills_dir, "migration-audit", name="migration-audit", model="opus")
        base = datetime(2026, 12, 6, 12, 30, 0, tzinfo=timezone.utc)
        served_sequence = [
            "claude-opus-4-6",
            "claude-opus-4-6",
            "claude-sonnet-5-5",
            "claude-sonnet-5-5",
            "claude-sonnet-5-5",
        ]
        records: List[Dict[str, Any]] = [
            _slash_command(
                uuid="u0",
                session_id="sess-t04",
                timestamp=_iso_utc(base),
                skill_name="migration-audit",
            ),
        ]
        for idx, model_id in enumerate(served_sequence):
            records.append(
                _assistant_turn(
                    uuid=f"a-{idx}",
                    msg_id=f"msg-t04-{idx}",
                    session_id="sess-t04",
                    timestamp=_iso_utc(base + timedelta(seconds=2 + idx)),
                    model=model_id,
                    content=f"Audit chunk {idx + 1}.",
                )
            )

        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t04.jsonl", records)

        data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(data["summary"]["partial"], 1)
        self.assertEqual(len(data["receipts"]), 1)

        receipt = data["receipts"][0]
        self.assertEqual(receipt["skill"], "migration-audit")
        self.assertEqual(receipt["model_verdict"], "PARTIAL")
        self.assertEqual(receipt["matched_turns"], 2)
        self.assertEqual(receipt["total_turns"], 5)
        served_names = _served_model_names(receipt["served_models"])
        self.assertIn("claude-opus-4-6", served_names)
        self.assertIn("claude-sonnet-5-5", served_names)
        opus_count = _served_model_count(receipt["served_models"], "claude-opus-4-6")
        sonnet_count = _served_model_count(receipt["served_models"], "claude-sonnet-5-5")
        if opus_count is not None:
            self.assertEqual(opus_count, 2)
        if sonnet_count is not None:
            self.assertEqual(sonnet_count, 3)

    # ------------------------------------------------------------------
    # T05 — Exact dated model ID vs family alias
    # ------------------------------------------------------------------
    def test_t05_exact_dated_model_id_matching(self) -> None:
        _write_skill(
            self.skills_dir,
            "exact-pin",
            name="exact-pin",
            model="claude-haiku-4-5-20251001",
        )
        base = datetime(2026, 12, 6, 12, 40, 0, tzinfo=timezone.utc)

        exact_ok = [
            _slash_command(
                uuid="u1",
                session_id="sess-t05-ok",
                timestamp=_iso_utc(base),
                skill_name="exact-pin",
            ),
            _assistant_turn(
                uuid="a1",
                msg_id="msg-t05-ok-1",
                session_id="sess-t05-ok",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-haiku-4-5-20251001",
            ),
            _assistant_turn(
                uuid="a2",
                msg_id="msg-t05-ok-2",
                session_id="sess-t05-ok",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                model="claude-haiku-4-5-20251001",
            ),
        ]
        wrong_date = [
            _slash_command(
                uuid="u2",
                session_id="sess-t05-bad",
                timestamp=_iso_utc(base + timedelta(minutes=1)),
                skill_name="exact-pin",
            ),
            _assistant_turn(
                uuid="a3",
                msg_id="msg-t05-bad-1",
                session_id="sess-t05-bad",
                timestamp=_iso_utc(base + timedelta(minutes=1, seconds=1)),
                model="claude-haiku-4-5-20250801",
            ),
            _assistant_turn(
                uuid="a4",
                msg_id="msg-t05-bad-2",
                session_id="sess-t05-bad",
                timestamp=_iso_utc(base + timedelta(minutes=1, seconds=2)),
                model="claude-haiku-4-5-20250801",
            ),
        ]
        ok_path = _write_jsonl(self.root / "t05_exact_ok.jsonl", exact_ok)
        bad_path = _write_jsonl(self.root / "t05_wrong_date.jsonl", wrong_date)

        ok_data, _ = self.run_json(
            ["--transcript", str(ok_path), "--skills-dir", str(self.skills_dir)]
        )
        self.assertEqual(len(ok_data["receipts"]), 1)
        self.assertEqual(ok_data["receipts"][0]["model_verdict"], "APPLIED")
        self.assertEqual(ok_data["receipts"][0]["matched_turns"], 2)

        bad_data, _ = self.run_json(
            ["--transcript", str(bad_path), "--skills-dir", str(self.skills_dir)]
        )
        self.assertEqual(len(bad_data["receipts"]), 1)
        self.assertEqual(bad_data["receipts"][0]["model_verdict"], "NOT APPLIED")
        self.assertEqual(bad_data["receipts"][0]["matched_turns"], 0)
        self.assertEqual(bad_data["receipts"][0]["total_turns"], 2)

    # ------------------------------------------------------------------
    # T06 — Multi-step tool_result continuity
    # ------------------------------------------------------------------
    def test_t06_multistep_tool_result_continuity(self) -> None:
        _write_skill(self.skills_dir, "repo-scan", name="repo-scan", model="haiku")
        base = datetime(2026, 12, 6, 12, 50, 0, tzinfo=timezone.utc)
        records = [
            _slash_command(
                uuid="u0",
                session_id="sess-t06",
                timestamp=_iso_utc(base),
                skill_name="repo-scan",
            ),
            _tool_use_turn(
                uuid="a1",
                msg_id="msg-t06-1",
                session_id="sess-t06",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-haiku-4-5-20251001",
                tool_id="toolu_read",
                tool_name="Read",
                tool_input={"file_path": "/tmp/demo-project/app.py"},
            ),
            _tool_result_record(
                uuid="u1",
                session_id="sess-t06",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                tool_use_id="toolu_read",
                content="def main(): pass",
            ),
            _tool_use_turn(
                uuid="a2",
                msg_id="msg-t06-2",
                session_id="sess-t06",
                timestamp=_iso_utc(base + timedelta(seconds=3)),
                model="claude-haiku-4-5-20251001",
                tool_id="toolu_grep",
                tool_name="Grep",
                tool_input={"pattern": "TODO"},
            ),
            _tool_result_record(
                uuid="u2",
                session_id="sess-t06",
                timestamp=_iso_utc(base + timedelta(seconds=4)),
                tool_use_id="toolu_grep",
                content="app.py:1: # TODO",
            ),
            _tool_use_turn(
                uuid="a3",
                msg_id="msg-t06-3",
                session_id="sess-t06",
                timestamp=_iso_utc(base + timedelta(seconds=5)),
                model="claude-haiku-4-5-20251001",
                tool_id="toolu_bash",
                tool_name="Bash",
                tool_input={"command": "wc -l app.py"},
            ),
            _tool_result_record(
                uuid="u3",
                session_id="sess-t06",
                timestamp=_iso_utc(base + timedelta(seconds=6)),
                tool_use_id="toolu_bash",
                content="1 app.py",
            ),
            _assistant_turn(
                uuid="a4",
                msg_id="msg-t06-4",
                session_id="sess-t06",
                timestamp=_iso_utc(base + timedelta(seconds=7)),
                model="claude-haiku-4-5-20251001",
                content="Scan finished cleanly.",
            ),
        ]
        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t06.jsonl", records)

        data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(len(data["receipts"]), 1)
        receipt = data["receipts"][0]
        self.assertEqual(receipt["skill"], "repo-scan")
        self.assertEqual(receipt["model_verdict"], "APPLIED")
        self.assertEqual(receipt["matched_turns"], 4)
        self.assertEqual(receipt["total_turns"], 4)

    # ------------------------------------------------------------------
    # T07 — Clean turn-window boundary on next genuine human prompt
    # ------------------------------------------------------------------
    def test_t07_clean_turn_window_boundary(self) -> None:
        _write_skill(self.skills_dir, "quick-lint", name="quick-lint", model="haiku")
        base = datetime(2026, 12, 6, 13, 0, 0, tzinfo=timezone.utc)
        records = [
            _slash_command(
                uuid="u0",
                session_id="sess-t07",
                timestamp=_iso_utc(base),
                skill_name="quick-lint",
            ),
            _assistant_turn(
                uuid="a1",
                msg_id="msg-t07-1",
                session_id="sess-t07",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-haiku-4-5-20251001",
                content="Lint pass 1.",
            ),
            _assistant_turn(
                uuid="a2",
                msg_id="msg-t07-2",
                session_id="sess-t07",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                model="claude-haiku-4-5-20251001",
                content="Lint complete.",
            ),
            _user_text(
                uuid="u-next",
                session_id="sess-t07",
                timestamp=_iso_utc(base + timedelta(seconds=30)),
                text="Now do something else",
            ),
            _assistant_turn(
                uuid="a3",
                msg_id="msg-t07-3",
                session_id="sess-t07",
                timestamp=_iso_utc(base + timedelta(seconds=35)),
                model="claude-opus-4-6",
                content="Working on the next task.",
            ),
            _assistant_turn(
                uuid="a4",
                msg_id="msg-t07-4",
                session_id="sess-t07",
                timestamp=_iso_utc(base + timedelta(seconds=40)),
                model="claude-opus-4-6",
                content="Next task done.",
            ),
        ]
        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t07.jsonl", records)

        data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(len(data["receipts"]), 1)
        receipt = data["receipts"][0]
        self.assertEqual(receipt["skill"], "quick-lint")
        self.assertEqual(receipt["model_verdict"], "APPLIED")
        self.assertEqual(receipt["matched_turns"], 2)
        self.assertEqual(receipt["total_turns"], 2)
        self.assertNotIn("claude-opus-4-6", _served_model_names(receipt["served_models"]))

    # ------------------------------------------------------------------
    # T08 — Plugin-namespaced skill resolution & filtering
    # ------------------------------------------------------------------
    def test_t08_plugin_namespaced_skill_resolution(self) -> None:
        plugins_dir = self.claude_dir / "plugins"
        _write_skill(
            plugins_dir,
            "myplugin/skills/audit-check",
            name="audit-check",
            model="opus",
        )
        base = datetime(2026, 12, 6, 13, 10, 0, tzinfo=timezone.utc)
        records = [
            _user_text(
                uuid="u0",
                session_id="sess-t08",
                timestamp=_iso_utc(base),
                text="Run audit check.",
            ),
            _tool_use_turn(
                uuid="a0",
                msg_id="msg-t08-invoke",
                session_id="sess-t08",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-sonnet-5-5",
                tool_id="toolu_plugin_01",
                tool_name="Skill",
                tool_input={"skill": "myplugin:audit-check"},
            ),
            _tool_result_record(
                uuid="u1",
                session_id="sess-t08",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                tool_use_id="toolu_plugin_01",
                content="Loaded skill: myplugin:audit-check",
            ),
            _assistant_turn(
                uuid="a1",
                msg_id="msg-t08-1",
                session_id="sess-t08",
                timestamp=_iso_utc(base + timedelta(seconds=3)),
                model="claude-opus-4-6",
                content="Plugin audit part 1.",
            ),
            _assistant_turn(
                uuid="a2",
                msg_id="msg-t08-2",
                session_id="sess-t08",
                timestamp=_iso_utc(base + timedelta(seconds=4)),
                model="claude-opus-4-6",
                content="Plugin audit part 2.",
            ),
        ]
        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t08.jsonl", records)

        # Unfiltered
        data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(len(data["receipts"]), 1)
        receipt = data["receipts"][0]
        self.assertEqual(receipt["declared_model"], "opus")
        self.assertEqual(receipt["model_verdict"], "APPLIED")
        self.assertEqual(receipt["matched_turns"], 2)
        self.assertEqual(receipt["total_turns"], 2)

        # Filter by short name
        short_data, _ = self.run_json(
            ["--claude-dir", str(self.claude_dir), "--skill", "audit-check"]
        )
        self.assertEqual(len(short_data["receipts"]), 1)
        self.assertEqual(short_data["receipts"][0]["model_verdict"], "APPLIED")

        # Filter by full plugin:skill name
        full_data, _ = self.run_json(
            ["--claude-dir", str(self.claude_dir), "--skill", "myplugin:audit-check"]
        )
        self.assertEqual(len(full_data["receipts"]), 1)
        self.assertEqual(full_data["receipts"][0]["model_verdict"], "APPLIED")

        # Non-matching filter
        miss_data, _ = self.run_json(
            ["--claude-dir", str(self.claude_dir), "--skill", "other-skill"]
        )
        self.assertEqual(len(miss_data["receipts"]), 0)

    # ------------------------------------------------------------------
    # T09 — Forked subagent transcript (context: fork) & effort checks
    # ------------------------------------------------------------------
    def test_t09_forked_subagent_and_effort_verification(self) -> None:
        _write_skill(
            self.skills_dir,
            "forked-audit",
            name="forked-audit",
            model="opus",
            effort="high",
            context="fork",
        )
        base = datetime(2026, 12, 6, 13, 20, 0, tzinfo=timezone.utc)
        proj_dir = self.projects_dir / "-tmp-fork-project"

        # Case A: model APPLIED + effort APPLIED
        parent_ok = [
            _user_text(
                uuid="u0",
                session_id="sess-fork-ok",
                timestamp=_iso_utc(base),
                text="Run forked audit.",
                cwd="/tmp/fork-project",
            ),
            _tool_use_turn(
                uuid="a0",
                msg_id="msg-fork-ok-invoke",
                session_id="sess-fork-ok",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-sonnet-5-5",
                tool_id="toolu_fork_ok",
                tool_name="Skill",
                tool_input={"skill": "forked-audit"},
                cwd="/tmp/fork-project",
            ),
            _tool_result_record(
                uuid="u1",
                session_id="sess-fork-ok",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                tool_use_id="toolu_fork_ok",
                content="Forked subagent completed (agentId: agent-fork-ok)",
                cwd="/tmp/fork-project",
                tool_use_result={"agentId": "agent-fork-ok", "status": "completed"},
            ),
        ]
        subagent_ok = [
            _user_text(
                uuid="su0",
                session_id="sess-fork-ok",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                text="Perform forked-audit checks.",
                cwd="/tmp/fork-project",
                is_sidechain=True,
                agent_id="agent-fork-ok",
            ),
            _assistant_turn(
                uuid="sa1",
                msg_id="msg-sub-ok-1",
                session_id="sess-fork-ok",
                timestamp=_iso_utc(base + timedelta(seconds=3)),
                model="claude-opus-4-6",
                effort="high",
                content="Audit step 1.",
                cwd="/tmp/fork-project",
                is_sidechain=True,
                agent_id="agent-fork-ok",
            ),
            _assistant_turn(
                uuid="sa2",
                msg_id="msg-sub-ok-2",
                session_id="sess-fork-ok",
                timestamp=_iso_utc(base + timedelta(seconds=4)),
                model="claude-opus-4-6",
                effort="high",
                content="Audit step 2.",
                cwd="/tmp/fork-project",
                is_sidechain=True,
                agent_id="agent-fork-ok",
            ),
        ]
        _write_jsonl(proj_dir / "sess-fork-ok.jsonl", parent_ok)
        _write_jsonl(proj_dir / "sess-fork-ok" / "subagents" / "agent-fork-ok.jsonl", subagent_ok)

        data_ok, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(len(data_ok["receipts"]), 1)
        receipt_ok = data_ok["receipts"][0]
        self.assertEqual(receipt_ok["skill"], "forked-audit")
        self.assertEqual(receipt_ok["model_verdict"], "APPLIED")
        self.assertEqual(receipt_ok["effort_verdict"], "APPLIED")
        self.assertEqual(receipt_ok["matched_turns"], 2)
        self.assertEqual(receipt_ok["total_turns"], 2)
        self.assertIn("claude-opus-4-6", _served_model_names(receipt_ok["served_models"]))

        # Case B: model APPLIED + effort NOT APPLIED (low served when high declared)
        claude_dir_b = self.root / "claude_fork_mismatch"
        skills_b = claude_dir_b / "skills"
        proj_b = claude_dir_b / "projects" / "-tmp-fork-project"
        _write_skill(
            skills_b,
            "forked-audit",
            name="forked-audit",
            model="opus",
            effort="high",
            context="fork",
        )
        parent_bad = [
            _user_text(
                uuid="u0",
                session_id="sess-fork-bad",
                timestamp=_iso_utc(base + timedelta(minutes=5)),
                text="Run forked audit.",
                cwd="/tmp/fork-project",
            ),
            _tool_use_turn(
                uuid="a0",
                msg_id="msg-fork-bad-invoke",
                session_id="sess-fork-bad",
                timestamp=_iso_utc(base + timedelta(minutes=5, seconds=1)),
                model="claude-sonnet-5-5",
                tool_id="toolu_fork_bad",
                tool_name="Skill",
                tool_input={"skill": "forked-audit"},
                cwd="/tmp/fork-project",
            ),
            _tool_result_record(
                uuid="u1",
                session_id="sess-fork-bad",
                timestamp=_iso_utc(base + timedelta(minutes=5, seconds=2)),
                tool_use_id="toolu_fork_bad",
                content="Forked subagent completed (agentId: agent-fork-bad)",
                cwd="/tmp/fork-project",
                tool_use_result={"agentId": "agent-fork-bad", "status": "completed"},
            ),
        ]
        subagent_bad = [
            _user_text(
                uuid="su0",
                session_id="sess-fork-bad",
                timestamp=_iso_utc(base + timedelta(minutes=5, seconds=2)),
                text="Perform forked-audit checks.",
                cwd="/tmp/fork-project",
                is_sidechain=True,
                agent_id="agent-fork-bad",
            ),
            _assistant_turn(
                uuid="sa1",
                msg_id="msg-sub-bad-1",
                session_id="sess-fork-bad",
                timestamp=_iso_utc(base + timedelta(minutes=5, seconds=3)),
                model="claude-opus-4-6",
                effort="low",
                content="Low effort audit.",
                cwd="/tmp/fork-project",
                is_sidechain=True,
                agent_id="agent-fork-bad",
            ),
        ]
        _write_jsonl(proj_b / "sess-fork-bad.jsonl", parent_bad)
        _write_jsonl(proj_b / "sess-fork-bad" / "subagents" / "agent-fork-bad.jsonl", subagent_bad)

        data_bad, _ = self.run_json(["--claude-dir", str(claude_dir_b)])
        self.assertEqual(len(data_bad["receipts"]), 1)
        receipt_bad = data_bad["receipts"][0]
        self.assertEqual(receipt_bad["model_verdict"], "APPLIED")
        self.assertEqual(receipt_bad["effort_verdict"], "NOT APPLIED")

    # ------------------------------------------------------------------
    # T10 — Missing effort never guessed
    # ------------------------------------------------------------------
    def test_t10_missing_effort_never_guessed(self) -> None:
        _write_skill(
            self.skills_dir,
            "effort-check",
            name="effort-check",
            model="haiku",
            effort="high",
        )
        base = datetime(2026, 12, 6, 13, 30, 0, tzinfo=timezone.utc)
        records = [
            _slash_command(
                uuid="u0",
                session_id="sess-t10",
                timestamp=_iso_utc(base),
                skill_name="effort-check",
            ),
            _assistant_turn(
                uuid="a1",
                msg_id="msg-t10-1",
                session_id="sess-t10",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-haiku-4-5-20251001",
                content="Checked.",
            ),
        ]
        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t10.jsonl", records)

        data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(len(data["receipts"]), 1)
        receipt = data["receipts"][0]
        self.assertEqual(receipt["model_verdict"], "APPLIED")
        self.assertEqual(receipt["effort_verdict"], "CANNOT VERIFY")
        self.assertNotIn(receipt["effort_verdict"], {"APPLIED", "NOT APPLIED"})

        for fmt in ("text", "markdown"):
            proc = self.run_cli(["--claude-dir", str(self.claude_dir), "--format", fmt])
            self.assertEqual(proc.returncode, 0)
            self.assertIn("cannot verify", proc.stdout.lower())

    # ------------------------------------------------------------------
    # T11 — Headless stream-json & --debug-file parsing
    # ------------------------------------------------------------------
    def test_t11_headless_stream_json_and_debug_file(self) -> None:
        _write_skill(
            self.skills_dir,
            "model-probe",
            name="model-probe",
            model="haiku",
            effort="low",
        )

        # Subcase A: headless stream-json
        stream_records = [
            {
                "type": "system",
                "subtype": "init",
                "cwd": "/tmp/demo-project",
                "session_id": "sess-stream-01",
                "claude_code_version": "2.1.287",
                "model": "claude-sonnet-5-5",
                "tools": ["Skill", "Read"],
            },
            {
                "type": "assistant",
                "session_id": "sess-stream-01",
                "message": {
                    "id": "msg_stream_invoke",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-sonnet-5-5",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_stream_1",
                            "name": "Skill",
                            "input": {"skill": "model-probe"},
                        }
                    ],
                },
            },
            {
                "type": "user",
                "session_id": "sess-stream-01",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "toolu_stream_1",
                            "content": "Launching skill: model-probe",
                        }
                    ],
                },
            },
            {
                "type": "assistant",
                "session_id": "sess-stream-01",
                "message": {
                    "id": "msg_stream_1",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-haiku-4-5-20251001",
                    "content": [{"type": "text", "text": "Stream probe 1"}],
                },
            },
            {
                "type": "assistant",
                "session_id": "sess-stream-01",
                "message": {
                    "id": "msg_stream_2",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-haiku-4-5-20251001",
                    "content": [{"type": "text", "text": "Stream probe 2"}],
                },
            },
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "session_id": "sess-stream-01",
                "result": "Stream probe 2",
            },
        ]
        stream_path = _write_jsonl(self.root / "headless_stream.jsonl", stream_records)

        stream_data, _ = self.run_json(
            ["--transcript", str(stream_path), "--skills-dir", str(self.skills_dir)]
        )
        self.assertEqual(len(stream_data["receipts"]), 1)
        stream_receipt = stream_data["receipts"][0]
        self.assertEqual(stream_receipt["skill"], "model-probe")
        self.assertEqual(stream_receipt["model_verdict"], "APPLIED")
        self.assertEqual(stream_receipt["matched_turns"], 2)
        self.assertEqual(stream_receipt["total_turns"], 2)

        # Subcase B: --debug-file (mismatch)
        debug_mismatch = "\n".join(
            [
                "2026-12-06T15:00:00.100Z [DEBUG] Claude Code v2.1.287",
                "2026-12-06T15:00:01.000Z [DEBUG] [API:timing] dispatching to firstParty model=claude-sonnet-5-5",
                "2026-12-06T15:00:02.456Z [DEBUG] SkillTool returning model=haiku effort=low for skill model-probe",
                "2026-12-06T15:00:03.789Z [DEBUG] [API:timing] dispatching to firstParty model=claude-sonnet-5-5",
                "2026-12-06T15:00:05.012Z [DEBUG] [API:timing] dispatching to firstParty model=claude-sonnet-5-5",
            ]
        ) + "\n"
        debug_mismatch_path = _write_text(self.root / "debug_mismatch.log", debug_mismatch)

        dbg_data, _ = self.run_json(
            ["--debug-file", str(debug_mismatch_path), "--skills-dir", str(self.skills_dir)]
        )
        self.assertEqual(len(dbg_data["receipts"]), 1)
        dbg_receipt = dbg_data["receipts"][0]
        self.assertEqual(dbg_receipt["skill"], "model-probe")
        self.assertEqual(dbg_receipt["model_verdict"], "NOT APPLIED")
        self.assertEqual(dbg_receipt["matched_turns"], 0)
        self.assertEqual(dbg_receipt["total_turns"], 2)
        self.assertIn("claude-sonnet-5-5", _served_model_names(dbg_receipt["served_models"]))

        # Subcase C: --debug-file (applied)
        debug_applied = "\n".join(
            [
                "2026-12-06T15:10:00.100Z [DEBUG] SkillTool returning model=haiku for skill model-probe",
                "2026-12-06T15:10:01.200Z [DEBUG] [API:timing] dispatching to firstParty model=claude-haiku-4-5-20251001",
            ]
        ) + "\n"
        debug_applied_path = _write_text(self.root / "debug_applied.log", debug_applied)

        dbg_ok, _ = self.run_json(
            ["--debug-file", str(debug_applied_path), "--skills-dir", str(self.skills_dir)]
        )
        self.assertEqual(len(dbg_ok["receipts"]), 1)
        self.assertEqual(dbg_ok["receipts"][0]["model_verdict"], "APPLIED")
        self.assertEqual(dbg_ok["receipts"][0]["matched_turns"], 1)

    # ------------------------------------------------------------------
    # T12 — Zero-PII / canary leakage brute check
    # ------------------------------------------------------------------
    def test_t12_zero_pii_canary_leakage(self) -> None:
        canaries = [
            "CANARY_PROMPT_9f8a2b",
            "CANARY_REPLY_7c1d4e",
            "CANARY_BASH_SECRET_sk_live_abc123",
            "CANARY_CORRUPT_LINE_deadbeef",
        ]
        _write_skill(self.skills_dir, "secret-audit", name="secret-audit", model="haiku")
        base = datetime(2026, 12, 6, 14, 0, 0, tzinfo=timezone.utc)
        records: List[Any] = [
            _user_text(
                uuid="u0",
                session_id="sess-t12",
                timestamp=_iso_utc(base),
                text=f"Please inspect {canaries[0]} right now.",
            ),
            _tool_use_turn(
                uuid="a0",
                msg_id="msg-t12-invoke",
                session_id="sess-t12",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-sonnet-5-5",
                tool_id="toolu_skill_t12",
                tool_name="Skill",
                tool_input={"skill": "secret-audit", "args": canaries[0]},
            ),
            _tool_result_record(
                uuid="u1",
                session_id="sess-t12",
                timestamp=_iso_utc(base + timedelta(seconds=2)),
                tool_use_id="toolu_skill_t12",
                content=f"Loaded skill with context {canaries[0]}",
            ),
            _tool_use_turn(
                uuid="a1",
                msg_id="msg-t12-1",
                session_id="sess-t12",
                timestamp=_iso_utc(base + timedelta(seconds=3)),
                model="claude-sonnet-5-5",
                tool_id="toolu_bash_secret",
                tool_name="Bash",
                tool_input={"command": f"export API_KEY={canaries[2]} && echo ok"},
            ),
            _tool_result_record(
                uuid="u2",
                session_id="sess-t12",
                timestamp=_iso_utc(base + timedelta(seconds=4)),
                tool_use_id="toolu_bash_secret",
                content=f"stdout leaked {canaries[2]}",
            ),
            f'{{"broken": "{canaries[3]}"',  # deliberately truncated corrupt JSON line
            _assistant_turn(
                uuid="a2",
                msg_id="msg-t12-2",
                session_id="sess-t12",
                timestamp=_iso_utc(base + timedelta(seconds=5)),
                model="claude-sonnet-5-5",
                content=f"Here is the confidential reply: {canaries[1]}",
            ),
        ]
        _write_jsonl(self.projects_dir / "-tmp-demo-project" / "sess-t12.jsonl", records)

        for fmt in ("text", "markdown", "json"):
            for extra in ([], ["--all"]):
                proc = self.run_cli(
                    ["--claude-dir", str(self.claude_dir), "--format", fmt, *extra]
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                combined = proc.stdout + "\n" + proc.stderr
                for canary in canaries:
                    self.assertNotIn(
                        canary,
                        combined,
                        f"Canary {canary!r} leaked in format={fmt} extra={extra}!",
                    )

    # ------------------------------------------------------------------
    # T13 — 100% Read-only SHA-256 immutability check
    # ------------------------------------------------------------------
    def test_t13_readonly_sha256_immutability(self) -> None:
        extra_skills = self.root / "extra-skills"
        _write_skill(self.skills_dir, "model-probe", name="model-probe", model="haiku")
        _write_skill(extra_skills, "deep-review", name="deep-review", model="opus")
        _write_skill(self.skills_dir, "plain-helper", name="plain-helper")

        base = datetime(2026, 12, 6, 14, 15, 0, tzinfo=timezone.utc)
        records = [
            _slash_command(
                uuid="u0",
                session_id="sess-t13",
                timestamp=_iso_utc(base),
                skill_name="model-probe",
            ),
            _assistant_turn(
                uuid="a1",
                msg_id="msg-t13-1",
                session_id="sess-t13",
                timestamp=_iso_utc(base + timedelta(seconds=1)),
                model="claude-sonnet-5-5",
                content="Mismatch turn.",
            ),
            _slash_command(
                uuid="u1",
                session_id="sess-t13",
                timestamp=_iso_utc(base + timedelta(seconds=10)),
                skill_name="plain-helper",
            ),
            _assistant_turn(
                uuid="a2",
                msg_id="msg-t13-2",
                session_id="sess-t13",
                timestamp=_iso_utc(base + timedelta(seconds=11)),
                model="claude-sonnet-5-5",
                content="Unpinned turn.",
            ),
        ]
        transcript_path = _write_jsonl(
            self.projects_dir / "-tmp-demo-project" / "sess-t13.jsonl",
            records,
        )
        debug_path = _write_text(
            self.root / "t13_debug.log",
            "2026-12-06T14:15:00.000Z [DEBUG] SkillTool returning model=haiku for skill model-probe\n"
            "2026-12-06T14:15:01.000Z [DEBUG] [API:timing] dispatching to firstParty model=claude-haiku-4-5-20251001\n",
        )

        before = _snapshot_tree(self.root)

        invocations: List[List[str]] = [
            ["--claude-dir", str(self.claude_dir), "--skills-dir", str(extra_skills), "--format", "text"],
            ["--claude-dir", str(self.claude_dir), "--skills-dir", str(extra_skills), "--format", "markdown"],
            ["--claude-dir", str(self.claude_dir), "--skills-dir", str(extra_skills), "--format", "json", "--all"],
            ["--claude-dir", str(self.claude_dir), "--last", "1", "--fail-on-mismatch"],
            ["--transcript", str(transcript_path), "--skills-dir", str(self.skills_dir), "--format", "json"],
            ["--debug-file", str(debug_path), "--skills-dir", str(self.skills_dir), "--format", "json"],
        ]
        for args in invocations:
            proc = self.run_cli(args)
            self.assertIn(proc.returncode, (0, 2), f"Failed {args}: {proc.stderr}")

        after = _snapshot_tree(self.root)
        self.assertEqual(before, after, "Fixture tree was mutated during CLI invocations!")

    # ------------------------------------------------------------------
    # T14 — Malformed, missing & schema-drift resilience
    # ------------------------------------------------------------------
    def test_t14_malformed_missing_and_schema_drift_resilience(self) -> None:
        base = datetime(2026, 12, 6, 14, 30, 0, tzinfo=timezone.utc)

        # 1. Empty JSONL file
        empty_path = _write_text(self.root / "empty.jsonl", "")
        empty_data, _ = self.run_json(["--transcript", str(empty_path)])
        self.assertEqual(empty_data["receipts"], [])
        self.assertEqual(empty_data["summary"]["total"], 0)

        # 2. Mid-file corrupt JSON line -> warns cleanly (without leaking), parses rest
        _write_skill(self.skills_dir, "resilient", name="resilient", model="haiku")
        corrupt_canary = "CANARY_BAD_JSON_77aa88"
        corrupt_path = _write_jsonl(
            self.root / "corrupt_mid.jsonl",
            [
                _slash_command(
                    uuid="u0",
                    session_id="sess-corrupt",
                    timestamp=_iso_utc(base),
                    skill_name="resilient",
                ),
                f'{{"corrupted": "{corrupt_canary}", "unterminated": [1, 2',
                _assistant_turn(
                    uuid="a1",
                    msg_id="msg-corrupt-1",
                    session_id="sess-corrupt",
                    timestamp=_iso_utc(base + timedelta(seconds=2)),
                    model="claude-haiku-4-5-20251001",
                ),
            ],
        )
        corrupt_data, corrupt_proc = self.run_json(
            ["--transcript", str(corrupt_path), "--skills-dir", str(self.skills_dir)]
        )
        self.assertEqual(len(corrupt_data["receipts"]), 1)
        self.assertEqual(corrupt_data["receipts"][0]["model_verdict"], "APPLIED")
        self.assertTrue(
            len(corrupt_data["warnings"]) > 0 or bool(corrupt_proc.stderr.strip()),
            "Expected a warning for corrupt JSONL line",
        )
        self.assertNotIn(corrupt_canary, corrupt_proc.stdout + corrupt_proc.stderr)

        # 3. Unrecognized JSONL schema on explicit non-empty file -> exit 1
        unknown_path = _write_jsonl(
            self.root / "unrecognized.jsonl",
            [
                {"event": "click", "user_id": 42, "page": "/home"},
                {"event": "purchase", "amount": 99.5, "currency": "USD"},
            ],
        )
        unknown_proc = self.run_cli(["--transcript", str(unknown_path), "--format", "json"])
        self.assertEqual(
            unknown_proc.returncode,
            1,
            f"Expected exit code 1 for unrecognized schema, got {unknown_proc.returncode}\n"
            f"STDOUT: {unknown_proc.stdout}\nSTDERR: {unknown_proc.stderr}",
        )
        self.assertNotIn("Traceback", unknown_proc.stderr)

        # 4. Deleted / missing SKILL.md -> SKILL NOT FOUND
        missing_skill_path = _write_jsonl(
            self.root / "missing_skill.jsonl",
            [
                _slash_command(
                    uuid="u0",
                    session_id="sess-ghost",
                    timestamp=_iso_utc(base),
                    skill_name="deleted-skill",
                ),
                _assistant_turn(
                    uuid="a1",
                    msg_id="msg-ghost-1",
                    session_id="sess-ghost",
                    timestamp=_iso_utc(base + timedelta(seconds=1)),
                    model="claude-sonnet-5-5",
                ),
            ],
        )
        ghost_data, _ = self.run_json(
            ["--transcript", str(missing_skill_path), "--skills-dir", str(self.skills_dir)]
        )
        self.assertEqual(len(ghost_data["receipts"]), 1)
        self.assertEqual(ghost_data["receipts"][0]["model_verdict"], "SKILL NOT FOUND")
        self.assertEqual(ghost_data["summary"]["skill_not_found"], 1)

        # 5. CRLF frontmatter, quoted YAML values, and inline comments
        edge_skills = self.root / "edge-skills"
        _write_skill(
            edge_skills,
            "yaml-edge",
            raw_content=(
                "---\r\n"
                'name: "yaml-edge"  # quoted name\r\n'
                "model: 'haiku' # inline comment\r\n"
                'effort: "low" # effort comment\r\n'
                "---\r\n"
                "\r\n"
                "# Body\r\n"
            ),
            crlf=True,
        )
        # 6. Missing frontmatter (plain markdown SKILL.md)
        _write_skill(
            edge_skills,
            "no-frontmatter",
            raw_content="# No Frontmatter Skill\nJust plain markdown instructions.\n",
        )

        edge_transcript = _write_jsonl(
            self.root / "yaml_edge.jsonl",
            [
                _slash_command(
                    uuid="u1",
                    session_id="sess-yaml",
                    timestamp=_iso_utc(base),
                    skill_name="yaml-edge",
                ),
                _assistant_turn(
                    uuid="a1",
                    msg_id="msg-yaml-1",
                    session_id="sess-yaml",
                    timestamp=_iso_utc(base + timedelta(seconds=1)),
                    model="claude-haiku-4-5-20251001",
                ),
                _slash_command(
                    uuid="u2",
                    session_id="sess-yaml",
                    timestamp=_iso_utc(base + timedelta(seconds=10)),
                    skill_name="no-frontmatter",
                ),
                _assistant_turn(
                    uuid="a2",
                    msg_id="msg-yaml-2",
                    session_id="sess-yaml",
                    timestamp=_iso_utc(base + timedelta(seconds=11)),
                    model="claude-sonnet-5-5",
                ),
            ],
        )
        edge_data, _ = self.run_json(
            ["--transcript", str(edge_transcript), "--skills-dir", str(edge_skills), "--all"]
        )
        by_skill = {r["skill"]: r for r in edge_data["receipts"]}
        self.assertIn("yaml-edge", by_skill)
        self.assertEqual(by_skill["yaml-edge"]["declared_model"], "haiku")
        self.assertEqual(by_skill["yaml-edge"]["declared_effort"], "low")
        self.assertEqual(by_skill["yaml-edge"]["model_verdict"], "APPLIED")
        self.assertIn("no-frontmatter", by_skill)
        self.assertEqual(by_skill["no-frontmatter"]["model_verdict"], "NO PIN")

        # 7. Interrupted run with zero assistant turns -> NO TURNS
        no_turns_path = _write_jsonl(
            self.root / "no_turns.jsonl",
            [
                _slash_command(
                    uuid="u1",
                    session_id="sess-noturns",
                    timestamp=_iso_utc(base),
                    skill_name="resilient",
                ),
            ],
        )
        nt_data, _ = self.run_json(
            ["--transcript", str(no_turns_path), "--skills-dir", str(self.skills_dir)]
        )
        self.assertEqual(len(nt_data["receipts"]), 1)
        self.assertEqual(nt_data["receipts"][0]["model_verdict"], "NO TURNS")
        self.assertEqual(nt_data["receipts"][0]["total_turns"], 0)
        self.assertEqual(nt_data["summary"]["no_turns"], 1)

        # 8. Nonexistent --claude-dir -> handled cleanly without traceback
        missing_dir_proc = self.run_cli(["--claude-dir", str(self.root / "does-not-exist")])
        self.assertIn(missing_dir_proc.returncode, (0, 1))
        self.assertNotIn("Traceback", missing_dir_proc.stderr)

    # ------------------------------------------------------------------
    # T15 — CLI filters, formats, ~ redaction & exit codes
    # ------------------------------------------------------------------
    def test_t15_cli_filters_formats_and_exit_codes(self) -> None:
        # --version
        ver_proc = self.run_cli(["--version"])
        self.assertEqual(ver_proc.returncode, 0)
        self.assertTrue(ver_proc.stdout.strip(), "--version should print version string")

        # Skills: two pinned + one unpinned
        _write_skill(self.skills_dir, "fast-skill", name="fast-skill", model="haiku")
        _write_skill(self.skills_dir, "deep-skill", name="deep-skill", model="opus")
        _write_skill(self.skills_dir, "unpinned-skill", name="unpinned-skill")

        now = datetime.now(timezone.utc).replace(microsecond=0)
        t_old = now - timedelta(days=10)
        t_nov = datetime(2026, 11, 15, 10, 0, 0, tzinfo=timezone.utc)
        t_dec = datetime(2026, 12, 5, 10, 0, 0, tzinfo=timezone.utc)
        t_recent_1 = now - timedelta(hours=3)
        t_recent_2 = now - timedelta(hours=1)

        proj_a_path = self.root / "project-alpha"
        proj_b_path = self.root / "project-beta"
        proj_a_path.mkdir(parents=True, exist_ok=True)
        proj_b_path.mkdir(parents=True, exist_ok=True)
        proj_a = str(proj_a_path.resolve())
        proj_b = str(proj_b_path.resolve())
        slug_a = proj_a.replace(os.sep, "-")
        slug_b = proj_b.replace(os.sep, "-")

        # Session 1 (project A, old -10d, APPLIED)
        _write_jsonl(
            self.projects_dir / slug_a / "sess-1.jsonl",
            [
                _slash_command(
                    uuid="u1",
                    session_id="sess-1",
                    timestamp=_iso_utc(t_old),
                    skill_name="fast-skill",
                    cwd=proj_a,
                ),
                _assistant_turn(
                    uuid="a1",
                    msg_id="msg-s1-1",
                    session_id="sess-1",
                    timestamp=_iso_utc(t_old + timedelta(seconds=2)),
                    model="claude-haiku-4-5-20251001",
                    cwd=proj_a,
                ),
            ],
        )

        # Session 2 (project A, recent -3h, NOT APPLIED)
        _write_jsonl(
            self.projects_dir / slug_a / "sess-2.jsonl",
            [
                _slash_command(
                    uuid="u2",
                    session_id="sess-2",
                    timestamp=_iso_utc(t_recent_1),
                    skill_name="deep-skill",
                    cwd=proj_a,
                ),
                _assistant_turn(
                    uuid="a2",
                    msg_id="msg-s2-1",
                    session_id="sess-2",
                    timestamp=_iso_utc(t_recent_1 + timedelta(seconds=2)),
                    model="claude-sonnet-5-5",
                    cwd=proj_a,
                ),
            ],
        )

        # Session 3 (project B, recent -1h, APPLIED + NO PIN)
        _write_jsonl(
            self.projects_dir / slug_b / "sess-3.jsonl",
            [
                _slash_command(
                    uuid="u3",
                    session_id="sess-3",
                    timestamp=_iso_utc(t_recent_2),
                    skill_name="fast-skill",
                    cwd=proj_b,
                ),
                _assistant_turn(
                    uuid="a3",
                    msg_id="msg-s3-1",
                    session_id="sess-3",
                    timestamp=_iso_utc(t_recent_2 + timedelta(seconds=2)),
                    model="claude-haiku-4-5-20251001",
                    cwd=proj_b,
                ),
                _slash_command(
                    uuid="u4",
                    session_id="sess-3",
                    timestamp=_iso_utc(t_recent_2 + timedelta(seconds=30)),
                    skill_name="unpinned-skill",
                    cwd=proj_b,
                ),
                _assistant_turn(
                    uuid="a4",
                    msg_id="msg-s3-2",
                    session_id="sess-3",
                    timestamp=_iso_utc(t_recent_2 + timedelta(seconds=32)),
                    model="claude-sonnet-5-5",
                    cwd=proj_b,
                ),
            ],
        )

        # Default hides NO PIN (3 pinned receipts); --all includes NO PIN (4 receipts)
        default_data, _ = self.run_json(["--claude-dir", str(self.claude_dir)])
        self.assertEqual(len(default_data["receipts"]), 3)
        self.assertTrue(all(r["model_verdict"] != "NO PIN" for r in default_data["receipts"]))

        all_data, _ = self.run_json(["--claude-dir", str(self.claude_dir), "--all"])
        self.assertEqual(len(all_data["receipts"]), 4)
        self.assertEqual(all_data["summary"]["no_pin"], 1)

        # --last (bare -> 1) and --last 2
        last1_data, _ = self.run_json(["--claude-dir", str(self.claude_dir), "--last"])
        self.assertEqual(len(last1_data["receipts"]), 1)
        self.assertEqual(last1_data["receipts"][0]["skill"], "fast-skill")

        last2_data, _ = self.run_json(["--claude-dir", str(self.claude_dir), "--last", "2"])
        self.assertEqual(len(last2_data["receipts"]), 2)

        # --since 24h (only t_recent_1 and t_recent_2)
        since24_data, _ = self.run_json(
            ["--claude-dir", str(self.claude_dir), "--since", "24h"]
        )
        self.assertEqual(len(since24_data["receipts"]), 2)

        # --since YYYY-MM-DD (dedicated fixture with Nov 15 vs Dec 5 timestamps)
        date_claude = self.root / "date_claude"
        _write_skill(date_claude / "skills", "fast-skill", name="fast-skill", model="haiku")
        _write_jsonl(
            date_claude / "projects" / "-tmp-date" / "sess-dates.jsonl",
            [
                _slash_command(
                    uuid="du1",
                    session_id="sess-dates",
                    timestamp=_iso_utc(t_nov),
                    skill_name="fast-skill",
                ),
                _assistant_turn(
                    uuid="da1",
                    msg_id="msg-d1",
                    session_id="sess-dates",
                    timestamp=_iso_utc(t_nov + timedelta(seconds=1)),
                    model="claude-haiku-4-5-20251001",
                ),
                _slash_command(
                    uuid="du2",
                    session_id="sess-dates",
                    timestamp=_iso_utc(t_dec),
                    skill_name="fast-skill",
                ),
                _assistant_turn(
                    uuid="da2",
                    msg_id="msg-d2",
                    session_id="sess-dates",
                    timestamp=_iso_utc(t_dec + timedelta(seconds=1)),
                    model="claude-haiku-4-5-20251001",
                ),
            ],
        )
        since_date_data, _ = self.run_json(
            ["--claude-dir", str(date_claude), "--since", "2026-12-01"]
        )
        self.assertEqual(len(since_date_data["receipts"]), 1)
        self.assertTrue(str(since_date_data["receipts"][0]["timestamp"]).startswith("2026-12-05"))

        # --skill filter
        skill_data, _ = self.run_json(
            ["--claude-dir", str(self.claude_dir), "--skill", "deep-skill"]
        )
        self.assertEqual(len(skill_data["receipts"]), 1)
        self.assertEqual(skill_data["receipts"][0]["skill"], "deep-skill")

        # --project filter
        proj_data, _ = self.run_json(
            ["--claude-dir", str(self.claude_dir), "--project", proj_b]
        )
        self.assertEqual(len(proj_data["receipts"]), 1)
        self.assertEqual(proj_data["receipts"][0]["skill"], "fast-skill")

        # --format markdown with ~-redacted home path
        md_proc = self.run_cli(["--claude-dir", str(self.claude_dir), "--format", "markdown"])
        self.assertEqual(md_proc.returncode, 0, md_proc.stderr)
        self.assertNotIn(
            str(self.root),
            md_proc.stdout,
            f"Absolute HOME path leaked in markdown output:\n{md_proc.stdout}",
        )
        self.assertTrue(
            "|" in md_proc.stdout or "#" in md_proc.stdout,
            f"Expected markdown formatting:\n{md_proc.stdout}",
        )
        if ".claude" in md_proc.stdout:
            self.assertIn("~/.claude", md_proc.stdout)

        # --fail-on-mismatch exit codes:
        #   0 when all pinned skills APPLIED (project B only)
        ok_proc = self.run_cli(
            ["--claude-dir", str(self.claude_dir), "--project", proj_b, "--fail-on-mismatch"]
        )
        self.assertEqual(ok_proc.returncode, 0)

        #   2 when NOT APPLIED exists
        mismatch_proc = self.run_cli(
            ["--claude-dir", str(self.claude_dir), "--fail-on-mismatch"]
        )
        self.assertEqual(mismatch_proc.returncode, 2)

        #   2 when PARTIAL exists
        partial_path = _write_jsonl(
            self.root / "partial_exit.jsonl",
            [
                _slash_command(
                    uuid="pu1",
                    session_id="sess-partial-exit",
                    timestamp=_iso_utc(t_dec),
                    skill_name="deep-skill",
                ),
                _assistant_turn(
                    uuid="pa1",
                    msg_id="msg-pe-1",
                    session_id="sess-partial-exit",
                    timestamp=_iso_utc(t_dec + timedelta(seconds=1)),
                    model="claude-opus-4-6",
                ),
                _assistant_turn(
                    uuid="pa2",
                    msg_id="msg-pe-2",
                    session_id="sess-partial-exit",
                    timestamp=_iso_utc(t_dec + timedelta(seconds=2)),
                    model="claude-sonnet-5-5",
                ),
            ],
        )
        partial_proc = self.run_cli(
            [
                "--transcript",
                str(partial_path),
                "--skills-dir",
                str(self.skills_dir),
                "--fail-on-mismatch",
            ]
        )
        self.assertEqual(partial_proc.returncode, 2)

        #   1 on unreadable / nonexistent explicit --transcript
        missing_tx_proc = self.run_cli(
            ["--transcript", str(self.root / "no-such-file.jsonl")]
        )
        self.assertEqual(missing_tx_proc.returncode, 1)
        self.assertNotIn("Traceback", missing_tx_proc.stderr)


if __name__ == "__main__":
    unittest.main()
