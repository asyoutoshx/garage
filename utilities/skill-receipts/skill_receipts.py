#!/usr/bin/env python3
"""Skill Receipts — Audit whether Claude Code skill frontmatter pins took effect.

Read-only, offline, zero-dependency Python 3.9+ CLI that inspects local Claude Code
session JSONL transcripts, headless stream-json logs, and --debug-file logs against
discovered SKILL.md frontmatter (model:, effort:, context:, agent:).
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

VERSION = "0.1.0"
TOOL_NAME = "skill-receipts"

FAMILY_ALIASES: Set[str] = {"haiku", "sonnet", "opus", "fable"}

BUILTIN_COMMANDS: Set[str] = {
    "help",
    "clear",
    "compact",
    "model",
    "storage",
    "permissions",
    "copy",
    "cost",
    "doctor",
    "exit",
    "quit",
    "status",
    "login",
    "logout",
    "config",
    "hooks",
    "mcp",
    "memory",
    "context",
    "resume",
    "undo",
    "rewind",
}

MISMATCH_VERDICTS: Set[str] = {"NOT APPLIED", "PARTIAL"}

# Regexes for skill invocation and debug log parsing.
RE_COMMAND_NAME = re.compile(r"<command-name>\s*/?([^\s<>]+)\s*</command-name>")
RE_LEADING_SLASH = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9_.:-]*)(?:\s|$)")
RE_WRAPPER_TAGS = re.compile(
    r"^\s*(?:<(?:local-command-(?:stdout|stderr|caveat)|command-(?:stdout|stderr)|system-reminder)>"
    r"[\s\S]*?</(?:local-command-(?:stdout|stderr|caveat)|command-(?:stdout|stderr)|system-reminder)>\s*)+$"
)
RE_YAML_KV = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$")
RE_ISO_TS = re.compile(
    r"^(\d{4}-\d{2}-\d{2})"
    r"(?:[T ](\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})?)?$"
)
RE_SINCE_REL = re.compile(r"^(\d+)([mhd])$", re.IGNORECASE)
RE_SEMVER = re.compile(r"^v?\d+\.\d+(?:\.\d+)?(?:[-+].*)?$")

RE_DEBUG_TS = re.compile(
    r"^\s*\[?(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\]?"
)
RE_DEBUG_MARKER = re.compile(r"\[DEBUG\]|\[API:timing\]|\bSkillTool\b")
RE_DEBUG_SKILLTOOL = re.compile(
    r"\bSkillTool\b.*?\bfor\s+skill\s+['\"]?/?([A-Za-z0-9][A-Za-z0-9_.:-]*)['\"]?",
    re.IGNORECASE,
)
RE_DEBUG_SLASH = re.compile(
    r"(?:executing\s+slash\s+command|slash[\s_-]*command(?:\s*:)?|invoking\s+slash\s+command)\s+['\"]?/([A-Za-z0-9][A-Za-z0-9_.:-]*)['\"]?",
    re.IGNORECASE,
)
RE_DEBUG_API_MODEL = re.compile(
    r"\[API:timing\].*?\bmodel=([A-Za-z0-9._:-]+)"
)
RE_DEBUG_API_EFFORT = re.compile(
    r"\[API:timing\].*?\beffort=([A-Za-z0-9_-]+)"
)
RE_DEBUG_VERSION = re.compile(
    r"\bclaude[\s_-]*code\s+v?(\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?)",
    re.IGNORECASE,
)
RE_DEBUG_USER_TURN = re.compile(
    r"\b(?:UserPromptSubmit|Handling user prompt|New user turn)\b",
    re.IGNORECASE,
)


class UsageError(Exception):
    """Raised for CLI argument / input validation errors (exit code 1)."""


class SchemaError(Exception):
    """Raised when an explicit input file has an unrecognized schema (exit code 1)."""


class SkillReceiptsArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that exits with code 1 (reserving exit code 2 for mismatches)."""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{TOOL_NAME}: error: {message}\n")
        self.exit(1)


@dataclass
class SkillDef:
    """Parsed metadata from a single SKILL.md file."""

    name: str
    path: Path
    model: Optional[str] = None
    effort: Optional[str] = None
    context: Optional[str] = None
    agent: Optional[str] = None
    plugin: Optional[str] = None
    priority: int = 0  # higher wins on collisions

    @property
    def full_name(self) -> str:
        if self.plugin and ":" not in self.name:
            return f"{self.plugin}:{self.name}"
        return self.name

    @property
    def bare_name(self) -> str:
        if ":" in self.name:
            return self.name.split(":", 1)[1]
        return self.name


@dataclass
class TurnSample:
    """Observed model and optional explicit effort for one assistant turn."""

    model: Optional[str] = None
    effort: Optional[str] = None
    timestamp: Optional[str] = None


@dataclass
class RawSkillRun:
    """Intermediate skill run extracted from a transcript or debug file."""

    skill: str
    source: str  # "slash-command" | "skill-tool" | "subagent-fork"
    timestamp: Optional[str]
    transcript_path: Path
    file_mtime: float
    claude_version: Optional[str] = None
    cwd: Optional[str] = None
    session_model: Optional[str] = None
    main_turns: List[TurnSample] = field(default_factory=list)
    subagent_turns: List[TurnSample] = field(default_factory=list)
    related_uuids: Set[str] = field(default_factory=set)
    related_agent_ids: Set[str] = field(default_factory=set)


@dataclass
class SubagentData:
    """Extracted metadata and assistant turns from a subagent JSONL file."""

    path: Path
    session_id: Optional[str] = None
    agent_ids: Set[str] = field(default_factory=set)
    parent_uuids: Set[str] = field(default_factory=set)
    first_parent_uuid: Optional[str] = None
    skill_hints: Set[str] = field(default_factory=set)
    first_timestamp: Optional[str] = None
    turns: List[TurnSample] = field(default_factory=list)


@dataclass
class Receipt:
    """Evaluated skill receipt ready for rendering."""

    skill: str
    timestamp: Optional[str]
    source: str
    session_model: Optional[str]
    claude_version: Optional[str]
    declared_model: Optional[str]
    declared_effort: Optional[str]
    served_models: Dict[str, int]
    matched_turns: int
    total_turns: int
    model_verdict: str
    effort_verdict: str
    served_efforts: Dict[str, int]
    workaround: Optional[str]
    transcript: str
    sort_ts: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "skill": self.skill,
            "timestamp": self.timestamp,
            "source": self.source,
            "session_model": self.session_model,
            "claude_version": self.claude_version,
            "declared_model": self.declared_model,
            "declared_effort": self.declared_effort,
            "served_models": dict(self.served_models),
            "matched_turns": self.matched_turns,
            "total_turns": self.total_turns,
            "model_verdict": self.model_verdict,
            "effort_verdict": self.effort_verdict,
            "served_efforts": dict(self.served_efforts),
            "workaround": self.workaround,
            "transcript": self.transcript,
        }


# ---------------------------------------------------------------------------
# Path & Timestamp Helpers
# ---------------------------------------------------------------------------


def shorten_path(path: Path | str) -> str:
    """Shorten the user's home directory prefix to '~' for clean, safe output."""
    raw = str(path)
    home = os.path.expanduser("~")
    if not home:
        return raw

    candidates = [home]
    try:
        real_home = os.path.realpath(home)
        if real_home and real_home != home:
            candidates.append(real_home)
    except OSError:
        pass

    norm = os.path.abspath(raw)
    for prefix in candidates:
        prefix_clean = prefix.rstrip(os.sep)
        if norm == prefix_clean:
            return "~"
        if norm.startswith(prefix_clean + os.sep):
            return "~" + norm[len(prefix_clean):]
    return raw


