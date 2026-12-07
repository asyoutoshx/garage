#!/usr/bin/env python3
"""Skill Receipts: check whether Claude Code served the model and effort pins
declared in SKILL.md frontmatter.

Reads local Claude Code transcripts (and optional debug logs) and prints a
receipt per skill run. Read-only, offline, Python 3.9+ standard library only.
"""
import sys

sys.dont_write_bytecode = True  # never leave a __pycache__ behind

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
from collections import Counter  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

VERSION = "1.0.0"
FAMILIES = ("haiku", "sonnet", "opus", "fable")

APPLIED = "APPLIED"
NOT_APPLIED = "NOT APPLIED"
PARTIAL = "PARTIAL"
NO_PIN = "NO PIN"
NOT_FOUND = "SKILL NOT FOUND"
BUILT_IN = "BUILT-IN"
NO_TURNS = "NO TURNS"
CANNOT_VERIFY = "CANNOT VERIFY"
MISMATCH = (NOT_APPLIED, PARTIAL)
SEVERITY = {APPLIED: 0, PARTIAL: 1, NOT_APPLIED: 2}

# Names and model IDs are the only transcript strings ever printed, so they
# are restricted to a safe character set.
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")
SAFE_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@\[\]/-]{0,127}$")
SAFE_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
COMMAND_TAG = re.compile(r"<command-name>\s*/?([^<\s]+)\s*</command-name>")
SLASH_TEXT = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9_.:-]*)(?:\s|$)")
SKILL_BODY_MARK = "Base directory for this skill"
# Skills that ship inside Claude Code load from a bundled-skills folder and have no SKILL.md to pin.
BUNDLED_DIR = re.compile(r"[/\\]bundled-skills[/\\]")

DBG_LINE = re.compile(r"^(\d{4}-\d\d-\d\dT[\d:.]+Z) \[[A-Za-z:]+\] (.*)$")
DBG_SKILL = re.compile(r"SkillTool returning \d+ newMessages for skill (\S+)")
DBG_FORK = re.compile(r"SkillTool executing forked skill (\S+) with agent (\S+)")
DBG_FORK_DONE = re.compile(r"SkillTool forked skill (\S+) completed")
DBG_DISPATCH = re.compile(r"\[API:timing\] dispatching to \S+ model=(\S+)")
DBG_SOURCE = re.compile(r"\[API REQUEST\] .*\bsource=(\S+)")
DBG_PROMPT = re.compile(r"\bcc_prompt_id=([0-9a-fA-F-]+)")
DBG_VERSION = re.compile(r"\bcc_version=(\d+\.\d+\.\d+)")
DBG_SKILL_DIRS = re.compile(r"Watching for changes in skill/command directories: (.*)$")

HOME = os.path.expanduser("~")


class UsageError(Exception):
    """Bad arguments, unreadable explicit paths, or unrecognized input."""


# ---------------------------------------------------------------- helpers

# Claude Code names each project folder after the session's working directory,
# with every character other than a letter or digit turned into "-".
ENCODED_HOME = re.sub(r"[^A-Za-z0-9]", "-", HOME) if HOME and HOME != "/" else None


def short(path):
    """Shorten the home folder to ~, also inside Claude Code's encoded project folder names."""
    path = str(path)
    if HOME and HOME != "/" and (path == HOME or path.startswith(HOME + os.sep)):
        path = "~" + path[len(HOME):]
    if ENCODED_HOME:
        parts = path.split(os.sep)
        for i in range(1, len(parts)):
            if parts[i - 1] == "projects":
                parts[i] = re.sub(re.escape(ENCODED_HOME) + r"(?=-|$)", "~", parts[i])
        path = os.sep.join(parts)
    return path


def safe_name(value):
    return value if isinstance(value, str) and SAFE_NAME.match(value) else None


def safe_model(value):
    if not isinstance(value, str) or value == "<synthetic>":
        return None
    return value if SAFE_MODEL.match(value) else None


def safe_effort(value):
    if isinstance(value, str) and re.match(r"^[a-z]{1,10}$", value.lower()):
        return value.lower()
    return None


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_since(spec, now):
    m = re.match(r"^(\d+)([mhdw])$", spec.strip().lower())
    if m:
        unit = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[m.group(2)]
        return now - timedelta(**{unit: int(m.group(1))})
    dt = parse_time(spec)
    if dt is None:
        raise UsageError("--since needs 24h, 7d, 30m, 2w, or a date like 2026-12-01")
    return dt