def parse_iso_timestamp(value: str) -> Optional[datetime]:
    """Parse ISO-8601 date/timestamp string into a timezone-aware UTC datetime (Py 3.9+ safe)."""
    text = value.strip()
    if not text:
        return None
    m = RE_ISO_TS.match(text)
    if not m:
        return None
    date_part, time_part, frac_part, tz_part = m.groups()
    if time_part is None:
        try:
            dt = datetime.strptime(date_part, "%Y-%m-%d")
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    micro = 0
    if frac_part:
        padded = (frac_part + "000000")[:6]
        micro = int(padded)

    tz: timezone = timezone.utc
    if tz_part and tz_part.upper() != "Z":
        sign = 1 if tz_part[0] == "+" else -1
        tz_digits = tz_part[1:].replace(":", "")
        if len(tz_digits) != 4:
            return None
        hours = int(tz_digits[:2])
        mins = int(tz_digits[2:])
        tz = timezone(timedelta(minutes=sign * (hours * 60 + mins)))

    try:
        base = datetime.strptime(f"{date_part}T{time_part}", "%Y-%m-%dT%H:%M:%S")
        dt = base.replace(microsecond=micro, tzinfo=tz)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def parse_since_spec(spec: str, now: Optional[datetime] = None) -> datetime:
    """Parse --since specification (<N>m, <N>h, <N>d, YYYY-MM-DD, or ISO-8601)."""
    text = spec.strip()
    if not text:
        raise UsageError("--since value cannot be empty")
    now_utc = now if now is not None else datetime.now(timezone.utc)

    rel = RE_SINCE_REL.match(text)
    if rel:
        amount = int(rel.group(1))
        unit = rel.group(2).lower()
        if unit == "m":
            return now_utc - timedelta(minutes=amount)
        if unit == "h":
            return now_utc - timedelta(hours=amount)
        if unit == "d":
            return now_utc - timedelta(days=amount)

    dt = parse_iso_timestamp(text)
    if dt is not None:
        return dt

    raise UsageError(
        f"Invalid --since value '{spec}'. Expected <N>m, <N>h, <N>d, YYYY-MM-DD, or ISO-8601 timestamp."
    )


def safe_walk(root: Path) -> Iterable[Tuple[Path, List[str], List[str]]]:
    """Walk directory tree following symlinks safely without infinite loops."""
    if not root.exists() or not root.is_dir():
        return
    visited: Set[Tuple[int, int]] = set()
    try:
        st = os.stat(root)
        visited.add((st.st_dev, st.st_ino))
    except OSError:
        return

    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        kept_dirs: List[str] = []
        for d in sorted(dirnames):
            full = os.path.join(dirpath, d)
            try:
                st = os.stat(full)
            except OSError:
                continue
            key = (st.st_dev, st.st_ino)
            if key not in visited:
                visited.add(key)
                kept_dirs.append(d)
        dirnames[:] = kept_dirs
        yield Path(dirpath), kept_dirs, sorted(filenames)


# ---------------------------------------------------------------------------
# YAML Frontmatter & Skill Discovery
# ---------------------------------------------------------------------------


def _parse_yaml_scalar(raw: str) -> Optional[str]:
    """Parse a single-line YAML scalar with quotes and inline comments (stdlib only)."""
    val = raw.strip()
    if not val:
        return None

    if val[0] == '"':
        out: List[str] = []
        i = 1
        escaped = False
        while i < len(val):
            ch = val[i]
            if escaped:
                if ch == "n":
                    out.append("\n")
                elif ch == "t":
                    out.append("\t")
                else:
                    out.append(ch)
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                result = "".join(out).strip()
                return result if result else None
            else:
                out.append(ch)
            i += 1
        # Unclosed quote: fallback gracefully
        result = "".join(out).strip()
        return result if result else None

    if val[0] == "'":
        out = []
        i = 1
        while i < len(val):
            ch = val[i]
            if ch == "'":
                if i + 1 < len(val) and val[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                result = "".join(out).strip()
                return result if result else None
            out.append(ch)
            i += 1
        result = "".join(out).strip()
        return result if result else None

    # Unquoted scalar: strip inline comment (# at start or preceded by whitespace).
    if val.startswith("#"):
        return None
    for idx, ch in enumerate(val):
        if ch == "#" and idx > 0 and val[idx - 1] in (" ", "\t"):
            val = val[:idx]
            break
    val = val.strip()
    if not val or val.lower() in ("null", "~"):
        return None
    return val


def parse_skill_frontmatter(text: str) -> Dict[str, Optional[str]]:
    """Extract top-level YAML frontmatter key/value pairs from SKILL.md text."""
    # Strip optional UTF-8 BOM and normalize line endings.
    if text.startswith("\ufeff"):
        text = text[1:]
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}

    end_idx: Optional[int] = None
    for i in range(1, len(lines)):
        stripped = lines[i].strip()
        if stripped in ("---", "..."):
            end_idx = i
            break
    if end_idx is None:
        return {}

    data: Dict[str, Optional[str]] = {}
    for line in lines[1:end_idx]:
        if not line or line[0] in (" ", "\t"):
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = RE_YAML_KV.match(line)
        if not m:
            continue
        key = m.group(1).strip().lower()
        val = _parse_yaml_scalar(m.group(2))
        data[key] = val
    return data


def _infer_plugin_name(skill_path: Path, plugins_root: Path) -> Optional[str]:
    """Infer plugin namespace for a SKILL.md under a plugins directory."""
    # 1. Check ancestor directories up to plugins_root for .claude-plugin/plugin.json
    cur = skill_path.parent
    try:
        root_resolved = plugins_root.resolve()
    except OSError:
        root_resolved = plugins_root

    while True:
        manifest = cur / ".claude-plugin" / "plugin.json"
        if manifest.is_file():
            try:
                raw = json.loads(manifest.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw, dict) and isinstance(raw.get("name"), str) and raw["name"].strip():
                    return raw["name"].strip()
            except (OSError, json.JSONDecodeError):
                pass
        try:
            if cur.resolve() == root_resolved or cur == cur.parent:
                break
        except OSError:
            if cur == plugins_root or cur == cur.parent:
                break
        cur = cur.parent

    # 2. Heuristic from path components relative to plugins_root
    try:
        rel_parts = skill_path.relative_to(plugins_root).parts
    except ValueError:
        return None

    # e.g. (<plugin>, "skills", <skill>, "SKILL.md")
    # or ("cache", <marketplace>, <plugin>, <version>, "skills", <skill>, "SKILL.md")
    # or ("marketplaces", <marketplace>, "plugins", <plugin>, "skills", <skill>, "SKILL.md")
    lower_parts = [p.lower() for p in rel_parts]
    if "skills" in lower_parts:
        s_idx = lower_parts.index("skills")
        if s_idx >= 1:
            candidate = rel_parts[s_idx - 1]
            if RE_SEMVER.match(candidate) and s_idx >= 2:
                return rel_parts[s_idx - 2]
            if candidate.lower() not in ("plugins", "cache", "marketplaces"):
                return candidate
    if len(rel_parts) >= 3 and rel_parts[0].lower() not in ("cache", "marketplaces", "skills"):
        return rel_parts[0]
    return None


class SkillRegistry:
    """In-memory index of discovered SKILL.md files with priority resolution."""

    def __init__(self) -> None:
        self._by_full: Dict[str, SkillDef] = {}
        self._by_bare: Dict[str, List[SkillDef]] = {}
        self._scanned_roots: Set[Tuple[str, int, bool]] = set()

    def register(self, skill: SkillDef) -> None:
        full_key = skill.full_name.lower()
        existing = self._by_full.get(full_key)
        if existing is None or skill.priority >= existing.priority:
            self._by_full[full_key] = skill

        bare_keys = {skill.bare_name.lower(), skill.path.parent.name.lower()}
        for bk in bare_keys:
            if not bk:
                continue
            bucket = self._by_bare.setdefault(bk, [])
            # Replace if same path, else append
            replaced = False
            for idx, item in enumerate(bucket):
                if item.path == skill.path:
                    bucket[idx] = skill
                    replaced = True
                    break
            if not replaced:
                bucket.append(skill)
            bucket.sort(key=lambda s: s.priority, reverse=True)

    def scan_dir(self, root: Path, priority: int, is_plugins_root: bool = False) -> None:
        try:
            key = (os.path.realpath(str(root)), priority, is_plugins_root)
        except OSError:
            key = (str(root), priority, is_plugins_root)
        if key in self._scanned_roots:
            return
        self._scanned_roots.add(key)

        if not root.exists():
            return
        if root.is_file() and root.name == "SKILL.md":
            self._load_skill_file(root, priority, plugins_root=root.parent if is_plugins_root else None)
            return
        if not root.is_dir():
            return

        for dirpath, _dirnames, filenames in safe_walk(root):
            if "SKILL.md" in filenames:
                skill_file = dirpath / "SKILL.md"
                self._load_skill_file(
                    skill_file,
                    priority,
                    plugins_root=root if is_plugins_root else None,
                )

    def _load_skill_file(
        self,
        skill_file: Path,
        priority: int,
        plugins_root: Optional[Path] = None,
    ) -> None:
        try:
            content = skill_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        fm = parse_skill_frontmatter(content)
        raw_name = fm.get("name") or skill_file.parent.name
        if not raw_name:
            return
        raw_name = raw_name.strip().lstrip("/")
        plugin: Optional[str] = None
        if ":" in raw_name:
            plugin = raw_name.split(":", 1)[0].strip() or None
        elif plugins_root is not None:
            plugin = _infer_plugin_name(skill_file, plugins_root)

        skill_def = SkillDef(
            name=raw_name,
            path=skill_file,
            model=fm.get("model"),
            effort=fm.get("effort"),
            context=fm.get("context"),
            agent=fm.get("agent"),
            plugin=plugin,
            priority=priority,
        )
        self.register(skill_def)

    def scan_project(self, project_path: Path) -> None:
        self.scan_dir(project_path / ".claude" / "skills", priority=30, is_plugins_root=False)
        self.scan_dir(project_path / ".agents" / "skills", priority=25, is_plugins_root=False)

    def resolve(self, skill_name: str) -> Optional[SkillDef]:
        key = skill_name.strip().lstrip("/").lower()
        if not key:
            return None
        if key in self._by_full:
            return self._by_full[key]
        if ":" in key:
            prefix, bare = key.split(":", 1)
            candidates = self._by_bare.get(bare, [])
            for cand in candidates:
                if cand.plugin and cand.plugin.lower() == prefix:
                    return cand
            if candidates:
                return candidates[0]
            return None
        candidates = self._by_bare.get(key, [])
        if candidates:
            return candidates[0]
        return None

    def is_known(self, skill_name: str) -> bool:
        return self.resolve(skill_name) is not None


# ---------------------------------------------------------------------------
# Model & Effort Matching
# ---------------------------------------------------------------------------


def model_matches(declared: str, served: str) -> bool:
    """Match a declared skill model pin against a served model ID.

    - Short family aliases (haiku, sonnet, opus, fable): case-insensitive family token match.
    - Exact/dated IDs (anything else, e.g. containing '-' or digits): exact case-insensitive match.
    """
    dec = declared.strip().lower()
    srv = served.strip().lower()
    if not dec or not srv:
        return False

    if dec in FAMILY_ALIASES:
        pattern = rf"(?:^|[^a-z0-9]){re.escape(dec)}(?:[^a-z0-9]|$)"
        return re.search(pattern, srv) is not None

    return srv == dec


def skill_filter_matches(receipt_skill: str, filter_name: str) -> bool:
    """Match --skill filter by exact full name or suffix after 'plugin:'."""
    target = filter_name.strip().lstrip("/").lower()
    actual = receipt_skill.strip().lstrip("/").lower()
    if not target:
        return True
    if actual == target:
        return True
    if ":" in actual and actual.split(":", 1)[1] == target:
        return True
    return False


# ---------------------------------------------------------------------------
# Transcript Record Helpers (JSONL & stream-json)
# ---------------------------------------------------------------------------


def _is_recognized_claude_record(obj: Any) -> bool:
    """Return True if a parsed JSON object matches Claude Code JSONL or stream-json schema."""
    if not isinstance(obj, dict):
        return False
    rec_type = obj.get("type")
    if not isinstance(rec_type, str):
        return False

    if rec_type in ("user", "assistant"):
        return isinstance(obj.get("message"), dict)
    if rec_type == "result":
        return any(k in obj for k in ("modelUsage", "subtype", "session_id", "total_cost_usd", "num_turns"))
    if rec_type == "system":
        return any(k in obj for k in ("subtype", "cwd", "session_id", "sessionId", "content", "uuid"))
    if rec_type in ("summary", "progress", "file-history-snapshot", "queue-operation", "pr-link"):
        return any(k in obj for k in ("sessionId", "uuid", "snapshot", "summary", "operation", "data", "leafUuid"))
    return False


def _extract_effort(record: Dict[str, Any], message: Dict[str, Any]) -> Optional[str]:
    """Extract an explicit effort string if recorded; never infer or guess."""
    candidates: List[Any] = [
        message.get("effort"),
        record.get("effort"),
        message.get("thinking_effort"),
        record.get("thinking_effort"),
        message.get("reasoning_effort"),
        record.get("reasoning_effort"),
    ]
    for container in (message, record):
        meta = container.get("metadata")
        if isinstance(meta, dict):
            candidates.append(meta.get("effort"))
        out_cfg = container.get("output_config")
        if isinstance(out_cfg, dict):
            candidates.append(out_cfg.get("effort"))
        t_meta = container.get("thinkingMetadata")
        if isinstance(t_meta, dict):
            candidates.append(t_meta.get("effort"))
        thinking = container.get("thinking")
        if isinstance(thinking, dict):
            candidates.append(thinking.get("effort"))

    for val in candidates:
        if isinstance(val, str):
            cleaned = val.strip().lower()
            if cleaned:
                return cleaned
    return None


def _extract_user_text_and_flags(record: Dict[str, Any]) -> Tuple[str, bool, bool]:
    """Return (text, is_tool_result_only, is_meta_or_wrapper) for a 'user' record."""
    if record.get("isMeta") is True:
        return "", False, True
    if record.get("isCompactSummary") is True or record.get("isVisibleInTranscriptOnly") is True:
        return "", False, True

    msg = record.get("message")
    if not isinstance(msg, dict):
        return "", False, True

    content = msg.get("content")
    if isinstance(content, str):
        text = content
        if not text.strip():
            return "", False, True
        if RE_WRAPPER_TAGS.match(text):
            return "", False, True
        return text, False, False

    if isinstance(content, list):
        has_tool_result = False
        text_parts: List[str] = []
        has_non_tool_block = False
        for block in content:
            if isinstance(block, dict):
                btype = block.get("type")
                if btype == "tool_result":
                    has_tool_result = True
                elif btype == "text" and isinstance(block.get("text"), str):
                    t = block["text"]
                    if t.strip():
                        text_parts.append(t)
                        has_non_tool_block = True
                elif btype is not None:
                    has_non_tool_block = True
            elif isinstance(block, str) and block.strip():
                text_parts.append(block)
                has_non_tool_block = True

        if has_tool_result:
            # Any user message carrying tool_result blocks is a tool-result carrier,
            # NOT a genuine human prompt turn.
            return "", True, False

        joined = "\n".join(text_parts)
        if not has_non_tool_block and not joined.strip():
            return "", False, True
        if joined.strip() and RE_WRAPPER_TAGS.match(joined):
            return "", False, True
        return joined, False, False

    return "", False, True


def _detect_slash_invocation(
    text: str,
    registry: SkillRegistry,
) -> Tuple[Optional[str], bool]:
    """Check user text for a slash-command skill invocation.

    Returns (skill_name_or_None, is_builtin_command).
    """
    m_tag = RE_COMMAND_NAME.search(text)
    if m_tag:
        cmd = m_tag.group(1).strip().lstrip("/")
        if not cmd:
            return None, False
        if cmd.lower() in BUILTIN_COMMANDS and not registry.is_known(cmd):
            return None, True
        return cmd, False

    stripped = text.lstrip()
    m_lead = RE_LEADING_SLASH.match(stripped)
    if m_lead:
        cmd = m_lead.group(1).strip()
        if cmd.lower() in BUILTIN_COMMANDS and not registry.is_known(cmd):
            return None, True
        if registry.is_known(cmd):
            return cmd, False

    return None, False


def _extract_skill_tool_calls(message: Dict[str, Any]) -> List[Tuple[str, Optional[str]]]:
    """Return list of (skill_name, tool_use_id) for Skill tool_use blocks in an assistant message."""
    content = message.get("content")
    if not isinstance(content, list):
        return []
    found: List[Tuple[str, Optional[str]]] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "tool_use":
            continue
        if block.get("name") != "Skill":
            continue
        inp = block.get("input")
        if not isinstance(inp, dict):
            continue
        raw_skill = inp.get("skill") or inp.get("name")
        if isinstance(raw_skill, str) and raw_skill.strip():
            tool_id = block.get("id") if isinstance(block.get("id"), str) else None
            found.append((raw_skill.strip().lstrip("/"), tool_id))
    return found