def model_matches(declared, served):
    declared, served = declared.lower(), served.lower()
    if declared.startswith("claude-"):
        # An undated ID (claude-haiku-4-5) is served as one of its dated snapshots
        # (claude-haiku-4-5-20251001). A dated ID must match exactly.
        return served == declared or (served.startswith(declared + "-") and
                                       re.match(r"^\d{8}$", served[len(declared) + 1:]) is not None)
    family = pin_family(declared)
    return family is not None and family in served


def pin_family(declared):
    found = [f for f in FAMILIES if f in declared.lower()]
    return found[0] if len(found) == 1 else None


def model_pin(value):
    """Return the model pin as written, or None when it pins nothing."""
    if not value or value.lower() == "inherit":
        return None
    if value.lower().startswith("claude-") or pin_family(value):
        return value
    return None


# ------------------------------------------------------------ frontmatter

def parse_frontmatter(text):
    """Top-level `key: value` pairs from a YAML frontmatter block."""
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return out
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if not m:
            continue
        value = m.group(2).strip()
        if value[:1] in ("'", '"'):
            end = value.find(value[0], 1)
            value = value[1:end] if end > 0 else value[1:]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        out[m.group(1).lower()] = value
    return {}  # no closing fence: not frontmatter


def read_frontmatter(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return parse_frontmatter(handle.read(65536))
    except OSError:
        return None


class SkillIndex:
    """Finds SKILL.md and agent files without ever writing anything."""

    def __init__(self, claude_dir, extra_dirs):
        self.claude_dir = claude_dir
        self._fm_cache = {}
        self._project_cache = {}
        self.fixed = []  # (skill name, path) in priority order
        for root in extra_dirs:
            self.fixed += self._scan(root)
        self.fixed += self._scan(os.path.join(claude_dir, "skills"))
        self.plugins = self._scan(os.path.join(claude_dir, "plugins"))

    def _scan(self, root):
        found = []
        if not os.path.isdir(root):
            return found
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") or d in (".claude", ".agents"))
            if "SKILL.md" in filenames:
                path = os.path.join(dirpath, "SKILL.md")
                fm = self.frontmatter(path) or {}
                found.append((fm.get("name") or os.path.basename(dirpath), path))
        return found

    def frontmatter(self, path):
        if path not in self._fm_cache:
            self._fm_cache[path] = read_frontmatter(path)
        return self._fm_cache[path]

    def _project(self, cwd):
        if not cwd:
            return []
        if cwd not in self._project_cache:
            found, current = [], os.path.abspath(cwd)
            while True:
                for sub in (".claude", ".agents"):
                    found += self._scan(os.path.join(current, sub, "skills"))
                parent = os.path.dirname(current)
                if parent == current or current == HOME:
                    break
                current = parent
            self._project_cache[cwd] = found
        return self._project_cache[cwd]

    def resolve(self, name, cwd=None, extra=()):
        """Return the SKILL.md path for an invoked skill name, or None."""
        if ":" in name:
            prefix, skill = name.rsplit(":", 1)
            parts = [p for p in prefix.split("/") if p]
            cached = [path for entry, path in self.plugins if entry == skill and _has_segments(path, parts)]
            if cached:
                return _newest_version(cached, parts)
            for entry, path in self._project(cwd) + self.fixed:
                if entry == skill and _has_segments(path, parts):
                    return path
            return None
        for entry, path in list(extra) + self.fixed + self._project(cwd):
            if entry == name:
                return path
        return None

    def scan_extra(self, roots):
        found = []
        for root in roots:
            found += self._scan(root)
        return found

    def agent_model(self, agent, cwd):
        roots = [os.path.join(self.claude_dir, "agents")]
        if cwd:
            roots.insert(0, os.path.join(cwd, ".claude", "agents"))
        for root in roots:
            if not os.path.isdir(root):
                continue
            for fname in sorted(os.listdir(root)):
                if not fname.endswith(".md"):
                    continue
                fm = self.frontmatter(os.path.join(root, fname)) or {}
                if (fm.get("name") or fname[:-3]) == agent:
                    return fm.get("model")
        return None


def _has_segments(path, parts):
    return _segment_end(path, parts) is not None


def _segment_end(path, parts):
    """Index just past the last place `parts` occurs as whole path segments, or None."""
    segs = path.split(os.sep)
    n = len(parts)
    found = [i + n for i in range(len(segs) - n + 1) if segs[i:i + n] == parts]
    return found[-1] if found else None


def _newest_version(paths, parts):
    """Pick the SKILL.md from the newest cached plugin version.

    The plugin cache keeps one folder per version (.../<plugin>/<version>/...).
    Version folders are compared as numbers (1.10.0 > 1.9.0) when every one of
    them is a version number, otherwise by the folder's modification time.
    """
    if len(paths) == 1:
        return paths[0]
    keyed = []
    for path in paths:
        segs = path.split(os.sep)
        end = _segment_end(path, parts)
        folder = os.sep.join(segs[:end + 1]) if end is not None and end < len(segs) - 1 else os.path.dirname(path)
        name = os.path.basename(folder)
        m = re.match(r"^v?(\d+(?:\.\d+)*)(-.*)?$", name)
        number = (tuple(int(x) for x in m.group(1).split(".")), 0 if m.group(2) else 1) if m else None
        try:
            mtime = os.path.getmtime(folder)
        except OSError:
            mtime = 0.0
        keyed.append((number, mtime, path))
    if all(k[0] is not None for k in keyed):
        return max(keyed, key=lambda k: (k[0], k[1]))[2]
    return max(keyed, key=lambda k: k[1])[2]


# ------------------------------------------------------------ transcripts

class Run:
    def __init__(self, skill, via, ts, source, prompt_id=None):
        self.skill = skill
        self.via = via  # "slash-command" | "skill-tool"
        self.ts = ts
        self.source = source
        self.prompt_id = prompt_id
        self.version = None
        self.cwd = None
        self.extra_skills = ()
        self.turns = {}  # message id -> [model, effort]
        self.skip_ids = set()
        self.forked = False
        self.agent = None
        self.agent_id = None
        self.tool_use_id = None
        self.confirmed = via == "skill-tool"
        self.builtin = False

    def add_turn(self, mid, model, effort):
        if mid in self.skip_ids:
            return
        turn = self.turns.setdefault(mid, [model, None])
        turn[1] = turn[1] or effort


def read_jsonl(path, warnings):
    """Yield (line number, dict) for each JSON object line in a file."""
    with open(path, "rb") as handle:
        for number, raw in enumerate(handle, 1):
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
            except ValueError:
                warnings.append("%s:%d: skipped a line that is not valid JSON" % (short(path), number))
                continue
            if isinstance(obj, dict):
                yield number, obj


def text_or_none(*values):
    """The first value that is a non-empty string (JSON fields can hold any type)."""
    for value in values:
        if isinstance(value, str) and value:
            return value
    return None


def message_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def is_recognized(obj):
    kind = obj.get("type")
    if kind in ("user", "assistant") and isinstance(obj.get("message"), dict):
        return True
    return kind == "system" and obj.get("subtype") == "init" and "claude_code_version" in obj


def parse_transcript(path, warnings, index):
    """Parse one session JSONL or headless stream-json file into runs.

    Returns (runs, recognized record count, info dict).
    """
    runs, pending, stream_fork = [], {}, {}
    current, version, cwd, session_id = None, None, None, None
    recognized = no_model = 0
    is_stream = False
    for _, obj in read_jsonl(path, warnings):
        if not is_recognized(obj):
            continue
        recognized += 1
        kind = obj.get("type")
        if kind == "system":
            is_stream = True
            version = obj.get("claude_code_version") if SAFE_VERSION.match(str(obj.get("claude_code_version"))) else version
            cwd = obj.get("cwd") if isinstance(obj.get("cwd"), str) else cwd
            session_id = obj.get("session_id") if isinstance(obj.get("session_id"), str) else session_id
            continue
        if isinstance(obj.get("version"), str) and SAFE_VERSION.match(obj["version"]):
            version = obj["version"]
        if isinstance(obj.get("cwd"), str) and not cwd:
            cwd = obj["cwd"]
        msg = obj["message"]
        parent_tool = obj.get("parent_tool_use_id")
        prompt_id = text_or_none(obj.get("promptId"))
        if kind == "assistant" and isinstance(parent_tool, str) and parent_tool:  # forwarded subagent turn
            model = safe_model(msg.get("model"))
            if model:
                mid = text_or_none(msg.get("id"), obj.get("uuid")) or id(obj)
                stream_fork.setdefault(parent_tool, {})[mid] = [model, None]
            continue
        if obj.get("isSidechain") or parent_tool:
            continue
        ts = parse_time(obj.get("timestamp"))
        if kind == "assistant":
            mid = text_or_none(msg.get("id"), obj.get("requestId"), obj.get("uuid")) or id(obj)
            model = safe_model(msg.get("model"))
            if msg.get("model") is None:
                no_model += 1
            effort = safe_effort(obj.get("effort") or obj.get("perTurnEffort"))
            for block in msg.get("content") if isinstance(msg.get("content"), list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "Skill":
                    tool_input = block.get("input")
                    skill = safe_name(tool_input.get("skill")) if isinstance(tool_input, dict) else None
                    if not skill:
                        continue
                    current = Run(skill, "skill-tool", ts, path, prompt_id)
                    current.skip_ids.add(mid)
                    runs.append(current)
                    if isinstance(block.get("id"), str):
                        pending[block["id"]] = current
            if current is not None and model:
                current.add_turn(mid, model, effort)
            continue
        # user record
        content = msg.get("content")
        results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"] \
            if isinstance(content, list) else []
        if results:
            for block in results:
                tool_use_id = text_or_none(block.get("tool_use_id"))
                run = pending.pop(tool_use_id, None) if tool_use_id else None
                if run is None:
                    continue
                if block.get("is_error") is True:
                    # Claude Code refused or failed the Skill call (for example an unanswered
                    # permission prompt in -p mode): the skill never ran.
                    runs.remove(run)
                    if current is run:
                        current = None
                    continue
                detail = obj.get("toolUseResult") or obj.get("tool_use_result")
                if isinstance(detail, dict) and text_or_none(detail.get("agentId")):
                    run.forked, run.agent_id = True, detail["agentId"]
                    run.turns.clear()
                    run.tool_use_id = tool_use_id
                    if current is run:
                        current = None  # main thread goes on with the session model
            continue
        text = message_text(content)
        if obj.get("isMeta") or obj.get("isCompactSummary"):
            if current is not None and text.startswith(SKILL_BODY_MARK):
                current.confirmed = True
                current.builtin = bool(BUNDLED_DIR.search(text.split("\n", 1)[0]))
            continue
        name = None
        tag = COMMAND_TAG.search(text)
        if tag:
            name = safe_name(tag.group(1))
        else:
            slash = SLASH_TEXT.match(text.strip())
            name = safe_name(slash.group(1)) if slash else None
        current = None  # a genuine human turn closes any open skill window
        if name:
            current = Run(name, "slash-command", ts, path, prompt_id)
            runs.append(current)
    info = {"stream": is_stream, "session_id": session_id, "no_model": no_model}
    for run in runs:
        run.version, run.cwd = version, cwd
        if run.forked and not run.turns and run.tool_use_id in stream_fork:
            run.turns = stream_fork[run.tool_use_id]
    _link_subagents(path, runs, warnings, index)
    kept = []
    for run in runs:
        if not run.confirmed and index.resolve(run.skill, run.cwd) is None:
            continue  # built-in command or plain text that only looked like one
        kept.append(run)
    return kept, recognized, info


def _link_subagents(path, runs, warnings, index):
    base = path[:-6] if path.endswith(".jsonl") else path
    folder = os.path.join(base, "subagents")
    if not os.path.isdir(folder):
        return
    agents = {}
    for fname in sorted(os.listdir(folder)):
        if not (fname.startswith("agent-") and fname.endswith(".jsonl")):
            continue
        agent_id = fname[len("agent-"):-len(".jsonl")]
        turns, prompts, skills = {}, set(), set()
        for _, obj in read_jsonl(os.path.join(folder, fname), warnings):
            if text_or_none(obj.get("promptId")):
                prompts.add(obj["promptId"])
            if obj.get("type") != "assistant" or not isinstance(obj.get("message"), dict):
                continue
            if text_or_none(obj.get("attributionSkill")):
                skills.add(obj["attributionSkill"])
            model = safe_model(obj["message"].get("model"))
            if model:
                mid = text_or_none(obj["message"].get("id"), obj.get("uuid")) or id(obj)
                turn = turns.setdefault(mid, [model, None])
                turn[1] = turn[1] or safe_effort(obj.get("effort") or obj.get("perTurnEffort"))
        meta = {}
        try:
            with open(os.path.join(folder, "agent-%s.meta.json" % agent_id), "r", encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, ValueError):
            pass
        agents[agent_id] = {"turns": turns, "prompts": prompts, "skills": skills,
                            "type": safe_name(meta.get("agentType")) if isinstance(meta, dict) else None}
    used = set()
    for run in runs:
        found = agents.get(run.agent_id) if run.agent_id else None
        if found is None and run.via == "slash-command" and _is_fork_skill(index, run):
            # Only a `context: fork` skill runs in a subagent of its own. A helper
            # subagent launched from inside a normal skill also carries the skill's
            # name, but its replies are not the skill's.
            for agent_id, data in agents.items():
                if agent_id not in used and run.skill in data["skills"] and \
                        (not run.prompt_id or run.prompt_id in data["prompts"]):
                    found, run.agent_id = data, agent_id
                    break
        if found is not None:
            used.add(run.agent_id)
            run.forked, run.confirmed = True, True
            run.turns = dict(found["turns"])
            run.agent = found["type"]


def _is_fork_skill(index, run):
    path = index.resolve(run.skill, run.cwd)
    return bool(path) and (index.frontmatter(path) or {}).get("context") == "fork"


def find_session_file(claude_dir, session_id):
    projects = os.path.join(claude_dir, "projects")
    if not session_id or not os.path.isdir(projects):
        return None
    for name in sorted(os.listdir(projects)):
        candidate = os.path.join(projects, name, session_id + ".jsonl")
        if os.path.isfile(candidate):
            return candidate
    return None


# -------------------------------------------------------------- debug log

def parse_debug_file(path, warnings, index):
    runs, current, pending_model = [], None, None
    prompt, version, recognized, roots = None, None, 0, []
    counter = 0
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            m = DBG_LINE.match(line.rstrip("\n"))
            if not m:
                continue
            recognized += 1
            ts, body = parse_time(m.group(1)), m.group(2)
            found = DBG_SKILL_DIRS.search(body)
            if found:
                roots = [p.strip() for p in found.group(1).split(", ") if p.strip().endswith(os.sep + "skills")]
                continue
            found = DBG_VERSION.search(body)
            if found and not version:
                version = found.group(1)
            found = DBG_PROMPT.search(body)
            if found:
                prompt = found.group(1)
                if current is not None and not current.forked and current.prompt_id and prompt != current.prompt_id:
                    current = None  # a new human prompt started
            found = DBG_SKILL.search(body) or DBG_FORK.search(body)
            if found and safe_name(found.group(1)):
                current = Run(found.group(1), "skill-tool", ts, path, prompt)
                if len(found.groups()) > 1:
                    current.forked, current.agent = True, safe_name(found.group(2))
                runs.append(current)
                continue
            found = DBG_FORK_DONE.search(body)
            if found and current is not None and current.forked:
                current = None
                continue
            found = DBG_DISPATCH.search(body)
            if found:
                pending_model = safe_model(found.group(1))
                continue
            found = DBG_SOURCE.search(body)
            if found and pending_model:
                source = found.group(1)
                main = source == "sdk" or source.startswith("repl_main_thread")
                if current is not None and (source.startswith("agent:") if current.forked else main):
                    counter += 1
                    current.add_turn(counter, pending_model, None)
                pending_model = None
    extra = index.scan_extra(roots)
    for run in runs:
        run.version, run.extra_skills = version, extra
    return runs, recognized


# ---------------------------------------------------------------- verdicts

def evaluate(run, index):
    path = index.resolve(run.skill, run.cwd, run.extra_skills)
    fm = (index.frontmatter(path) or {}) if path else {}
    model_raw, effort_raw = fm.get("model"), fm.get("effort")
    pin_source = None
    if path and not model_pin(model_raw or "") and fm.get("context") == "fork" and fm.get("agent"):
        agent_model = index.agent_model(fm["agent"], run.cwd)
        if model_pin(agent_model or ""):
            model_raw, pin_source = agent_model, "agent " + fm["agent"]
    declared_model = model_pin(model_raw or "")
    declared_effort = safe_effort(effort_raw)
    turns = list(run.turns.values())
    served = Counter(t[0] for t in turns)
    receipt = {
        "skill": run.skill,
        "time": run.ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if run.ts else None,
        "source": short(run.source),
        "claude_code_version": run.version,
        "invoked_via": run.via,
        "forked": run.forked,
        "agent": run.agent,
        "skill_file": short(path) if path else None,
        "declared": {"model": safe_model(model_raw) if declared_model else None,
                     "model_from": pin_source,
                     "effort": declared_effort,
                     "context": safe_name(fm.get("context")),
                     "agent": safe_name(fm.get("agent"))},
        "turns": len(turns),
        "served": dict(sorted(served.items())),
        "model_check": None,
        "effort_check": None,
        "workaround": None,
    }
    checks = []
    if declared_model and turns:
        matched = sum(c for m, c in served.items() if model_matches(declared_model, m))
        receipt["model_check"] = {"verdict": _ratio(matched, len(turns)), "matched": matched, "of": len(turns)}
        checks.append(receipt["model_check"]["verdict"])
    if declared_effort and turns:
        recorded = Counter(t[1] for t in turns if t[1])
        total = sum(recorded.values())
        if total:
            matched = recorded.get(declared_effort, 0)
            receipt["effort_check"] = {"verdict": _ratio(matched, total), "matched": matched, "of": total,
                                       "recorded": dict(sorted(recorded.items()))}
            checks.append(receipt["effort_check"]["verdict"])
        else:
            receipt["effort_check"] = {"verdict": CANNOT_VERIFY, "matched": 0, "of": 0, "recorded": {}}
    if not path:
        verdict = BUILT_IN if run.builtin else NOT_FOUND
    elif not declared_model and not declared_effort:
        verdict = NO_PIN
    elif not turns:
        verdict = NO_TURNS
    elif not checks:
        verdict = CANNOT_VERIFY
    else:
        verdict = max(checks, key=SEVERITY.get)
    receipt["verdict"] = verdict
    model_verdict = (receipt["model_check"] or {}).get("verdict")
    if run.via == "skill-tool" and not run.forked and model_verdict in MISMATCH:
        receipt["workaround"] = ("Claude Code keeps the session model when Claude calls a skill through the "
                                 "Skill tool. Run it as /%s, or add `context: fork` with a pinned agent "
                                 "to its SKILL.md." % run.skill)
    return receipt


def _ratio(matched, total):
    return APPLIED if matched == total else NOT_APPLIED if matched == 0 else PARTIAL


# ----------------------------------------------------------------- output

def via_label(r):
    label = "slash command (/%s)" % r["skill"] if r["invoked_via"] == "slash-command" else "Skill tool"
    if r["forked"]:
        label += ", forked subagent" + (" (%s)" % r["agent"] if r["agent"] else "")
    return label


def declared_label(r):
    if r["verdict"] == BUILT_IN:
        return "none (built into Claude Code)"
    if not r["skill_file"]:
        return "unknown (SKILL.md not found)"
    d = r["declared"]
    parts = []
    if d["model"]:
        parts.append("model=%s" % d["model"] + (" (from %s)" % d["model_from"] if d["model_from"] else ""))
    if d["effort"]:
        parts.append("effort=%s" % d["effort"])
    if d["context"]:
        parts.append("context=%s" % d["context"])
    return ", ".join(parts) or "no model or effort pin"


def served_label(r):
    if not r["served"]:
        return "no assistant turns recorded"
    return ", ".join("%s (%d/%d turns)" % (m, c, r["turns"]) for m, c in r["served"].items())


def check_label(check, unit, declared):
    if check is None:
        return None
    if check["verdict"] == CANNOT_VERIFY:
        return "cannot verify (not recorded in transcript)"
    return "%s (%d of %d %s %s)" % (check["verdict"], check["matched"], check["of"], unit, declared)


def summary_line(receipts, hidden):
    counts = Counter(r["verdict"] for r in receipts)
    order = [APPLIED, NOT_APPLIED, PARTIAL, NO_TURNS, CANNOT_VERIFY, NOT_FOUND, NO_PIN, BUILT_IN]
    text = ", ".join("%d %s" % (counts[v], v) for v in order if counts[v]) or "no skill runs found"
    if hidden:
        text += " (%d unpinned or built-in run%s hidden; add --all to show)" % (hidden, "" if hidden == 1 else "s")
    return text


def render_text(receipts, hidden, scanned):
    out = ["Skill Receipts %s: %d skill run%s (%s)" % (VERSION, len(receipts), "" if len(receipts) == 1 else "s", scanned), ""]
    for i, r in enumerate(receipts, 1):
        out.append("%d. %s  [%s]" % (i, r["skill"], r["verdict"]))
        rows = [("time", (r["time"] or "unknown").replace("T", " ").replace("Z", " UTC")),
                ("source", r["source"] + (" (Claude Code %s)" % r["claude_code_version"] if r["claude_code_version"] else "")),
                ("invoked via", via_label(r)),
                ("skill file", r["skill_file"] or ("built into Claude Code" if r["verdict"] == BUILT_IN
                                                   else "not found on disk")),
                ("declared", declared_label(r)),
                ("served", served_label(r)),
                ("model", check_label(r["model_check"], "turns on", r["declared"]["model"])),
                ("effort", check_label(r["effort_check"], "recorded turns at", r["declared"]["effort"])),
                ("fix", r["workaround"])]
        for key, value in rows:
            if value:
                out.append("   %-12s %s" % (key + ":", value))
        out.append("")
    out.append("Summary: " + summary_line(receipts, hidden))
    return "\n".join(out) + "\n"


def render_markdown(receipts, hidden):
    out = ["| Skill | Verdict | Invoked via | Declared | Served | Effort | Claude Code |",
           "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in receipts:
        effort = check_label(r["effort_check"], "turns at", r["declared"]["effort"]) or "-"
        out.append("| `%s` | **%s** | %s | %s | %s | %s | %s |" % (
            r["skill"], r["verdict"], via_label(r), declared_label(r), served_label(r), effort,
            r["claude_code_version"] or "-"))
    out.append("")
    for r in receipts:
        out.append("- `%s` at %s from `%s`%s" % (r["skill"], r["time"] or "unknown time",
                                                 r["source"].rsplit(os.sep, 1)[-1],
                                                 (". Fix: " + r["workaround"]) if r["workaround"] else ""))
    out += ["", "Summary: " + summary_line(receipts, hidden), "",
            "_Generated by Skill Receipts %s. No prompts or replies included._" % VERSION]
    return "\n".join(out) + "\n"


def render_json(receipts, hidden, warnings):
    data = {"tool": "skill-receipts", "version": VERSION, "runs": receipts,
            "summary": dict(Counter(r["verdict"] for r in receipts)), "hidden_unpinned": hidden,
            "warnings": warnings}
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


# -------------------------------------------------------------------- CLI

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def build_parser():
    p = Parser(prog="skill_receipts.py",
               description="Check whether Claude Code served the model and effort pins declared in SKILL.md. "
                           "Read-only and offline.")
    p.add_argument("--claude-dir", metavar="PATH", help="Claude config folder (default: ~/.claude)")
    p.add_argument("--transcript", metavar="PATH", action="append", default=[],
                   help="session JSONL or headless stream-json file to inspect (repeatable)")
    p.add_argument("--debug-file", metavar="PATH", action="append", default=[],
                   help="Claude Code --debug-file log to inspect (repeatable)")
    p.add_argument("--skills-dir", metavar="PATH", action="append", default=[],
                   help="extra folder to search for SKILL.md (repeatable)")
    p.add_argument("--project", metavar="PATH", help="only runs whose session started in PATH (or below)")
    p.add_argument("--last", metavar="N", nargs="?", const=1, type=int, help="only the N most recent runs (default 1)")
    p.add_argument("--since", metavar="SPEC", help="only runs since 24h, 7d, 30m, 2w or a date (2026-12-01)")
    p.add_argument("--skill", metavar="NAME", help="only this skill (exact name, or the part after plugin:)")
    p.add_argument("--all", action="store_true", help="also show skills with no model or effort pin, and built-in skills")
    p.add_argument("--format", choices=("text", "markdown", "json"), default="text",
                   help="output format: text (default), markdown or json")
    p.add_argument("--fail-on-mismatch", action="store_true",
                   help="exit 2 when any pinned run is NOT APPLIED or PARTIAL")
    p.add_argument("--version", action="version", version="skill-receipts " + VERSION)
    return p


def default_transcripts(claude_dir, since):
    projects = os.path.join(claude_dir, "projects")
    found = []
    if not os.path.isdir(projects):
        return found
    for name in sorted(os.listdir(projects)):
        folder = os.path.join(projects, name)
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            path = os.path.join(folder, fname)
            if not fname.endswith(".jsonl") or not os.path.isfile(path):
                continue
            if since and datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) < since:
                continue
            found.append(path)
    return found


SKILL_MARKS = (b'"Skill"', b"<command-name>", b'"content":"/', b"local_command")
CHAT_RECORD = re.compile(rb'"type"\s*:\s*"(?:user|assistant)"')


def sniff(path):
    """Cheap look at a session file: 'skills', 'chat' (no skill marks) or 'none' (no chat records)."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return "none"
    if any(mark in data for mark in SKILL_MARKS):
        return "skills"
    return "chat" if CHAT_RECORD.search(data) else "none"


def name_some(paths):
    shown = ", ".join(short(p) for p in paths[:3])
    return shown + (" and %d more" % (len(paths) - 3) if len(paths) > 3 else "")


def run_cli(argv=None):
    args = build_parser().parse_args(argv)
    if args.last is not None and args.last < 1:
        raise UsageError("--last needs a number of 1 or more")
    now = datetime.now(timezone.utc)
    since = parse_since(args.since, now) if args.since else None
    claude_dir = os.path.abspath(os.path.expanduser(args.claude_dir or "~/.claude"))
    if args.claude_dir and not os.path.isdir(claude_dir):
        raise UsageError("--claude-dir not found: %s" % short(claude_dir))
    explicit = args.transcript + args.debug_file
    for path in explicit:
        if not os.path.isfile(path) or not os.access(path, os.R_OK):
            raise UsageError("cannot read %s" % short(os.path.abspath(path)))
    warnings = []
    for d in args.skills_dir:
        if not os.path.isdir(d):
            warnings.append("--skills-dir not found: %s" % short(os.path.abspath(d)))
    index = SkillIndex(claude_dir, [os.path.abspath(d) for d in args.skills_dir])

    runs = []
    unreadable = []  # files that should hold skill runs but could not be fully read: no clean pass
    for raw in args.transcript:
        path = os.path.abspath(raw)
        found, recognized, info = parse_transcript(path, warnings, index)
        if recognized == 0:
            raise UsageError("%s has no Claude Code transcript records (unrecognized format)" % short(path))
        saved = find_session_file(claude_dir, info["session_id"]) if info["stream"] else None
        if saved:  # the saved session also records slash prompts, effort and subagent turns
            found, _, info = parse_transcript(saved, warnings, index)
        elif info["stream"] and not found:
            warnings.append("%s: headless output does not name a slash command given as the prompt, and the "
                            "saved session was not found under %s" % (short(path), short(claude_dir)))
        if info["stream"] and not saved and any(r.forked and not r.turns for r in found):
            warnings.append("%s: forked subagent replies are only in headless output when Claude Code runs with "
                            "--forward-subagent-text; or pass the saved session file" % short(path))
        if info["no_model"]:
            unreadable.append(path)
            warnings.append("%s: %d assistant record(s) have no model field; the transcript format may have "
                            "changed" % (short(path), info["no_model"]))
        runs += found
    for raw in args.debug_file:
        path = os.path.abspath(raw)
        found, recognized = parse_debug_file(path, warnings, index)
        if recognized == 0:
            raise UsageError("%s has no Claude Code debug lines (unrecognized format)" % short(path))
        if not found:
            warnings.append("%s: no Skill tool runs in this debug log (slash commands are not logged there; "
                            "use the session transcript)" % short(path))
        runs += found
    scanned = "%d file%s" % (len(explicit), "" if len(explicit) == 1 else "s")
    if not explicit:
        files = default_transcripts(claude_dir, since)
        scanned = "scanned %d session file%s in %s" % (len(files), "" if len(files) == 1 else "s",
                                                         short(os.path.join(claude_dir, "projects")))
        no_records = []
        for path in files:
            kind = sniff(path)
            if kind == "none":
                no_records.append(path)
            if kind != "skills":
                continue
            found, recognized, info = parse_transcript(path, warnings, index)
            if recognized == 0:
                unreadable.append(path)
                warnings.append("%s mentions skills but has no records Skill Receipts can read; the transcript "
                                "format may have changed" % short(path))
            elif info["no_model"]:
                unreadable.append(path)
                warnings.append("%s: %d assistant record(s) have no model field; the transcript format may have "
                                "changed" % (short(path), info["no_model"]))
            runs += found
        if no_records:
            warnings.append("%d session file%s with no Claude Code records (empty, or the transcript format "
                            "changed): %s" % (len(no_records), "" if len(no_records) == 1 else "s",
                                              name_some(no_records)))

    project = os.path.realpath(os.path.expanduser(args.project)) if args.project else None
    receipts, hidden = [], 0
    for run in runs:
        if project:
            cwd = os.path.realpath(run.cwd) if run.cwd else None
            if not cwd or not (cwd == project or cwd.startswith(project.rstrip(os.sep) + os.sep)):
                continue
        if args.skill and not (run.skill == args.skill or run.skill.split(":")[-1] == args.skill):
            continue
        if since and run.ts is not None and run.ts < since:
            continue  # a run without a timestamp (headless output) is kept, with a warning below
        receipt = evaluate(run, index)
        if receipt["verdict"] in (NO_PIN, BUILT_IN) and not args.all:
            hidden += 1
            continue
        receipts.append((run.ts or datetime.min.replace(tzinfo=timezone.utc), receipt))
    receipts = [r for _, r in sorted(receipts, key=lambda item: item[0])]
    if args.last:
        receipts = receipts[-args.last:]
    untimed = sum(1 for r in receipts if r["time"] is None) if since else 0
    if untimed:
        warnings.append("%d run%s no timestamp (headless output records none), so --since cannot filter "
                        "%s; shown anyway" % (untimed, " has" if untimed == 1 else "s have",
                                              "it" if untimed == 1 else "them"))

    if args.format == "json":
        sys.stdout.write(render_json(receipts, hidden, warnings))
    else:
        for w in warnings:
            sys.stderr.write("warning: %s\n" % w)
        sys.stdout.write(render_markdown(receipts, hidden) if args.format == "markdown"
                         else render_text(receipts, hidden, scanned))
    if args.fail_on_mismatch and any(r["verdict"] in MISMATCH for r in receipts):
        return 2
    if args.fail_on_mismatch and unreadable:
        raise UsageError("could not read every skill run (%s); not reporting a clean pass" % name_some(unreadable))
    return 0


def main(argv=None):
    try:
        return run_cli(argv)
    except UsageError as exc:
        sys.stderr.write("skill_receipts.py: error: %s\n" % exc)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