def _extract_agent_ids_from_record(record: Dict[str, Any]) -> Set[str]:
    """Extract any subagent IDs referenced in a main-session record (e.g. toolUseResult)."""
    ids: Set[str] = set()
    for key in ("agentId", "subagentId"):
        val = record.get(key)
        if isinstance(val, str) and val.strip():
            ids.add(val.strip())
    tur = record.get("toolUseResult")
    if isinstance(tur, dict):
        for key in ("agentId", "subagentId"):
            val = tur.get(key)
            if isinstance(val, str) and val.strip():
                ids.add(val.strip())
    return ids


def _extract_tool_use_ids(message: Dict[str, Any]) -> Set[str]:
    """Return all tool_use IDs emitted in an assistant message."""
    ids: Set[str] = set()
    content = message.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                tid = block.get("id")
                if isinstance(tid, str) and tid.strip():
                    ids.add(tid.strip())
    return ids


def _is_valid_served_model(model: Any) -> bool:
    if not isinstance(model, str):
        return False
    m = model.strip()
    if not m or m.lower() == "<synthetic>":
        return False
    return True


# ---------------------------------------------------------------------------
# Subagent Parsing & Linking
# ---------------------------------------------------------------------------


def parse_subagent_jsonl(path: Path, warnings: List[str]) -> Optional[SubagentData]:
    """Parse a subagent JSONL file for model/effort turns and parent linkage metadata."""
    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        warnings.append(f"Could not read subagent file {shorten_path(path)}")
        return None

    data = SubagentData(path=path)
    bad_lines = 0
    last_dedup_key: Optional[Tuple[str, str]] = None

    for line in raw_text.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            bad_lines += 1
            continue
        if not isinstance(obj, dict):
            continue

        if data.session_id is None:
            sid = obj.get("sessionId") or obj.get("session_id")
            if isinstance(sid, str) and sid.strip():
                data.session_id = sid.strip()

        for k in ("agentId", "subagentId"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                data.agent_ids.add(v.strip())

        for k in ("parentUuid", "parentToolUseId", "parent_tool_use_id", "sourceToolUseId"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                cleaned = v.strip()
                data.parent_uuids.add(cleaned)
                if data.first_parent_uuid is None:
                    data.first_parent_uuid = cleaned

        for k in ("skill", "skillName"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                data.skill_hints.add(v.strip().lstrip("/").lower())

        ts = obj.get("timestamp")
        if isinstance(ts, str) and ts.strip() and data.first_timestamp is None:
            data.first_timestamp = ts.strip()

        if obj.get("type") == "assistant" and isinstance(obj.get("message"), dict):
            msg = obj["message"]
            model = msg.get("model")
            effort = _extract_effort(obj, msg)
            req_id = obj.get("requestId")
            msg_id = msg.get("id")
            dedup_key = (
                (req_id, msg_id)
                if isinstance(req_id, str) and req_id and isinstance(msg_id, str) and msg_id
                else None
            )
            if dedup_key is not None and dedup_key == last_dedup_key:
                # Same streaming API turn split across multiple JSONL records
                if effort and data.turns and data.turns[-1].effort is None:
                    data.turns[-1].effort = effort
                continue
            if _is_valid_served_model(model):
                data.turns.append(
                    TurnSample(
                        model=model.strip(),
                        effort=effort,
                        timestamp=ts.strip() if isinstance(ts, str) and ts.strip() else None,
                    )
                )
                last_dedup_key = dedup_key

    # Also use filename stem (e.g. agent-abc123) as a candidate agent_id
    stem = path.stem
    if stem:
        data.agent_ids.add(stem)
        if stem.startswith("agent-"):
            data.agent_ids.add(stem[len("agent-"):])

    if bad_lines > 0:
        warnings.append(f"Skipped {bad_lines} malformed JSON line(s) in {shorten_path(path)}")

    return data


def _find_associated_subagent_files(transcript_path: Path) -> List[Tuple[Path, bool]]:
    """Find subagent JSONL files associated with a main session transcript.

    Returns list of (subagent_path, is_session_specific_dir).
    """
    results: List[Tuple[Path, bool]] = []
    seen: Set[str] = set()

    # 1. <parent>/<session-stem>/subagents/*.jsonl (exact session directory)
    session_sub = transcript_path.parent / transcript_path.stem / "subagents"
    if session_sub.is_dir():
        for child in sorted(session_sub.iterdir()):
            if child.is_file() and child.suffix == ".jsonl":
                real = os.path.realpath(str(child))
                if real not in seen:
                    seen.add(real)
                    results.append((child, True))

    # 2. <parent>/subagents/*.jsonl (shared project directory)
    sibling_sub = transcript_path.parent / "subagents"
    if sibling_sub.is_dir():
        for child in sorted(sibling_sub.iterdir()):
            if child.is_file() and child.suffix == ".jsonl":
                real = os.path.realpath(str(child))
                if real not in seen:
                    seen.add(real)
                    results.append((child, False))

    return results


def _link_subagents_to_runs(
    runs: List[RawSkillRun],
    subagents: List[Tuple[SubagentData, bool]],
    main_session_id: Optional[str],
    all_main_uuids: Set[str],
    registry: SkillRegistry,
) -> None:
    """Link parsed subagent transcripts to their triggering skill runs."""
    if not runs or not subagents:
        return

    for sub, is_session_specific in subagents:
        if not sub.turns:
            continue

        # If from shared subagents dir and session_id explicitly mismatches, skip
        if (
            not is_session_specific
            and main_session_id
            and sub.session_id
            and sub.session_id != main_session_id
        ):
            continue

        matched_run: Optional[RawSkillRun] = None

        # Priority 1: parentUuid / tool_use_id / agentId exact linkage
        for run in runs:
            if (run.related_uuids & sub.parent_uuids) or (run.related_agent_ids & sub.agent_ids):
                matched_run = run
                break

        # Priority 2: explicit skill hint in subagent metadata
        if matched_run is None and sub.skill_hints:
            for run in runs:
                r_low = run.skill.lower()
                r_bare = r_low.split(":", 1)[1] if ":" in r_low else r_low
                if r_low in sub.skill_hints or r_bare in sub.skill_hints:
                    matched_run = run
                    break

        # Priority 3: context: fork skill (or 0-turn skill) in the same session
        can_fallback = is_session_specific or (
            main_session_id is not None and sub.session_id == main_session_id
        )
        if not can_fallback and sub.session_id is None:
            # Shared subagents dir without sessionId: allow fallback only if its root
            # parentUuid isn't pointing to a different session's UUID.
            if sub.first_parent_uuid is None or sub.first_parent_uuid in all_main_uuids:
                can_fallback = True

        if matched_run is None and can_fallback:
            fork_candidates: List[RawSkillRun] = []
            for run in runs:
                sdef = registry.resolve(run.skill)
                is_fork = bool(sdef and sdef.context and sdef.context.strip().lower() == "fork")
                if is_fork:
                    fork_candidates.append(run)
            if not fork_candidates and (
                is_session_specific or (main_session_id and sub.session_id == main_session_id)
            ):
                fork_candidates = [r for r in runs if not r.main_turns]

            if len(fork_candidates) == 1:
                matched_run = fork_candidates[0]
            elif len(fork_candidates) > 1:
                sub_dt = parse_iso_timestamp(sub.first_timestamp) if sub.first_timestamp else None
                if sub_dt is not None:
                    prior = [
                        r
                        for r in fork_candidates
                        if r.timestamp and (parse_iso_timestamp(r.timestamp) or sub_dt) <= sub_dt
                    ]
                    matched_run = prior[-1] if prior else fork_candidates[0]
                else:
                    matched_run = fork_candidates[-1]

        if matched_run is not None:
            matched_run.subagent_turns.extend(sub.turns)


# ---------------------------------------------------------------------------
# Main Transcript JSONL Parser (Session JSONL + Headless stream-json)
# ---------------------------------------------------------------------------


def parse_transcript_jsonl(
    path: Path,
    registry: SkillRegistry,
    warnings: List[str],
    is_explicit: bool,
    project_filter: Optional[Path] = None,
    include_subagents: bool = True,
) -> List[RawSkillRun]:
    """Parse a Claude Code session JSONL or headless stream-json file."""
    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
        file_mtime = path.stat().st_mtime
    except OSError as exc:
        if is_explicit:
            raise UsageError(f"Cannot read transcript {shorten_path(path)}: {exc.strerror or exc}")
        warnings.append(f"Could not read transcript {shorten_path(path)}")
        return []

    non_empty_lines = 0
    bad_json_lines = 0
    recognized_records = 0
    records: List[Dict[str, Any]] = []

    for line in raw_text.splitlines():
        if not line.strip():
            continue
        non_empty_lines += 1
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            bad_json_lines += 1
            continue
        if _is_recognized_claude_record(obj):
            recognized_records += 1
            records.append(obj)

    if non_empty_lines == 0:
        return []

    if recognized_records == 0:
        msg = (
            f"Unrecognized transcript schema in {shorten_path(path)}: "
            f"0 recognizable Claude Code JSONL records found."
        )
        if is_explicit:
            raise SchemaError(msg)
        warnings.append(msg)
        return []

    if bad_json_lines > 0:
        warnings.append(
            f"Skipped {bad_json_lines} malformed JSON line(s) in {shorten_path(path)}"
        )

    # Pass 1: discover session-level metadata (cwd, version, sessionId, init model)
    session_cwd: Optional[str] = None
    claude_version: Optional[str] = None
    session_id: Optional[str] = None
    init_model: Optional[str] = None

    for rec in records:
        if session_cwd is None:
            cwd_val = rec.get("cwd")
            if isinstance(cwd_val, str) and cwd_val.strip():
                session_cwd = cwd_val.strip()
        if claude_version is None:
            ver_val = rec.get("version") or rec.get("claude_code_version")
            if isinstance(ver_val, str) and ver_val.strip():
                claude_version = ver_val.strip()
        if session_id is None:
            sid_val = rec.get("sessionId") or rec.get("session_id")
            if isinstance(sid_val, str) and sid_val.strip():
                session_id = sid_val.strip()
        if init_model is None and rec.get("type") == "system" and _is_valid_served_model(rec.get("model")):
            init_model = rec["model"].strip()

    # Check --project filter before processing turns
    if project_filter is not None:
        if not _transcript_matches_project(path, session_cwd, project_filter):
            return []

    # Discover project-local skills from transcript cwd if available
    if session_cwd:
        cwd_path = Path(session_cwd)
        if cwd_path.is_dir():
            registry.scan_project(cwd_path)

    # Pass 2: walk records to extract skill invocations and turn attributions
    runs: List[RawSkillRun] = []
    active_run: Optional[RawSkillRun] = None
    non_skill_model_counts: Counter[str] = Counter()
    all_model_first: Optional[str] = None
    all_main_uuids: Set[str] = set()
    trigger_msg_id: Optional[str] = None
    last_dedup_key: Optional[Tuple[str, str]] = None
    last_ts: Optional[str] = None
    result_model_usage: Optional[Dict[str, Any]] = None

    for rec in records:
        rec_type = rec.get("type")
        ts_val = rec.get("timestamp")
        if isinstance(ts_val, str) and ts_val.strip():
            last_ts = ts_val.strip()
        rec_ts = ts_val.strip() if isinstance(ts_val, str) and ts_val.strip() else None
        rec_uuid = rec.get("uuid") if isinstance(rec.get("uuid"), str) else None
        if rec_uuid:
            all_main_uuids.add(rec_uuid)

        if rec_type == "user":
            if active_run is not None:
                if rec_uuid:
                    active_run.related_uuids.add(rec_uuid)
                active_run.related_agent_ids.update(_extract_agent_ids_from_record(rec))

            text, is_tool_result, is_meta_or_wrapper = _extract_user_text_and_flags(rec)
            if is_tool_result or is_meta_or_wrapper:
                # Tool results and meta/wrapper records do NOT close an active skill window
                continue

            slash_skill, is_builtin = _detect_slash_invocation(text, registry)
            if slash_skill is not None:
                active_run = RawSkillRun(
                    skill=slash_skill,
                    source="slash-command",
                    timestamp=rec_ts or last_ts,
                    transcript_path=path,
                    file_mtime=file_mtime,
                    claude_version=claude_version,
                    cwd=session_cwd,
                )
                if rec_uuid:
                    active_run.related_uuids.add(rec_uuid)
                runs.append(active_run)
                trigger_msg_id = None
                last_dedup_key = None
            elif is_builtin:
                # Built-in slash command ends previous skill window without opening a new one
                active_run = None
                trigger_msg_id = None
            else:
                # Genuine human user turn cleanly terminates any active skill window
                active_run = None
                trigger_msg_id = None

        elif rec_type == "assistant":
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue

            model_raw = msg.get("model")
            served_model = model_raw.strip() if _is_valid_served_model(model_raw) else None
            effort = _extract_effort(rec, msg)
            req_id = rec.get("requestId")
            msg_id = msg.get("id")
            if served_model and all_model_first is None:
                all_model_first = served_model

            skill_calls = _extract_skill_tool_calls(msg)
            if skill_calls:
                # If a prior skill was already active and this turn invoked another skill,
                # attribute this turn to the prior skill before switching.
                if active_run is not None and served_model is not None:
                    dedup_key = (
                        (req_id, msg_id)
                        if isinstance(req_id, str) and req_id and isinstance(msg_id, str) and msg_id
                        else None
                    )
                    if dedup_key is None or dedup_key != last_dedup_key:
                        active_run.main_turns.append(
                            TurnSample(model=served_model, effort=effort, timestamp=rec_ts)
                        )
                        last_dedup_key = dedup_key
                elif served_model is not None:
                    non_skill_model_counts[served_model] += 1

                # Open skill run(s) for Skill tool call(s)
                for skill_name, tool_id in skill_calls:
                    active_run = RawSkillRun(
                        skill=skill_name,
                        source="skill-tool",
                        timestamp=rec_ts or last_ts,
                        transcript_path=path,
                        file_mtime=file_mtime,
                        claude_version=claude_version,
                        cwd=session_cwd,
                    )
                    if rec_uuid:
                        active_run.related_uuids.add(rec_uuid)
                    if tool_id:
                        active_run.related_uuids.add(tool_id)
                    runs.append(active_run)

                trigger_msg_id = msg_id if isinstance(msg_id, str) and msg_id else None
                last_dedup_key = (
                    (req_id, msg_id)
                    if isinstance(req_id, str) and req_id and isinstance(msg_id, str) and msg_id
                    else None
                )
                continue

            # Regular assistant turn (not calling Skill tool)
            if active_run is not None:
                if rec_uuid:
                    active_run.related_uuids.add(rec_uuid)
                active_run.related_uuids.update(_extract_tool_use_ids(msg))
                active_run.related_agent_ids.update(_extract_agent_ids_from_record(rec))

                # Skip continuation blocks from the exact same message that triggered Skill
                if trigger_msg_id and isinstance(msg_id, str) and msg_id == trigger_msg_id:
                    continue

                dedup_key = (
                    (req_id, msg_id)
                    if isinstance(req_id, str) and req_id and isinstance(msg_id, str) and msg_id
                    else None
                )
                if dedup_key is not None and dedup_key == last_dedup_key:
                    if effort and active_run.main_turns and active_run.main_turns[-1].effort is None:
                        active_run.main_turns[-1].effort = effort
                    continue

                if served_model is not None:
                    # Inline subagent turn in stream-json (parent_tool_use_id)
                    parent_tu = rec.get("parent_tool_use_id") or rec.get("parentToolUseId")
                    sample = TurnSample(model=served_model, effort=effort, timestamp=rec_ts)
                    if isinstance(parent_tu, str) and parent_tu in active_run.related_uuids:
                        active_run.subagent_turns.append(sample)
                    else:
                        active_run.main_turns.append(sample)
                    if active_run.timestamp is None and rec_ts:
                        active_run.timestamp = rec_ts
                    last_dedup_key = dedup_key
            else:
                if served_model is not None:
                    non_skill_model_counts[served_model] += 1

        elif rec_type == "result":
            mu = rec.get("modelUsage")
            if isinstance(mu, dict) and mu:
                result_model_usage = mu

    # Fallback for minimal stream-json where only result.modelUsage carries served model(s)
    if result_model_usage and active_run is not None and not active_run.main_turns and not active_run.subagent_turns:
        for m_name in result_model_usage.keys():
            if _is_valid_served_model(m_name):
                active_run.main_turns.append(TurnSample(model=m_name.strip(), effort=None, timestamp=last_ts))

    # Determine session_model: dominant non-skill assistant model, else init_model, else first observed
    session_model: Optional[str] = None
    if non_skill_model_counts:
        session_model = non_skill_model_counts.most_common(1)[0][0]
    elif init_model:
        session_model = init_model
    elif all_model_first:
        session_model = all_model_first
    elif result_model_usage:
        for m_name in result_model_usage.keys():
            if _is_valid_served_model(m_name):
                session_model = m_name.strip()
                break

    for run in runs:
        run.session_model = session_model

    # Link associated subagent JSONL files (for context: fork & subagent runs)
    if include_subagents and runs and path.parent.name != "subagents":
        sub_files = _find_associated_subagent_files(path)
        parsed_subs: List[Tuple[SubagentData, bool]] = []
        for sub_path, is_session_specific in sub_files:
            sub_data = parse_subagent_jsonl(sub_path, warnings)
            if sub_data is not None:
                parsed_subs.append((sub_data, is_session_specific))
        _link_subagents_to_runs(runs, parsed_subs, session_id, all_main_uuids, registry)

    return runs


def _transcript_matches_project(
    transcript_path: Path,
    session_cwd: Optional[str],
    project_filter: Path,
) -> bool:
    """Return True if transcript belongs to project_filter."""
    proj_abs = os.path.abspath(os.path.expanduser(str(project_filter)))
    proj_real = os.path.realpath(proj_abs)
    proj_targets = {proj_abs.rstrip(os.sep), proj_real.rstrip(os.sep)}

    if session_cwd:
        cwd_abs = os.path.abspath(os.path.expanduser(session_cwd)).rstrip(os.sep)
        cwd_real = os.path.realpath(cwd_abs).rstrip(os.sep)
        for target in proj_targets:
            if cwd_abs == target or cwd_abs.startswith(target + os.sep):
                return True
            if cwd_real == target or cwd_real.startswith(target + os.sep):
                return True
        return False

    # Fallback when transcript has no cwd: match Claude Code's encoded project directory name
    parent_name = transcript_path.parent.name
    for target in proj_targets:
        encoded_slash = target.replace(os.sep, "-")
        encoded_non_alnum = re.sub(r"[^A-Za-z0-9-]", "-", target)
        if parent_name in (encoded_slash, encoded_non_alnum, os.path.basename(target)):
            return True
    return False


# ---------------------------------------------------------------------------
# Debug File Parser (--debug-file)
# ---------------------------------------------------------------------------


def parse_debug_file(
    path: Path,
    registry: SkillRegistry,
    warnings: List[str],
    is_explicit: bool,
) -> List[RawSkillRun]:
    """Parse a Claude Code --debug-file log for SkillTool loads and API model dispatches."""
    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
        file_mtime = path.stat().st_mtime
    except OSError as exc:
        if is_explicit:
            raise UsageError(f"Cannot read debug file {shorten_path(path)}: {exc.strerror or exc}")
        warnings.append(f"Could not read debug file {shorten_path(path)}")
        return []

    lines = raw_text.splitlines()
    non_empty = [ln for ln in lines if ln.strip()]
    if not non_empty:
        return []

    recognized_markers = sum(1 for ln in non_empty if RE_DEBUG_MARKER.search(ln))
    if recognized_markers == 0:
        msg = (
            f"Unrecognized debug log format in {shorten_path(path)}: "
            f"0 recognizable Claude Code debug markers ([DEBUG], [API:timing], SkillTool) found."
        )
        if is_explicit:
            raise SchemaError(msg)
        warnings.append(msg)
        return []

    runs: List[RawSkillRun] = []
    active_run: Optional[RawSkillRun] = None
    non_skill_models: Counter[str] = Counter()
    all_model_first: Optional[str] = None
    claude_version: Optional[str] = None

    for line in non_empty:
        ts_match = RE_DEBUG_TS.match(line)
        line_ts = ts_match.group(1) if ts_match else None

        if claude_version is None:
            ver_m = RE_DEBUG_VERSION.search(line)
            if ver_m:
                claude_version = ver_m.group(1)

        # 1. SkillTool load
        st_m = RE_DEBUG_SKILLTOOL.search(line)
        if st_m:
            skill_name = st_m.group(1).strip().lstrip("/")
            if skill_name:
                active_run = RawSkillRun(
                    skill=skill_name,
                    source="skill-tool",
                    timestamp=line_ts,
                    transcript_path=path,
                    file_mtime=file_mtime,
                    claude_version=claude_version,
                )
                runs.append(active_run)
                continue

        # 2. Slash command invocation in debug log
        cmd_m = RE_COMMAND_NAME.search(line) or RE_DEBUG_SLASH.search(line)
        if cmd_m:
            cmd_name = cmd_m.group(1).strip().lstrip("/")
            if cmd_name:
                if cmd_name.lower() in BUILTIN_COMMANDS and not registry.is_known(cmd_name):
                    active_run = None
                else:
                    active_run = RawSkillRun(
                        skill=cmd_name,
                        source="slash-command",
                        timestamp=line_ts,
                        transcript_path=path,
                        file_mtime=file_mtime,
                        claude_version=claude_version,
                    )
                    runs.append(active_run)
                continue

        # 3. API dispatch timing line
        api_m = RE_DEBUG_API_MODEL.search(line)
        if api_m:
            served_model = api_m.group(1).strip()
            if _is_valid_served_model(served_model):
                if all_model_first is None:
                    all_model_first = served_model
                eff_m = RE_DEBUG_API_EFFORT.search(line)
                effort = eff_m.group(1).strip().lower() if eff_m else None
                if active_run is not None:
                    active_run.main_turns.append(
                        TurnSample(model=served_model, effort=effort, timestamp=line_ts)
                    )
                    if active_run.timestamp is None and line_ts:
                        active_run.timestamp = line_ts
                else:
                    non_skill_models[served_model] += 1
            continue

        # 4. New human user turn boundary
        if RE_DEBUG_USER_TURN.search(line):
            active_run = None

    session_model: Optional[str] = None
    if non_skill_models:
        session_model = non_skill_models.most_common(1)[0][0]
    elif all_model_first:
        session_model = all_model_first

    for run in runs:
        run.session_model = session_model
        if run.claude_version is None:
            run.claude_version = claude_version

    return runs


# ---------------------------------------------------------------------------
# Evaluation & Receipt Construction
# ---------------------------------------------------------------------------


def evaluate_run(run: RawSkillRun, registry: SkillRegistry) -> Receipt:
    """Evaluate a raw skill run against discovered SKILL.md frontmatter."""
    sdef = registry.resolve(run.skill)
    source = run.source

    is_fork_skill = bool(sdef and sdef.context and sdef.context.strip().lower() == "fork")
    if run.subagent_turns:
        source = "subagent-fork"
        if is_fork_skill or not run.main_turns:
            turns = list(run.subagent_turns)
        else:
            turns = list(run.main_turns) + list(run.subagent_turns)
    else:
        turns = list(run.main_turns)

    served_models_counter: Counter[str] = Counter()
    served_efforts_counter: Counter[str] = Counter()
    for t in turns:
        if t.model:
            served_models_counter[t.model] += 1
        if t.effort:
            served_efforts_counter[t.effort] += 1

    total_turns = sum(served_models_counter.values())
    declared_model = sdef.model if sdef else None
    declared_effort = sdef.effort if sdef else None

    matched_turns = 0
    if sdef is None:
        model_verdict = "SKILL NOT FOUND"
        effort_verdict = "CANNOT VERIFY"
    elif declared_model is None and declared_effort is None:
        model_verdict = "NO PIN"
        effort_verdict = "NO PIN"
    else:
        # Model verdict
        if declared_model is None:
            model_verdict = "NO PIN"
        elif total_turns == 0:
            model_verdict = "NO TURNS"
        else:
            matched_turns = sum(
                count
                for m, count in served_models_counter.items()
                if model_matches(declared_model, m)
            )
            if matched_turns == total_turns:
                model_verdict = "APPLIED"
            elif matched_turns == 0:
                model_verdict = "NOT APPLIED"
            else:
                model_verdict = "PARTIAL"

        # Effort verdict (strictly never guess)
        if declared_effort is None:
            effort_verdict = "NO PIN"
        elif not served_efforts_counter:
            effort_verdict = "CANNOT VERIFY"
        else:
            dec_eff = declared_effort.strip().lower()
            total_eff = sum(served_efforts_counter.values())
            matched_eff = sum(
                count for e, count in served_efforts_counter.items() if e.lower() == dec_eff
            )
            if matched_eff == total_eff:
                effort_verdict = "APPLIED"
            elif matched_eff == 0:
                effort_verdict = "NOT APPLIED"
            else:
                effort_verdict = "PARTIAL"

    workaround: Optional[str] = None
    if model_verdict in MISMATCH_VERDICTS and source == "skill-tool":
        workaround = (
            f"Add `context: fork` with a model-pinned agent, "
            f"or invoke directly via `/{run.skill}`."
        )

    sort_ts = run.file_mtime
    if run.timestamp:
        parsed_dt = parse_iso_timestamp(run.timestamp)
        if parsed_dt is not None:
            sort_ts = parsed_dt.timestamp()

    return Receipt(
        skill=run.skill,
        timestamp=run.timestamp,
        source=source,
        session_model=run.session_model,
        claude_version=run.claude_version,
        declared_model=declared_model,
        declared_effort=declared_effort,
        served_models=dict(served_models_counter),
        matched_turns=matched_turns,
        total_turns=total_turns,
        model_verdict=model_verdict,
        effort_verdict=effort_verdict,
        served_efforts=dict(served_efforts_counter),
        workaround=workaround,
        transcript=shorten_path(run.transcript_path),
        sort_ts=sort_ts,
    )


def compute_summary(receipts: Sequence[Receipt]) -> Dict[str, int]:
    """Build top-level summary counters matching the documented JSON schema."""
    summary = {
        "total": len(receipts),
        "applied": 0,
        "not_applied": 0,
        "partial": 0,
        "no_pin": 0,
        "skill_not_found": 0,
        "no_turns": 0,
    }
    for r in receipts:
        mv = r.model_verdict
        if mv == "APPLIED":
            summary["applied"] += 1
        elif mv == "NOT APPLIED":
            summary["not_applied"] += 1
        elif mv == "PARTIAL":
            summary["partial"] += 1
        elif mv == "SKILL NOT FOUND":
            summary["skill_not_found"] += 1
        elif mv == "NO TURNS":
            summary["no_turns"] += 1
        elif mv == "NO PIN":
            if r.effort_verdict == "NO PIN":
                summary["no_pin"] += 1
            elif r.effort_verdict == "APPLIED":
                summary["applied"] += 1
            elif r.effort_verdict == "NOT APPLIED":
                summary["not_applied"] += 1
            elif r.effort_verdict == "PARTIAL":
                summary["partial"] += 1
    return summary


# ---------------------------------------------------------------------------
# Output Formatting (text, markdown, json)
# ---------------------------------------------------------------------------


def _format_served_models(served: Dict[str, int]) -> str:
    if not served:
        return "none"
    return ", ".join(f"{model} ({count})" for model, count in served.items())


def _format_declared(r: Receipt) -> str:
    parts: List[str] = []
    if r.declared_model:
        parts.append(f"model: {r.declared_model}")
    if r.declared_effort:
        parts.append(f"effort: {r.declared_effort}")
    return ", ".join(parts) if parts else "none"


def _format_effort_display(r: Receipt) -> str:
    if r.effort_verdict == "CANNOT VERIFY":
        if r.declared_effort:
            return "cannot verify (not recorded in transcript)"
        return "cannot verify"
    if r.effort_verdict == "NO PIN":
        return "NO PIN"
    eff_str = ", ".join(f"{e} ({c})" for e, c in r.served_efforts.items())
    return f"{r.effort_verdict} ({eff_str})" if eff_str else r.effort_verdict


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_json(receipts: Sequence[Receipt], warnings: Sequence[str]) -> str:
    payload = {
        "tool": TOOL_NAME,
        "version": VERSION,
        "summary": compute_summary(receipts),
        "warnings": list(warnings),
        "receipts": [r.to_dict() for r in receipts],
    }
    return json.dumps(payload, indent=2) + "\n"


def render_text(
    receipts: Sequence[Receipt],
    warnings: Sequence[str],
    hidden_no_pin: int = 0,
) -> str:
    summary = compute_summary(receipts)
    lines: List[str] = [
        f"Skill Receipts v{VERSION}",
        (
            f"Summary: {summary['total']} total | "
            f"{summary['applied']} applied | "
            f"{summary['not_applied']} not applied | "
            f"{summary['partial']} partial | "
            f"{summary['no_turns']} no turns | "
            f"{summary['skill_not_found']} skill not found"
            + (f" | {summary['no_pin']} no pin" if summary["no_pin"] else "")
        ),
    ]

    if not receipts:
        lines.append("")
        lines.append("No matching skill runs found.")
    else:
        for r in receipts:
            lines.append("")
            ts_part = f" @ {r.timestamp}" if r.timestamp else ""
            ver_part = f" | Claude {r.claude_version}" if r.claude_version else ""
            lines.append(f"[{r.model_verdict}] {r.skill} ({r.source}{ts_part}{ver_part})")
            lines.append(f"  Declared:   {_format_declared(r)}")
            if r.total_turns > 0 and r.declared_model:
                turns_desc = f"{r.matched_turns}/{r.total_turns} matched"
            else:
                turns_desc = f"{r.total_turns} turn(s)"
            lines.append(f"  Served:     {_format_served_models(r.served_models)} [{turns_desc}]")
            if r.session_model:
                lines.append(f"  Session:    {r.session_model}")
            if r.declared_effort or r.effort_verdict != "NO PIN":
                lines.append(f"  Effort:     {_format_effort_display(r)}")
            if r.workaround:
                lines.append(f"  Workaround: {r.workaround}")
            lines.append(f"  Transcript: {r.transcript}")

    if hidden_no_pin > 0:
        lines.append("")
        lines.append(
            f"Note: {hidden_no_pin} unpinned skill run(s) (NO PIN) hidden; pass --all to include."
        )

    if warnings:
        lines.append("")
        lines.append("Warnings:")
        for w in warnings:
            lines.append(f"  - {w}")

    return "\n".join(lines) + "\n"


def render_markdown(
    receipts: Sequence[Receipt],
    warnings: Sequence[str],
    hidden_no_pin: int = 0,
) -> str:
    summary = compute_summary(receipts)
    lines: List[str] = [
        f"## Skill Receipts (v{VERSION})",
        "",
        (
            f"**Summary:** {summary['total']} total | "
            f"{summary['applied']} applied | "
            f"{summary['not_applied']} not applied | "
            f"{summary['partial']} partial | "
            f"{summary['no_turns']} no turns | "
            f"{summary['skill_not_found']} skill not found"
            + (f" | {summary['no_pin']} no pin" if summary["no_pin"] else "")
        ),
        "",
    ]

    if not receipts:
        lines.append("_No matching skill runs found._")
    else:
        lines.append(
            "| Skill | Source | Declared | Served | Turns | Model Verdict | Effort Verdict | Claude | Transcript |"
        )
        lines.append(
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        )
        workarounds: List[Tuple[str, str]] = []
        for r in receipts:
            turns_cell = (
                f"{r.matched_turns}/{r.total_turns}"
                if r.declared_model and r.total_turns > 0
                else str(r.total_turns)
            )
            claude_cell = r.claude_version or "-"
            effort_cell = (
                "cannot verify"
                if r.effort_verdict == "CANNOT VERIFY"
                else _format_effort_display(r)
            )
            lines.append(
                "| "
                + " | ".join(
                    _md_escape(c)
                    for c in (
                        f"`{r.skill}`",
                        r.source,
                        _format_declared(r),
                        _format_served_models(r.served_models),
                        turns_cell,
                        f"**{r.model_verdict}**",
                        effort_cell,
                        claude_cell,
                        f"`{r.transcript}`",
                    )
                )
                + " |"
            )
            if r.workaround:
                workarounds.append((r.skill, r.workaround))

        if workarounds:
            lines.append("")
            lines.append("### Workarounds")
            seen_w: Set[Tuple[str, str]] = set()
            for skill_name, hint in workarounds:
                if (skill_name, hint) not in seen_w:
                    seen_w.add((skill_name, hint))
                    lines.append(f"- **`{skill_name}`:** {hint}")

    if hidden_no_pin > 0:
        lines.append("")
        lines.append(
            f"> {hidden_no_pin} unpinned skill run(s) (`NO PIN`) hidden; pass `--all` to include."
        )

    if warnings:
        lines.append("")
        lines.append("### Warnings")
        for w in warnings:
            lines.append(f"- {w}")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Default Transcript Discovery
# ---------------------------------------------------------------------------


def discover_default_transcripts(claude_dir: Path) -> List[Path]:
    """Discover main session JSONL files under <claude-dir>/projects (excluding subagents/)."""
    projects_dir = claude_dir / "projects"
    if not projects_dir.is_dir():
        return []
    found: List[Path] = []
    for dirpath, _dirnames, filenames in safe_walk(projects_dir):
        if dirpath.name == "subagents":
            continue
        for fname in filenames:
            if fname.endswith(".jsonl"):
                found.append(dirpath / fname)
    return found


# ---------------------------------------------------------------------------
# CLI Argument Parsing & Main Entry Point
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = SkillReceiptsArgumentParser(
        prog=TOOL_NAME,
        description=(
            "Audit local Claude Code transcripts and debug logs to verify whether "
            "SKILL.md frontmatter pins (model:, effort:) actually took effect."
        ),
    )
    parser.add_argument(
        "--claude-dir",
        default="~/.claude",
        metavar="PATH",
        help="Claude Code config directory (default: ~/.claude)",
    )
    parser.add_argument(
        "--transcript",
        action="append",
        default=[],
        metavar="PATH",
        help="Inspect specific JSONL or stream-json transcript file (repeatable)",
    )
    parser.add_argument(
        "--debug-file",
        action="append",
        default=[],
        metavar="PATH",
        help="Inspect Claude Code --debug-file log (repeatable)",
    )
    parser.add_argument(
        "--skills-dir",
        action="append",
        default=[],
        metavar="PATH",
        help="Extra directory to scan for SKILL.md files (repeatable)",
    )
    parser.add_argument(
        "--project",
        default=None,
        metavar="PATH",
        help="Filter sessions to a specific project path",
    )
    parser.add_argument(
        "--last",
        nargs="?",
        const=1,
        default=None,
        type=int,
        metavar="N",
        help="Show only the most recent N skill runs (default 1 if flag is bare)",
    )
    parser.add_argument(
        "--since",
        default=None,
        metavar="SPEC",
        help="Filter runs by age/date (e.g. 30m, 24h, 7d, 2026-12-01, ISO-8601)",
    )
    parser.add_argument(
        "--skill",
        default=None,
        metavar="NAME",
        help="Filter by skill name (exact or suffix after plugin:)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Include unpinned skill runs (NO PIN); hidden by default",
    )
    parser.add_argument(
        "--format",
        choices=("text", "markdown", "json"),
        default="text",
        dest="output_format",
        help="Output format: text (default), markdown, or json",
    )
    parser.add_argument(
        "--fail-on-mismatch",
        action="store_true",
        help="Exit code 2 if any displayed pinned skill is NOT APPLIED or PARTIAL",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{TOOL_NAME} {VERSION}",
    )
    return parser


def _validate_explicit_file(raw_path: str, label: str) -> Path:
    p = Path(os.path.expanduser(raw_path))
    if not p.exists():
        raise UsageError(f"{label} not found: {shorten_path(p)}")
    if not p.is_file():
        raise UsageError(f"{label} is not a regular file: {shorten_path(p)}")
    try:
        with p.open("r", encoding="utf-8", errors="replace"):
            pass
    except OSError as exc:
        raise UsageError(f"Cannot read {label} {shorten_path(p)}: {exc.strerror or exc}")
    return p


def run_cli(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.last is not None and args.last < 1:
        raise UsageError("--last must be a positive integer (>= 1)")

    since_dt: Optional[datetime] = None
    if args.since is not None:
        since_dt = parse_since_spec(args.since)

    claude_dir = Path(os.path.expanduser(args.claude_dir))
    project_filter: Optional[Path] = (
        Path(os.path.expanduser(args.project)) if args.project else None
    )

    explicit_transcripts = [
        _validate_explicit_file(tp, "Transcript file") for tp in args.transcript
    ]
    explicit_debug_files = [
        _validate_explicit_file(dp, "Debug file") for dp in args.debug_file
    ]

    # Build skill registry (priority: --skills-dir > project > personal > plugins)
    registry = SkillRegistry()
    registry.scan_dir(claude_dir / "plugins", priority=10, is_plugins_root=True)
    registry.scan_dir(claude_dir / "skills", priority=20, is_plugins_root=False)
    if project_filter is not None and project_filter.is_dir():
        registry.scan_project(project_filter)
    for extra_dir in args.skills_dir:
        registry.scan_dir(Path(os.path.expanduser(extra_dir)), priority=40, is_plugins_root=False)

    warnings: List[str] = []
    raw_runs: List[RawSkillRun] = []

    has_explicit_inputs = bool(explicit_transcripts or explicit_debug_files)

    if has_explicit_inputs:
        for tp in explicit_transcripts:
            raw_runs.extend(
                parse_transcript_jsonl(
                    tp,
                    registry=registry,
                    warnings=warnings,
                    is_explicit=True,
                    project_filter=project_filter,
                    include_subagents=True,
                )
            )
        for dp in explicit_debug_files:
            raw_runs.extend(
                parse_debug_file(
                    dp,
                    registry=registry,
                    warnings=warnings,
                    is_explicit=True,
                )
            )
    else:
        for tp in discover_default_transcripts(claude_dir):
            raw_runs.extend(
                parse_transcript_jsonl(
                    tp,
                    registry=registry,
                    warnings=warnings,
                    is_explicit=False,
                    project_filter=project_filter,
                    include_subagents=True,
                )
            )

    # Evaluate all runs
    receipts = [evaluate_run(run, registry) for run in raw_runs]

    # Apply --skill filter
    if args.skill:
        receipts = [r for r in receipts if skill_filter_matches(r.skill, args.skill)]

    # Apply --since filter
    if since_dt is not None:
        cutoff_ts = since_dt.timestamp()
        receipts = [r for r in receipts if r.sort_ts >= cutoff_ts]

    # Hide NO PIN unless --all
    hidden_no_pin = 0
    if not args.all:
        filtered: List[Receipt] = []
        for r in receipts:
            if r.model_verdict == "NO PIN" and r.effort_verdict == "NO PIN":
                hidden_no_pin += 1
            else:
                filtered.append(r)
        receipts = filtered

    # Sort chronologically (preserving original order for equal timestamps) and apply --last [N]
    receipts.sort(key=lambda r: r.sort_ts)
    if args.last is not None:
        receipts = receipts[-args.last:]

    # Render output
    if args.output_format == "json":
        output = render_json(receipts, warnings)
    elif args.output_format == "markdown":
        output = render_markdown(receipts, warnings, hidden_no_pin=hidden_no_pin)
    else:
        output = render_text(receipts, warnings, hidden_no_pin=hidden_no_pin)

    sys.stdout.write(output)

    # Exit code check for --fail-on-mismatch
    if args.fail_on_mismatch:
        has_mismatch = any(
            (r.model_verdict in MISMATCH_VERDICTS) or (r.effort_verdict in MISMATCH_VERDICTS)
            for r in receipts
        )
        if has_mismatch:
            return 2

    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        return run_cli(argv)
    except (UsageError, SchemaError) as exc:
        sys.stderr.write(f"{TOOL_NAME}: error: {exc}\n")
        return 1
    except KeyboardInterrupt:
        sys.stderr.write(f"{TOOL_NAME}: interrupted\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
