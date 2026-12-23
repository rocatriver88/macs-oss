"""New-track GitHub collaboration watcher and survival watchdog (tools/collab/watch.py).

Adapted from the Windows watcher baseline: configuration is loaded from
an external JSON file outside the repository, and only new-track role names,
binding statuses, dispatch fields, and duty-issue headings are recognized.
"""
from __future__ import annotations

import argparse
import ctypes
import errno
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import uuid4

if os.name == "nt":
    import msvcrt
else:  # pragma: no cover - POSIX lock fallback
    import fcntl

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SGT = timezone(timedelta(hours=8))

# Runtime configuration populated by configure(). No real repository, session ID,
# or machine-specific local path is hardcoded in source.
DATA_DIR = Path(__file__).resolve().parent
PROJECT_NAME: str | None = None
PROJECT_DIR: Path = DATA_DIR
ROOT = DATA_DIR
ESCALATE_REPO = ""
REPO = ""
DUTY_ISSUE = ""
MANAGED_LABEL = "新轨"
HOST_NAME = ""
GH: Path | str = "gh"
FIRST_MATE_ENABLED = True
FIRST_MATE_INBOX = DATA_DIR / "first-mate"
ESCALATE_DIR = DATA_DIR / "escalate"
PROJECTS: list[dict] = []
PROJECT_ERRORS: list[tuple[str, str]] = []
_RUN_PROBE_CACHE: dict[str, object] | None = None

ROUTE_CONFIGS: dict[str, dict] = {}
MANAGER_ROUTES: dict[str, tuple[str, re.Pattern[str]]] = {}
ROUTE_INBOXES: dict[str, Path | None] = {}
FILE_WAITERS: tuple[str, ...] = ()
UNBOUND_FIRST_LINE: dict[str, re.Pattern[str]] = {}
WAITER_NAMES: dict[str, str] = {"first_mate": "大副"}

VALID_DELIVERIES = frozenset({"codex_queue", "antigravity_relay", "claude_waiter", "file_waiter"})
VALID_FIRST_MATE_DELIVERIES = frozenset({"codex_queue", "antigravity_relay", "claude_waiter"})
MACHINE_TOP_KEYS = frozenset({"data_dir", "host_name", "gh_path"})
LEGACY_PROJECT_KEYS = frozenset({"repository", "duty_issue", "managed_label", "first_mate", "routes"})
ALLOWED_TOP_KEYS = MACHINE_TOP_KEYS | LEGACY_PROJECT_KEYS | frozenset({"projects"})
ALLOWED_PROJECT_KEYS = LEGACY_PROJECT_KEYS | frozenset({"name", "enabled", "data_dir"})
ALLOWED_FIRST_MATE_KEYS = frozenset({"enabled"})
ALLOWED_ROUTE_KEYS = frozenset({"enabled", "endpoint", "delivery", "session_id", "software", "inbox_dir"})
PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ZERO_UUID = "00000000-0000-0000-0000-000000000000"

RECEIPT = re.compile(r"^Queued message ([\da-f-]{36})\b", re.I | re.M)
STALL_MINUTES = 30
OVERDUE_WAKE_MINUTES = 60
CODEX_CHECK_MINUTES = 20
STALL_NOTICE = "卡住提醒｜"
UNBOUND_NOTICE = "未绑定提醒｜"
UNBOUND_RECORD = re.compile(r"已建工程师会话|已留启动卡片")
DIRECTIVE_CHARS = 600
CLOSE_HOURS = 24
DEFER_CLOSE = "暂不关单"

WAKE_FLAG = "wake-needed.txt"
ON_DUTY_FILE = "on-duty.txt"
RECIPIENT_LINE_PREFIX = "收件大副："
ON_DUTY_NOTICE_PREFIX = "上岗通知："
REQUIRED_BACKUP_ORDER = ("claude_waiter", "antigravity_relay", "codex_queue")
UNTAKEN_MINUTES = 5
NO_REPLY_MINUTES = 5
WAITER_DOWN_MINUTES = 10
REFLAG_MINUTES = 30
REMIND_LIMIT = 2
POST_TIMEOUT = 60

CI_CHECK = "ci-required"
CI_RESULTS = {"success": "成功", "failure": "失败", "cancelled": "已取消", "timed_out": "超时"}
PR_ISSUE = re.compile(r"\[#(\d+)\]")
CI_NOTICE = f"{CI_CHECK} "

ENGINEER_NOTICE = "工程师卡住｜"
ENGINEER_NO_REPLY_MINUTES = 3
TOOL_STUCK_MINUTES = 15
ENGINEER_REMIND_MINUTES = 10
BACKGROUND_TOOLS = {"Agent", "Monitor"}
CLAUDE_CLI = Path.home() / ".local/bin/claude.exe"
DESKTOP_SESSIONS = Path(os.environ.get("LOCALAPPDATA", "")) / "Claude-Data"

# Machine-readable block fence names stay unchanged across tracks.
BINDING_BLOCK = re.compile(
    r"^```agent-waker-binding[ \t]*\r?\n(.*?)\r?\n```[ \t]*\r?$",
    re.MULTILINE | re.DOTALL,
)
POINTER = re.compile(
    r"^```agent-waker-pointer[ \t]*\r?\n(.*?)\r?\n```[ \t]*\r?$",
    re.MULTILINE | re.DOTALL,
)
DISPATCH = re.compile(
    r"^```agent-waker-dispatch[ \t]*\r?\n(.*?)\r?\n```[ \t]*\r?$",
    re.MULTILINE | re.DOTALL,
)

AGY_BACKLOG_MINUTES = 10
ROUTE_LEFT = "不再派给本执行端"
CLAIM = "认领｜"
WAITER_STARTED_FILE = "waiter-started.txt"
MANAGER_FORMAT = 2

# New-track role names, titles, and statuses ONLY (no old-track compatibility).
FIRST_MATE_REPLY = "【大副"
ROLE_LINE = re.compile(r"^【?(?:大副|组长|工程师|评审者|存活检查|认领)")
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
RECORD_ID = re.compile(rf"(?<![0-9A-Za-z_-])(?:local_|session-|schedule-)?{UUID}(?![0-9A-Za-z_-])")
SESSION_RECORD = re.compile(r"建工程师会话|工程师会话已开工")

FIRST_MATE_ROLE_LINE = re.compile(r"^(?:大副|组长|工程师|评审者)｜")
FIRST_MATE_WAKE_MARK = "【唤醒异常】"
FIRST_MATE_WORKER_LINES = ("工程师｜", "评审者｜")
FIRST_MATE_DISPATCHER_TITLE = "【组长"
FIRST_MATE_WAKE_WORD = "唤醒异常"
FIRST_MATE_WAKE_STATUSES = ("等大副", "已交付")
EMPTY_ON_DUTY_VALUES = frozenset({"", "-", "—", "无", "空", "待登记", ZERO_UUID})
WATCHER_SELF_PREFIXES = ("存活检查｜", CLAIM)
FIRST_MATE_HEADER_RE = re.compile(r"^大副｜[^｜]*｜\s*`?([A-Za-z0-9_-]+)`?(?![A-Za-z0-9_-])")
BROKEN_BINDING_FENCE = re.compile(r"waker-binding|```[^\n]*binding", re.I)
MALFORMED_BINDING_NOTICE = "绑定损坏"
RELAY_PLUGIN_NAME = "macs-relay"


POSIX_GH_CANDIDATES = (
    Path("/opt/homebrew/bin/gh"),
    Path("/usr/local/bin/gh"),
)
MACOS_DESKTOP_CODEX_CANDIDATES = (
    Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
    Path("/Applications/Codex.app/Contents/Resources/codex"),
)


def default_gh(os_name: str | None = None) -> Path | str:
    found = shutil.which("gh")
    if found:
        return Path(found)
    current_os = os.name if os_name is None else os_name
    if current_os == "nt":
        candidate = Path(r"C:\Program Files\GitHub CLI\gh.exe")
        if candidate.is_file():
            return candidate
    else:
        for candidate in POSIX_GH_CANDIDATES:
            if Path(candidate).is_file():
                return Path(candidate)
    return "gh"


def expand_path(raw: str, base_dir: Path | None = None) -> Path:
    expanded = os.path.expandvars(raw)
    path = Path(expanded).expanduser()
    if not path.is_absolute() and base_dir is not None:
        path = (base_dir / path).resolve()
    else:
        path = path.resolve()
    return path


def load_config(config_path: Path) -> dict:
    raw = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("config file must contain a JSON object")
    return raw


def _has_placeholder(value: str) -> bool:
    return "<" in value or ">" in value


def _paths_overlap(a: Path, b: Path) -> bool:
    """Return True iff resolved paths a and b are equal or one contains the other."""
    pa = Path(os.path.normcase(str(a.resolve())))
    pb = Path(os.path.normcase(str(b.resolve())))
    return pa == pb or pa.is_relative_to(pb) or pb.is_relative_to(pa)


def _is_path_inside(child: Path, parent: Path) -> bool:
    """Return True iff resolved child is equal to or inside resolved parent."""
    pc = Path(os.path.normcase(str(child.resolve())))
    pp = Path(os.path.normcase(str(parent.resolve())))
    return pc == pp or pc.is_relative_to(pp)


def _build_route_signature(delivery: str, software: str, session_id: str) -> re.Pattern[str]:
    if delivery in ("codex_queue", "antigravity_relay"):
        return re.compile(rf"\b{re.escape(session_id)}\b")
    return re.compile(rf"^组长｜{re.escape(software)}｜")


def _target_tag(target_key: str) -> str:
    return f" [{PROJECT_NAME}/{target_key}]" if PROJECT_NAME else f" [{target_key}]"


def _parse_project_fields(cfg: dict, project_dir: Path, name: str | None) -> dict:
    """Validate and normalize one project's repository, duty issue, label, first_mate, and routes."""
    repo = str(cfg.get("repository") or "").strip()
    if repo.lower() == "owner/repository" or _has_placeholder(repo):
        raise ValueError("config 'repository' still contains a template placeholder")
    if not REPO_RE.fullmatch(repo) or repo.startswith("repos/"):
        raise ValueError("config 'repository' must be in 'owner/repo' format")

    duty_raw = cfg.get("duty_issue")
    if isinstance(duty_raw, bool):
        raise ValueError("config 'duty_issue' must be a positive issue number")
    duty_str = str(duty_raw).strip() if duty_raw is not None else ""
    if not duty_str.isdigit() or int(duty_str) <= 0:
        raise ValueError("config 'duty_issue' must be a positive issue number")

    label = str(cfg.get("managed_label") or "").strip()
    if not label:
        raise ValueError("config 'managed_label' must be non-empty")

    fm_cfg = cfg.get("first_mate")
    if fm_cfg is None:
        fm_enabled = True
    elif isinstance(fm_cfg, dict):
        unknown_fm = sorted(set(fm_cfg.keys()) - ALLOWED_FIRST_MATE_KEYS)
        if unknown_fm:
            raise ValueError(f"unknown 'first_mate' key(s): {', '.join(unknown_fm)}")
        enabled_val = fm_cfg.get("enabled", True)
        if type(enabled_val) is not bool:
            raise ValueError("config 'first_mate.enabled' must be a boolean")
        fm_enabled = enabled_val
    else:
        raise ValueError("config 'first_mate' must be an object")

    routes_raw = cfg.get("routes")
    if routes_raw is None:
        routes_raw = {}
    if not isinstance(routes_raw, dict):
        raise ValueError("config 'routes' must be an object")

    route_configs: dict[str, dict] = {}
    manager_routes: dict[str, tuple[str, re.Pattern[str]]] = {}
    route_inboxes: dict[str, Path | None] = {}
    file_waiters: list[str] = []
    unbound_first_line: dict[str, re.Pattern[str]] = {}
    waiter_names: dict[str, str] = {"first_mate": "大副"}
    seen_endpoints: set[str] = set()
    seen_route_inboxes: list[tuple[str, Path]] = []
    resolved_project_dir = project_dir.resolve()
    reserved_fm_inbox = (resolved_project_dir / "first-mate").resolve()
    reserved_escalate_dir = (resolved_project_dir / "escalate").resolve()

    default_software = {
        "codex_queue": "Codex",
        "antigravity_relay": "Antigravity",
        "claude_waiter": "Claude",
    }

    for key, entry in routes_raw.items():
        if key == "first_mate":
            raise ValueError("route key 'first_mate' is reserved")
        if not isinstance(entry, dict):
            raise ValueError(f"route '{key}' must be an object")
        unknown_route = sorted(set(entry.keys()) - ALLOWED_ROUTE_KEYS)
        if unknown_route:
            raise ValueError(f"route '{key}' has unknown key(s): {', '.join(unknown_route)}")
        enabled_val = entry.get("enabled", True)
        if type(enabled_val) is not bool:
            raise ValueError(f"route '{key}' field 'enabled' must be a boolean")
        if enabled_val is False:
            continue
        endpoint = str(entry.get("endpoint") or "").strip()
        if not endpoint:
            raise ValueError(f"route '{key}' requires non-empty 'endpoint'")
        if endpoint.lower().startswith("your-computer-") or _has_placeholder(endpoint):
            raise ValueError(f"route '{key}' 'endpoint' still contains a template placeholder")
        if endpoint in seen_endpoints:
            raise ValueError(f"duplicate endpoint '{endpoint}' across enabled routes")
        seen_endpoints.add(endpoint)

        delivery = str(entry.get("delivery") or "").strip()
        if delivery not in VALID_DELIVERIES:
            raise ValueError(f"route '{key}' has invalid delivery '{delivery}'")
        session_id = str(entry.get("session_id") or "").strip()
        if session_id and (session_id == ZERO_UUID or _has_placeholder(session_id)):
            raise ValueError(f"route '{key}' 'session_id' still contains a template placeholder")
        if delivery in ("codex_queue", "antigravity_relay") and not session_id:
            raise ValueError(f"route '{key}' with delivery '{delivery}' requires non-empty 'session_id'")
        software = str(entry.get("software") or default_software.get(delivery) or key).strip()
        inbox_name = str(entry.get("inbox_dir") or key).strip()
        if _has_placeholder(inbox_name):
            raise ValueError(f"route '{key}' 'inbox_dir' still contains a template placeholder")
        if delivery == "codex_queue":
            inbox_path: Path | None = None
        elif name is not None:
            # C4: in projects mode, constrain route inbox_dir strictly inside this project's data_dir.
            raw_inbox = Path(os.path.expandvars(inbox_name)).expanduser()
            if raw_inbox.is_absolute():
                raise ValueError(f"route '{key}' 'inbox_dir' must be relative to project data_dir")
            resolved_inbox = (resolved_project_dir / raw_inbox).resolve()
            try:
                rel = resolved_inbox.relative_to(resolved_project_dir)
            except ValueError as error:
                raise ValueError(f"route '{key}' 'inbox_dir' escapes project data_dir") from error
            if not rel.parts:
                raise ValueError(f"route '{key}' 'inbox_dir' must point to a subdirectory inside project data_dir")
            if _paths_overlap(resolved_inbox, reserved_fm_inbox) or _paths_overlap(resolved_inbox, reserved_escalate_dir):
                raise ValueError(f"route '{key}' 'inbox_dir' overlaps reserved project directory")
            for other_key, other_inbox in seen_route_inboxes:
                if _paths_overlap(resolved_inbox, other_inbox):
                    raise ValueError(
                        f"route '{key}' 'inbox_dir' overlaps route '{other_key}'"
                    )
            seen_route_inboxes.append((key, resolved_inbox))
            inbox_path = resolved_inbox
        else:
            inbox_path = project_dir / inbox_name
        sig = _build_route_signature(delivery, software, session_id)

        route_configs[key] = {
            "key": key,
            "endpoint": endpoint,
            "delivery": delivery,
            "session_id": session_id,
            "software": software,
            "inbox": inbox_path,
        }
        manager_routes[key] = (endpoint, sig)
        route_inboxes[key] = inbox_path
        unbound_first_line[endpoint] = re.compile(rf"^组长｜{re.escape(software)}｜")
        if delivery == "claude_waiter":
            waiter_names[key] = "组长"
        elif delivery == "file_waiter":
            file_waiters.append(key)
            waiter_names[key] = f"{software} 组长"
        else:
            waiter_names[key] = f"{software} 组长"

    return {
        "name": name,
        "project_dir": project_dir,
        "escalate_repo": repo,
        "repo": f"repos/{repo}",
        "duty_issue": duty_str,
        "managed_label": label,
        "first_mate_enabled": fm_enabled,
        "first_mate_inbox": project_dir / "first-mate",
        "escalate_dir": project_dir / "escalate",
        "route_configs": route_configs,
        "manager_routes": manager_routes,
        "route_inboxes": route_inboxes,
        "file_waiters": tuple(file_waiters),
        "unbound_first_line": unbound_first_line,
        "waiter_names": waiter_names,
    }


def apply_project_context(project: dict) -> None:
    """Bind one parsed project's runtime settings to module globals without touching machine-level globals."""
    global PROJECT_NAME, PROJECT_DIR, ROOT, ESCALATE_REPO, REPO, DUTY_ISSUE, MANAGED_LABEL
    global FIRST_MATE_ENABLED, FIRST_MATE_INBOX, ESCALATE_DIR
    global ROUTE_CONFIGS, MANAGER_ROUTES, ROUTE_INBOXES, FILE_WAITERS
    global UNBOUND_FIRST_LINE, WAITER_NAMES

    PROJECT_NAME = project["name"]
    PROJECT_DIR = project["project_dir"]
    ROOT = project["project_dir"]
    ESCALATE_REPO = project["escalate_repo"]
    REPO = project["repo"]
    DUTY_ISSUE = project["duty_issue"]
    MANAGED_LABEL = project["managed_label"]
    FIRST_MATE_ENABLED = project["first_mate_enabled"]
    FIRST_MATE_INBOX = project["first_mate_inbox"]
    ESCALATE_DIR = project["escalate_dir"]
    ROUTE_CONFIGS = project["route_configs"]
    MANAGER_ROUTES = project["manager_routes"]
    ROUTE_INBOXES = project["route_inboxes"]
    FILE_WAITERS = project["file_waiters"]
    UNBOUND_FIRST_LINE = project["unbound_first_line"]
    WAITER_NAMES = project["waiter_names"]


def configure(cfg: dict, base_dir: Path | None = None) -> None:
    """Validate and apply external configuration (legacy single-project or multi-project 'projects') to runtime globals."""
    global DATA_DIR, HOST_NAME, GH, PROJECTS, PROJECT_ERRORS
    global PROJECT_NAME, PROJECT_DIR, ROOT, ESCALATE_REPO, REPO, DUTY_ISSUE, MANAGED_LABEL
    global FIRST_MATE_ENABLED, FIRST_MATE_INBOX, ESCALATE_DIR
    global ROUTE_CONFIGS, MANAGER_ROUTES, ROUTE_INBOXES, FILE_WAITERS
    global UNBOUND_FIRST_LINE, WAITER_NAMES

    if not isinstance(cfg, dict):
        raise ValueError("config must be a JSON object")

    unknown_top = sorted(set(cfg.keys()) - ALLOWED_TOP_KEYS)
    if unknown_top:
        raise ValueError(f"unknown config key(s): {', '.join(unknown_top)}")

    data_raw = str(cfg.get("data_dir") or "").strip()
    if data_raw:
        if _has_placeholder(data_raw):
            raise ValueError("config 'data_dir' still contains a template placeholder")
        data_dir = expand_path(data_raw, base_dir=base_dir)
    elif base_dir is not None:
        data_dir = base_dir.resolve()
    else:
        data_dir = Path(__file__).resolve().parent

    host_raw = str(cfg.get("host_name") or "").strip()
    if host_raw.lower() == "your-computer-name" or _has_placeholder(host_raw):
        raise ValueError("config 'host_name' still contains a template placeholder")
    host_name = host_raw or socket.gethostname().lower()

    gh_raw = str(cfg.get("gh_path") or "").strip()
    if _has_placeholder(gh_raw):
        raise ValueError("config 'gh_path' still contains a template placeholder")
    gh_path: Path | str = expand_path(gh_raw, base_dir=base_dir) if gh_raw else default_gh()

    if "projects" not in cfg:
        project = _parse_project_fields(cfg, data_dir, name=None)
        DATA_DIR = data_dir
        HOST_NAME = host_name
        GH = gh_path
        PROJECTS = [project]
        PROJECT_ERRORS = []
        apply_project_context(project)
        return

    mixed_keys = sorted(set(cfg.keys()) & LEGACY_PROJECT_KEYS)
    if mixed_keys:
        raise ValueError(f"config cannot mix 'projects' with top-level project key(s): {', '.join(mixed_keys)}")

    projects_raw = cfg.get("projects")
    if not isinstance(projects_raw, list) or not projects_raw:
        raise ValueError("config 'projects' must be a non-empty list")

    valid_projects: list[dict] = []
    project_errors: list[tuple[str, str]] = []
    seen_names: dict[str, str] = {}
    seen_dirs: dict[str, str] = {}
    accepted_project_scopes: list[tuple[str, Path, list[tuple[str, Path]]]] = []
    saw_disabled = False

    for idx, entry in enumerate(projects_raw):
        fallback_label = f"projects[{idx}]"
        if not isinstance(entry, dict):
            project_errors.append((fallback_label, "project entry must be a JSON object"))
            continue

        raw_name = entry.get("name")
        name_str = raw_name.strip() if isinstance(raw_name, str) else ""
        proj_label = name_str or fallback_label

        unknown_proj = sorted(set(entry.keys()) - ALLOWED_PROJECT_KEYS)
        if unknown_proj:
            project_errors.append((proj_label, f"unknown project key(s): {', '.join(unknown_proj)}"))
            continue

        if not name_str or _has_placeholder(name_str) or not PROJECT_NAME_RE.fullmatch(name_str):
            project_errors.append((proj_label, "project 'name' must match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"))
            continue
        name_key = name_str.lower()
        if name_key in seen_names:
            raise ValueError(f"duplicate project name '{name_str}' (conflicts with '{seen_names[name_key]}')")
        seen_names[name_key] = name_str

        enabled_val = entry.get("enabled", True)
        if type(enabled_val) is not bool:
            project_errors.append((name_str, "project 'enabled' must be a boolean"))
            continue

        if enabled_val is False:
            saw_disabled = True
            continue

        raw_pdir = entry.get("data_dir")
        if raw_pdir is not None and not isinstance(raw_pdir, str):
            project_errors.append((name_str, "project 'data_dir' must be a string"))
            continue
        pdir_str = (raw_pdir or "").strip()
        if pdir_str:
            if _has_placeholder(pdir_str):
                project_errors.append((name_str, "project 'data_dir' still contains a template placeholder"))
                continue
            proj_dir = expand_path(pdir_str, base_dir=data_dir)
        else:
            proj_dir = (data_dir / name_str).resolve()

        norm_dir = os.path.normcase(str(proj_dir))
        if norm_dir in seen_dirs:
            raise ValueError(
                f"project '{name_str}' data_dir ({proj_dir}) conflicts with project '{seen_dirs[norm_dir]}'"
            )
        seen_dirs[norm_dir] = name_str

        try:
            proj = _parse_project_fields(entry, proj_dir, name=name_str)
        except ValueError as error:
            project_errors.append((name_str, str(error)))
            continue

        # C4: reject ANY subtree overlap/containment across enabled projects' runtime directories
        # (including nested paths such as project A's inbox `shared` vs project B's `shared/failed`).
        proj_subtrees: list[tuple[str, Path]] = [("escalate", proj["escalate_dir"].resolve())]
        if proj["first_mate_enabled"]:
            proj_subtrees.append(("first_mate", proj["first_mate_inbox"].resolve()))
        for rkey, rinbox in proj["route_inboxes"].items():
            if rinbox is not None:
                proj_subtrees.append((f"routes.{rkey}", rinbox.resolve()))
        for other_name, other_dir, other_subtrees in accepted_project_scopes:
            for slot, spath in proj_subtrees:
                if _is_path_inside(other_dir, spath):
                    raise ValueError(
                        f"project '{other_name}' data_dir ({other_dir}) overlaps project '{name_str}' {slot} ({spath})"
                    )
                if not _is_path_inside(proj_dir, other_dir) and _is_path_inside(spath, other_dir):
                    raise ValueError(
                        f"project '{name_str}' {slot} ({spath}) falls inside project '{other_name}' data_dir ({other_dir})"
                    )
                for other_slot, other_spath in other_subtrees:
                    if _paths_overlap(spath, other_spath):
                        raise ValueError(
                            f"project '{name_str}' {slot} ({spath}) overlaps '{other_name}:{other_slot}' ({other_spath})"
                        )
            for other_slot, other_spath in other_subtrees:
                if _is_path_inside(proj_dir, other_spath):
                    raise ValueError(
                        f"project '{name_str}' data_dir ({proj_dir}) overlaps '{other_name}:{other_slot}' ({other_spath})"
                    )
                if not _is_path_inside(other_dir, proj_dir) and _is_path_inside(other_spath, proj_dir):
                    raise ValueError(
                        f"project '{other_name}' {other_slot} ({other_spath}) falls inside project '{name_str}' data_dir ({proj_dir})"
                    )
        accepted_project_scopes.append((name_str, proj_dir, proj_subtrees))

        valid_projects.append(proj)

    if not valid_projects and not saw_disabled:
        first_name, first_err = project_errors[0]
        raise ValueError(f"no valid projects configured ({first_name}: {first_err})")

    DATA_DIR = data_dir
    HOST_NAME = host_name
    GH = gh_path
    PROJECTS = valid_projects
    PROJECT_ERRORS = project_errors
    if valid_projects:
        apply_project_context(valid_projects[0])
    else:
        PROJECT_NAME = None
        PROJECT_DIR = data_dir
        ROOT = data_dir
        ESCALATE_REPO = ""
        REPO = ""
        DUTY_ISSUE = ""
        MANAGED_LABEL = "新轨"
        FIRST_MATE_ENABLED = False
        FIRST_MATE_INBOX = data_dir / "first-mate"
        ESCALATE_DIR = data_dir / "escalate"
        ROUTE_CONFIGS = {}
        MANAGER_ROUTES = {}
        ROUTE_INBOXES = {}
        FILE_WAITERS = ()
        UNBOUND_FIRST_LINE = {}
        WAITER_NAMES = {"first_mate": "大副"}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def run_command(args, timeout, env=None):
    cmd_env = {**os.environ, **(env or {})}
    cwd = DATA_DIR if DATA_DIR.exists() else Path(__file__).resolve().parent
    kwargs = {
        "cwd": cwd,
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "timeout": timeout,
        "env": cmd_env,
    }
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return subprocess.run([str(arg) for arg in args], **kwargs)


def github_read(endpoint, paginated):
    for attempt in range(2):
        try:
            flags = ["--paginate", "--slurp"] if paginated else []
            result = run_command([GH, "api", "--method", "GET", *flags, endpoint], 25)
        except subprocess.TimeoutExpired:
            if attempt == 0:
                continue
            raise
        if result.returncode == 0:
            pages = json.loads(result.stdout)
            if not paginated:
                if not isinstance(pages, dict):
                    raise ValueError(f"unexpected GitHub object for {endpoint}")
                return pages
            if not isinstance(pages, list) or any(not isinstance(page, list) for page in pages):
                raise ValueError(f"unexpected GitHub pagination for {endpoint}")
            return [item for page in pages for item in page]
        error = result.stderr.decode("utf-8", errors="replace").strip()
        if attempt or not re.search(r"EOF|connection reset|timed out|HTTP 50[234]", error, re.I):
            raise RuntimeError(f"gh exit {result.returncode}: {error[:400]}")


def github_pages(endpoint):
    return github_read(endpoint, paginated=True)


def github_issue(number):
    return github_read(f"{REPO}/issues/{number}", paginated=False)


def comment_activity(comment):
    return comment.get("updated_at") or comment["created_at"]


def running_session(comments, endpoint):
    for comment in sorted(comments, key=lambda c: (comment_activity(c), c["id"]), reverse=True):
        for match in BINDING_BLOCK.finditer(comment.get("body") or ""):
            try:
                binding = json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
            if not isinstance(binding, dict) or binding.get("endpoint") != endpoint:
                continue
            session = binding.get("session_id")
            if (binding.get("status") == "进行中" and isinstance(session, str)
                    and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", session)):
                return session
            return None
    return None


def first_json(pattern, text):
    for match in pattern.finditer(text or ""):
        try:
            value = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def pr_ci_results(numbers, pages=None, get=None):
    """{issue: {pr: latest completed ci-required run on the PR head}} for open PRs titled "[#issue]"."""
    pages = pages or github_pages
    get = get or (lambda endpoint: github_read(endpoint, paginated=False))
    found = {number: {} for number in numbers}
    for pr in pages(f"{REPO}/pulls?state=open&per_page=100"):
        linked = set(PR_ISSUE.findall(pr.get("title") or "")) & found.keys()
        if not linked:
            continue
        sha = pr["head"]["sha"]
        runs = get(f"{REPO}/commits/{sha}/check-runs?check_name={CI_CHECK}&per_page=100").get("check_runs") or []
        done = [run for run in runs if run.get("status") == "completed"]
        if not done:
            continue
        run = max(done, key=lambda r: r["id"])
        for number in linked:
            found[number][str(pr["number"])] = {
                "sha": sha,
                "run": run["id"],
                "result": run.get("conclusion"),
                "at": run.get("completed_at") or utc_now(),
            }
    return found


def _markdown_table_rows(section_text):
    """Yield cell lists for markdown table lines (excluding divider rows)."""
    for line in (section_text or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        inner = stripped[1:]
        if inner.endswith("|"):
            inner = inner[:-1]
        raw_cells = inner.split("|")
        cells = [cell.strip() for cell in raw_cells]
        if cells and all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        yield cells


def _first_mate_header_session(body: str) -> str | None:
    """Extract the session ID from a `大副｜<software>｜<session_id>` first line, or None."""
    first = (body or "").replace("\r\n", "\n").partition("\n")[0].strip()
    match = FIRST_MATE_HEADER_RE.match(first)
    return match.group(1) if match else None


def _is_project_first_mate_comment(body: str, project_first_mates: set[str] | None) -> bool:
    """In projects mode, return True iff the comment's first line identifies a first mate of this project."""
    if project_first_mates is None:
        return True
    sid = _first_mate_header_session(body)
    return sid is not None and sid in project_first_mates


def _parse_on_duty_session(body, *, allow_empty: bool = False) -> str | None:
    """Parse the on-duty first-mate session ID from `## 当前在岗大副`.

    When allow_empty is True (projects mode only), an empty table, a trailing heading without
    newline, or a single placeholder/empty-first-cell row returns None so the project preserves
    baseline and escalates to the Owner without failing the round. A missing heading or multiple
    data rows still raises ValueError (fail closed).
    """
    if not allow_empty:
        section = re.search(r"^## 当前在岗大副\s*\n(.*?)(?=^## |\Z)", body or "", re.MULTILINE | re.DOTALL)
        if not section:
            raise ValueError("duty issue has no current first-mate section (## 当前在岗大副)")
        rows = []
        for line in section.group(1).splitlines():
            if not line.startswith("|"):
                continue
            first = line.split("|", 2)[1].strip().strip("`")
            if first != "会话 ID" and not set(first) <= {"-", ":", " "}:
                rows.append(first)
        if len(rows) != 1 or not rows[0]:
            raise ValueError("duty issue must have one valid current first-mate session")
        return rows[0]

    section = re.search(r"^## 当前在岗大副[ \t]*(?:\r?\n(.*?))?(?=^## |\Z)", body or "", re.MULTILINE | re.DOTALL)
    if not section:
        raise ValueError("duty issue has no current first-mate section (## 当前在岗大副)")
    table_rows = list(_markdown_table_rows(section.group(1) or ""))
    if not table_rows:
        return None
    headers = [cell.strip() for cell in table_rows[0]]
    has_header = "会话 ID" in headers
    col = headers.index("会话 ID") if has_header else 0
    data_rows = [row for row in (table_rows[1:] if has_header else table_rows) if any(c.strip() for c in row)]
    if not data_rows:
        return None
    if len(data_rows) > 1:
        raise ValueError("duty issue must have one valid current first-mate session")
    raw = data_rows[0][col].strip().strip("`") if col < len(data_rows[0]) else ""
    if raw in EMPTY_ON_DUTY_VALUES or _has_placeholder(raw):
        return None
    return raw


def on_duty_session(body):
    """Parse the on-duty first-mate session ID from the `## 当前在岗大副` table."""
    return _parse_on_duty_session(body, allow_empty=False)


def on_duty_delivery(body) -> str | None:
    """Parse optional 投递方式 column from `## 当前在岗大副` for 0-backup or emergency takeover delivery."""
    section = re.search(r"^## 当前在岗大副\s*\n(.*?)(?=^## |\Z)", body or "", re.MULTILINE | re.DOTALL)
    if not section:
        return None
    rows = list(_markdown_table_rows(section.group(1)))
    if len(rows) < 2:
        return None
    headers = [cell.strip() for cell in rows[0]]
    if "投递方式" not in headers:
        return None
    idx = headers.index("投递方式")
    data = rows[1]
    if idx >= len(data):
        return None
    val = data[idx].strip().strip("`")
    if not val or val in ("-", "—"):
        return None
    if val not in VALID_FIRST_MATE_DELIVERIES:
        raise ValueError(f"duty issue ## 当前在岗大副 has invalid 投递方式 {val!r}")
    return val


def backup_first_mates(body):
    """Parse and validate backup first-mate roster from `## 备用大副` in the duty issue body.

    Returns [] when the `## 备用大副` heading is absent.
    In legacy single-project mode (PROJECT_NAME is None), requires all three duty roles in exact order:
    claude_waiter (Claude) > antigravity_relay (Antigravity) > codex_queue (Codex).
    In multi-project mode (PROJECT_NAME is not None), supports 0, 1, 2, or 3 valid roles (still rejecting
    malformed/placeholder/duplicate rows and enforcing REQUIRED_BACKUP_ORDER when all 3 roles are listed).
    """
    strict = PROJECT_NAME is None
    section = re.search(r"^## 备用大副[ \t]*(?:\r?\n(.*?))?(?=^## |\Z)", body or "", re.MULTILINE | re.DOTALL)
    if not section:
        return []
    rows = list(_markdown_table_rows(section.group(1) or ""))
    if not rows:
        if strict:
            raise ValueError("duty issue ## 备用大副 table must list all duty roles (Claude > Antigravity > Codex)")
        return []
    headers = [cell.strip() for cell in rows[0]]
    try:
        endpoint_idx = headers.index("执行端")
        session_idx = headers.index("会话 ID")
        delivery_idx = headers.index("投递方式")
    except ValueError as error:
        raise ValueError("duty issue ## 备用大副 table must include 执行端, 会话 ID, and 投递方式 columns") from error
    if len(rows) < 2:
        if strict:
            raise ValueError("duty issue ## 备用大副 table must list all duty roles (Claude > Antigravity > Codex)")
        return []
    rank_idx = headers.index("顺位") if "顺位" in headers else None

    entries = []
    seen_sessions: set[str] = set()
    seen_deliveries: set[str] = set()
    for row_index, cells in enumerate(rows[1:]):
        if all(not cell.strip() for cell in cells):
            continue
        if max(endpoint_idx, session_idx, delivery_idx) >= len(cells):
            if not strict:
                raise ValueError("duty issue ## 备用大副 row is missing required columns")
            continue
        endpoint = cells[endpoint_idx].strip().strip("`")
        session_id = cells[session_idx].strip().strip("`")
        delivery = cells[delivery_idx].strip().strip("`")
        invalid = (
            not endpoint
            or not session_id
            or not delivery
            or session_id in ("-", "—", "待登记")
            or session_id == ZERO_UUID
            or _has_placeholder(session_id)
            or _has_placeholder(endpoint)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", session_id)
            or delivery not in VALID_FIRST_MATE_DELIVERIES
        )
        if invalid:
            if not strict:
                raise ValueError(
                    f"duty issue ## 备用大副 has invalid row (endpoint={endpoint!r}, session_id={session_id!r}, delivery={delivery!r})"
                )
            continue
        if session_id in seen_sessions:
            if not strict:
                raise ValueError(f"duty issue ## 备用大副 has duplicate session_id ({session_id!r})")
            continue
        if not strict and delivery in seen_deliveries:
            raise ValueError(f"duty issue ## 备用大副 has duplicate delivery ({delivery!r})")
        seen_sessions.add(session_id)
        if not strict:
            seen_deliveries.add(delivery)
        rank_val = 10**9
        if rank_idx is not None and rank_idx < len(cells):
            raw_rank = cells[rank_idx].strip().strip("`")
            if raw_rank.isdigit():
                rank_val = int(raw_rank)
        entries.append((rank_val, row_index, {
            "endpoint": endpoint,
            "session_id": session_id,
            "delivery": delivery,
        }))
    entries.sort(key=lambda item: (item[0], item[1]))
    ordered = [item[2] for item in entries]
    deliveries = tuple(item["delivery"] for item in ordered)
    if strict:
        if deliveries != REQUIRED_BACKUP_ORDER:
            raise ValueError(
                "duty issue ## 备用大副 must list all duty roles in order "
                f"{' > '.join(REQUIRED_BACKUP_ORDER)} (got: {', '.join(deliveries) or 'empty'})"
            )
    elif len(ordered) == len(REQUIRED_BACKUP_ORDER) and deliveries != REQUIRED_BACKUP_ORDER:
        raise ValueError(
            "duty issue ## 备用大副 with 3 roles must be ordered "
            f"{' > '.join(REQUIRED_BACKUP_ORDER)} (got: {', '.join(deliveries)})"
        )
    return ordered


def on_duty_label(body, on_duty, backups=None):
    """Resolve a human-readable endpoint or software label for the on-duty first mate."""
    for entry in backups or ():
        if entry.get("session_id") == on_duty and entry.get("endpoint"):
            return entry["endpoint"]
    section = re.search(r"^## 当前在岗大副\s*\n(.*?)(?=^## |\Z)", body or "", re.MULTILINE | re.DOTALL)
    if section:
        rows = list(_markdown_table_rows(section.group(1)))
        if len(rows) >= 2:
            headers = [cell.strip() for cell in rows[0]]
            data = rows[1]
            for col in ("执行端", "软件"):
                if col in headers:
                    idx = headers.index(col)
                    if idx < len(data):
                        val = data[idx].strip().strip("`")
                        if val and val not in ("-", "—"):
                            return val
    return on_duty


def _codex_moment(due, created, title):
    """An undated action inherits its title's day, otherwise the local comment day."""
    today = datetime.fromisoformat(created).astimezone(SGT).date()
    days = [due.date().isoformat()]
    if due.date() == today:
        days.append("今天")
    elif due.date() == today - timedelta(days=1):
        days.append("昨天")
    dates = re.findall(r"今天|昨天|[0-9]{4}-[0-9]{2}-[0-9]{2}", title)
    clock = due.strftime("%H:%M:%S") if due.second else due.strftime("%H:%M") + "(?::00)?"
    if due.hour < 10:
        clock = "0?" + clock[1:]
    # A local clock with an explicit UTC offset is one appointment, not two clocks.
    clock += r"(?:[ \t]*\+08:00)?"
    times = re.findall(r"(?<![0-9])[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?(?:[ \t]*[+-]\d\d:\d\d)?", title)
    if any(day not in days for day in dates) or any(not re.fullmatch(clock, t) for t in times):
        return None
    day = "(?:" + "|".join(days) + ")"
    if dates or today == due.date():
        day += "?"
    return rf"{day}\s*{clock}\s*"


def _codex_actions(parts, action, due, created, session, manager, moment, timed_title):
    """Interpret action, target and correction clauses in their own appointment context."""
    actions = {}
    targets = set()
    current = True
    correction = False
    timed = timed_title
    for index, part in enumerate(parts):
        if re.search(r"[?？]", part):
            timed = timed_title
            continue
        if index == 0 and re.search(r"(?:更正|纠正|撤回)$", part):
            correction = True
        history_prefix = False
        for clause in re.split(r"[,，]", part):
            clause = clause.strip()
            if not clause:
                continue
            if re.match(r"指的是|说的是|并非本", clause):
                actions.clear()
                continue
            if re.match(r"更正|纠正|撤回", clause):
                correction = True
                clause = re.sub(r"^(?:更正|纠正|撤回)[：:]?\s*", "", clause)
            # A following recipient field inherits the last topic. Test the whole
            # clause: a date or a round can be the object of a negative verb.
            if re.search(r"上(?:一)?轮|上次|历史", clause):
                current = False
                timed = False
                history_prefix = not correction
                continue
            if history_prefix and not correction and not re.search(r"本(?:次|轮)|这次", clause):
                continue
            if due and re.search(r"今天|昨天|\d{4}-\d\d-\d\d|\d{1,2}:\d\d", clause):
                current = _codex_moment(due, created, clause) is not None
                # A dated introduction can scope subsequent clauses in this
                # correction. An unrelated time must not anchor a later denial.
                timed = current and (timed_title or bool(re.search(moment, clause)))
            elif re.search(r"本(?:次|轮)|这次", clause):
                current = True
            if not current:
                continue
            if manager and due:
                field = re.match(r"(?:收件|目标|原绑定|工程师|评审者)会话(?: ID)?[：: ]\s*`?([A-Za-z0-9_-]+)", clause)
                recipient = re.search(r"(?:已转发[给至]|未能唤醒)\s*`?([A-Za-z0-9_-]+)", clause)
                if field or recipient:
                    targets.add((field or recipient)[1])
            if not manager:
                clause = clause.replace("已经接手", "已接手")
            if re.fullmatch(action, clause):
                verb = re.search(r"已(接手|转发|处理|建|留)", clause)[1]
                actions[verb] = True
                correction = False
                continue
            denial = re.search(r"(?:未|没|没有)(?:实际)?(接手|转发|处理|建|留)", clause)
            if not denial or not (correction or denial[1] in actions):
                continue
            if due and denial[1] not in actions and not timed:
                continue  # a standalone correction must identify the appointment
            recipient = re.match(r"[给至]\s*`?([A-Za-z0-9_-]+)", clause[denial.end():])
            if not recipient or recipient[1] == session:
                if manager and recipient:
                    targets.add(recipient[1])
                actions[denial[1]] = False
    if targets and targets != {session}:
        return None, False  # A conflicting recipient also disqualifies an exception in the title.
    return actions, not manager or bool(targets)


def _codex_response(comments, number, source, route, wake):
    """Return ordered evidence. One speaker cannot retract another's action."""
    responses = []
    due = None
    if wake:
        due = datetime.fromisoformat(wake["due"]).astimezone(SGT)
    for comment in sorted(comments, key=lambda c: (c["created_at"], c["id"])):
        created = comment["created_at"]
        if comment_activity(comment) != created:
            continue
        if wake:
            if created < wake["due"]:
                continue
        elif (created, comment["id"]) <= (source["created_at"], source["id"]):
            continue

        header, _, text = (comment.get("body") or "").partition("\n")
        role = re.fullmatch(r"(组长|工程师|评审者)｜[^｜]+｜\s*`?([A-Za-z0-9_-]+)`?", header.strip())
        if not role:
            continue
        manager = role[1] == "组长"
        if manager:
            endpoint = re.search(r"(?m)^执行端[：:]\s*`?([^`\s]+)", text)
            if role[2] != route["session_id"] or (endpoint and endpoint[1] != route["endpoint"]):
                continue
        elif not wake or role[2] != wake["session"]:
            continue

        text = text.strip()
        title = re.match(rf"【{role[1]}\s*·\s*#{number}(?!\d)\s*(?:v([1-9][0-9]*)\s+)?([^】]*)】", text)
        context = ""
        if title:
            if not wake and title[1] not in (None, "1"):
                continue
            # A historical heading qualifies otherwise unmarked actions for both
            # events. Mixed headings still need a complete current action below.
            context = title[2]
            if re.search(r"上(?:一)?轮|上次|历史", context):
                context = " ".join(topic for topic in re.split(r"[与及和、，,｜|]", context)
                                   if re.search(r"(?<![非不])本(?:次|轮)(?!尚未|未|还没|没有)", topic))
                if not context:
                    continue
            text = context + "\n" + text[title.end():]
        elif text.startswith("【") and not text.startswith("【唤醒异常】"):
            continue
        text = re.sub(r"```.*?(?:```|\Z)", "", text, flags=re.S)
        # An example heading or introduction scopes the response. An independent
        # note mentioning a sample does not qualify a separate action sentence.
        if (re.search(r"示例|举例", context)
                or re.search(r"(?:^|[。！!\n是为])\s*(?:示例|举例)|(?:示例|举例)\s*[：:]", text)):
            continue
        parts = [re.sub(r"^本(?:次|轮)[：:]?\s*", "", p.strip()) for p in re.split(r"[。！!\n]", text)
                 if not re.search(r"示例|举例", p)]
        # A dispatcher can report a failed wake even though processing or forwarding did not happen.
        exception = r"(?:【唤醒异常】.*|(?:首派)?唤醒异常(?:[｜：，].*)?)"
        moment = None
        timed_title = False
        if not wake:
            action = r"首派已处理|已处理首派|已建工程师会话|已留启动卡片"
        else:
            moment = _codex_moment(due, created, context)
            if not moment:
                continue
            timed_title = len(re.findall(moment, context)) == 1
            if manager:
                forward = rf"已转发(?:[给至]\s*`?{re.escape(wake['session'])}`?)?"
                timed = rf"{moment}到点(?:通知)?[：:]?\s*"
                exception = rf"{timed}(?:{exception}|已取到原通知[，,]未能唤醒原工程师)"
                action = rf"{timed}(?:{forward}|已处理|已建工程师会话|已留启动卡片)|已转发\s*{moment}到点通知"
            else:
                task = rf"{moment}(?:约定的复核|到点复核|的复核|到点|约定)"
                action = rf"已接手\s*{task}|{task}已接手"
                if timed_title:
                    action += r"|已接手本(?:次|轮)(?:到点)?复核"
        failed = manager and any(re.fullmatch(exception, p) and (wake or "昨天" not in p)
                                 and not re.search(r"[?？]|上(?:一)?轮|上次|历史", p)
                                 for p in parts)
        actions, explicit = _codex_actions(parts, action, due, created, wake and wake["session"], manager,
                                            moment, timed_title)
        if actions is None:
            continue
        if failed:
            actions["异常"] = True
        for verb, accepted in actions.items():
            responses.append((created, int(comment["id"]), role[2] + "/" + verb, accepted, explicit or not wake))
    return responses


def _codex_candidate(issue, comments, source, pointer, dispatch, route, binding, binding_cid, wake):
    version = dispatch.get("version")
    owner = dispatch.get("first_mate_session_id")
    if (pointer.get("state") not in (None, "等负责人") or pointer.get("version") != version
            or not isinstance(version, str) or not re.fullmatch(r"v[1-9][0-9]*", version)
            or not isinstance(owner, str) or not owner.strip()
            or _dispatch_header_first_mate(source.get("body")) not in (None, owner)
            or len(POINTER.findall(issue["body"])) != 1 or len(DISPATCH.findall(source["body"])) != 1):
        return None
    candidate = {"dispatch_comment": str(source["id"]), "dispatch_first_mate": owner,
                 "created_at": source["created_at"], "version": version, "route": route["key"]}
    if not binding_cid and (version != "v1" or pointer.get("state") == "等负责人"):
        return candidate  # check ownership, but never start a first-dispatch clock
    worker = (binding or {}).get("session_id")
    if isinstance(worker, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", worker):
        candidate["binding_session"] = worker
        if binding.get("confirmed_version") == version:
            candidate["confirmed_session"] = worker
    if binding_cid and not wake:
        return candidate  # remember the binding even during a pause or a held batch
    # A broken binding must not turn into a new dispatch or expose an older waiting record.
    for c in comments:
        body = c.get("body") or ""
        if str(c["id"]) == binding_cid:
            candidate["binding_created"] = c["created_at"]
            header = body.partition("\n")[0]
            session = re.match(r"^(?:工程师|评审者)｜[^｜]+｜\s*`?([A-Za-z0-9_-]+)", header)
            if (session and session[1] != wake["session"]) or len(BINDING_BLOCK.findall(body)) != 1:
                return None
        elif re.search(r"(?m)^`{2,}agent-waker-binding", body):
            if (first_json(BINDING_BLOCK, body) or {}).get("endpoint"):
                continue
            # Ignore a broken record only if its endpoint is unambiguously someone else's.
            endpoints = set(re.findall(r'"endpoint"\s*:\s*"([^"]+)"', body))
            endpoints.update(re.findall(r"(?m)^执行端[：:][ \t]*`?([\w.-]+)`?[ \t]*\r?$", body))
            if len(endpoints) != 1 or route["endpoint"] in endpoints:
                return None
    return {
        **candidate,
        "due": wake["due"] if wake else None, "session": wake["session"] if wake else None,
        "response": _codex_response(comments, issue["number"], source, route, wake),
    }


def _bound_dispatch(item):
    """Identify a dispatch seen with a binding, including older project snapshots."""
    if "bound_dispatch" in item:
        return item["bound_dispatch"]
    if item.get("binding_comment") and item.get("dispatch_comment"):
        return [REPO, item.get("endpoint"), item["dispatch_comment"], item.get("dispatch_first_mate"),
                (item.get("info") or {}).get("version")]
    return None


def _defer_dispatch(snapshot, manager, number):
    """An unverified issue has neither progressed nor left its former route."""
    previous = (manager.get("baseline") or {}).get("issues", {}).get(number)
    if previous:
        snapshot.setdefault("issues", {})[number] = previous.copy()
    else:
        snapshot.get("issues", {}).pop(number, None)
    snapshot.get("left", {}).pop(number, None)


def _observe_codex_checks(state, current, managers, routes):
    """Keep the observation clock independent of a skipped or held delivery baseline."""
    fm = state.setdefault("first_mate", {})
    baseline = fm.get("baseline") or {}
    seen = fm.get("codex_observed", {}).copy()
    answered = set(fm.get("codex_answered", []))
    for number, item in current["issues"].items():
        check = item.pop("codex_candidate", None)
        endpoint = item.get("endpoint")
        if endpoint not in routes:
            continue
        if not check:
            continue
        scope = [REPO, number, endpoint]
        key = json.dumps(scope + [check["dispatch_comment"]])
        prior = seen.get(key, {})
        owner = check["dispatch_first_mate"]
        identity = [REPO, endpoint, check["dispatch_comment"], owner, check["version"]]
        mgr = state.get(check["route"], {})
        tracked = [mgr.get("baseline", {}), (mgr.get("pending") or {}).get("snapshot", {})]
        items = [old for snap in tracked if (old := snap.get("issues", {}).get(number))
                 and old.get("endpoint", endpoint) == endpoint and _bound_dispatch(old) in (None, identity)]
        if owner != current["on_duty"] and owner != prior.get("owner"):
            matches = [old for old in items if _matches_prior_tracked_dispatch(
                check["dispatch_comment"], owner, check["version"], check["created_at"],
                check.get("confirmed_session"), old)]
            if (key in seen or not matches or
                    (owner != baseline.get("on_duty") and not any(old.get("dispatch_comment") for old in matches))):
                # Never promote a version/session match to proof on the next poll or wake
                # the dispatcher for dropping the unverified issue. Keep duty directives.
                seen.setdefault(key, {"owner": None})
                _defer_dispatch(managers.get(check["route"], {}), mgr, number)
                continue
        dispatch = seen[key] = {**prior, "owner": owner}
        # A file batch may have kept the lead's snapshot behind the dispatcher's.
        # A past binding can rule out first assignment without proving ownership.
        for old in items:
            old_cid = old.get("binding_comment")
            if _bound_dispatch(old) != identity:
                # A pre-upgrade binding marker can disprove a first assignment.
                # It cannot authorize the dispatch or establish a new recipient.
                if (not old_cid or old.get("endpoint") != endpoint
                        or (old.get("info") or {}).get("version") != check["version"]
                        or (old.get("last_comment_at") and old["last_comment_at"] < check["created_at"])):
                    continue
            dispatch["bound"] = True
            observed = old.get("latest_binding")
            entry = item["comments"].get(old_cid)
            if not observed and old_cid and (not entry or entry[2] is None) and old.get("last_comment_at"):
                # Older snapshots lack the binding's own timestamp. Only a newer
                # binding can supersede it. A comment can outlive its binding block.
                observed = [old["last_comment_at"], int(old_cid)]
            if observed:
                dispatch["latest_binding"] = max(observed, dispatch.get("latest_binding", []))
        if not item.get("binding_comment") and dispatch.get("bound"):
            continue
        # The binding spans renewals, including polls before the new version is confirmed.
        binding_key = json.dumps(scope)
        record = seen[binding_key] = seen.get(binding_key, {}).copy()
        cid = item.get("binding_comment")
        if cid:
            # Preserve the newest binding across polls. Deleting it cannot reactivate an older wait.
            latest = [item["comments"][cid][0], int(cid)]
            previous = baseline.get("issues", {}).get(number, {})
            old_cid = previous.get("bound", {}).get(endpoint)
            if old_cid and old_cid in previous.get("comments", {}):
                old = [previous["comments"][old_cid][0], int(old_cid)]
                record["latest_binding"] = max(old, record.get("latest_binding", []))
            if latest < max(record.get("latest_binding", []), dispatch.get("latest_binding", [])):
                continue
            # The old 60-minute snapshot and paused/unconfirmed bindings still identify a worker.
            worker = check.get("binding_session")
            if worker:
                old_worker = record.get("session")
                if not old_worker and previous.get("endpoint") == endpoint:
                    old_worker = (previous.get("wake") or {}).get("session") or previous.get("running_session")
                if old_worker != worker:
                    # Without a prior identity (cold start or old paused snapshot) an unnamed
                    # receipt cannot be assigned to a worker observed only after that receipt.
                    record["session_since"] = latest[0]
                record["session"] = worker
            record["latest_binding"] = latest
            record["bound"] = True
        if "response" not in check or (not check["due"] and record.get("bound")):
            continue
        event = _codex_event(number, endpoint, check)
        # Retain the latest statement per speaker and action, including retractions.
        # Re-reading an older comment or editing it cannot undo a later correction.
        evidence = seen.get(event, {}).copy()
        for at, comment_id, actor, accepted, explicit in check["response"]:
            if not explicit and at <= record.get("session_since", ""):
                continue
            if [at, comment_id] > evidence.get(actor, [])[:2] and (accepted or actor in evidence):
                evidence[actor] = [at, comment_id, accepted]
        if evidence:
            seen[event] = evidence
            if any(entry[2] for entry in evidence.values()):
                answered.add(event)
            else:
                answered.discard(event)
        if event not in answered:
            if not check["due"] and "start" not in dispatch:
                # A previous version could have persisted the snapshot before
                # the observation index. Only this exact first dispatch qualifies.
                for snapshot in (baseline, (fm.get("pending") or {}).get("snapshot", {})):
                    saved = snapshot.get("issues", {}).get(number, {}).get("codex_check") or {}
                    if saved.get("event") == event and as_utc(saved.get("start")):
                        dispatch["start"] = saved["start"]
                        break
            item["codex_check"] = {
                "event": event, "version": check["version"], "session": check["session"],
                "due": check["due"], "start": check["due"] or dispatch.setdefault("start", utc_now()),
                "binding_created": check.get("binding_created"),
            }
    if seen != fm.get("codex_observed", {}) or answered != set(fm.get("codex_answered", [])):
        return {"codex_observed": seen, "codex_answered": sorted(answered)}
    return {}


def _select_first_mate_events(snapshot, routes):
    for item in snapshot["issues"].values():
        item.pop("wake" if item.get("endpoint") in routes else "codex_check", None)


def _codex_event(number, endpoint, check):
    identity = [REPO, number, endpoint]
    if check["due"]:
        return json.dumps(identity + [check["session"], check["due"]])
    return json.dumps(identity + [check["dispatch_comment"], "v1"])


def _windows_codex_routes():
    if sys.platform != "win32" or not FIRST_MATE_ENABLED:
        return {}
    return {r["endpoint"]: r for r in ROUTE_CONFIGS.values() if r["delivery"] == "codex_queue"}


def _uses_codex_queue(target):
    if target["from_table"]:
        return target["delivery"] == "codex_queue"
    session = target["session_id"]
    try:
        return first_mate_codex(session) and first_mate_registered() == session
    except (OSError, UnicodeError) as error:
        # An unreadable marker cannot enable the new check or block the dispatcher.
        logging.warning("FIRST_MATE_ROUTE_UNKNOWN%s %s", _target_tag("first_mate"), error)
        return False


def collect_first_mate(pages=None, get_issue=None):
    pages = pages or github_pages
    get_issue = get_issue or github_issue
    duty_text = get_issue(DUTY_ISSUE).get("body")
    on_duty = _parse_on_duty_session(duty_text, allow_empty=(PROJECT_NAME is not None))
    backups = backup_first_mates(duty_text)
    if on_duty is None:
        duty_comments = pages(f"{REPO}/issues/{DUTY_ISSUE}/comments?per_page=100")
        duty_items = {}
        for comment in duty_comments:
            body = (comment.get("body") or "").replace("\r\n", "\n")
            duty_items[str(comment["id"])] = [
                comment_activity(comment),
                body.startswith(WATCHER_SELF_PREFIXES),
            ]
        return {
            "on_duty": None,
            "on_duty_label": None,
            "backups": backups,
            "issues": {},
            "no_on_duty_comments": duty_items,
        }
    delivery = on_duty_delivery(duty_text) if PROJECT_NAME is not None else None
    label = on_duty_label(duty_text, on_duty, backups)
    project_first_mates = ({on_duty} | {b["session_id"] for b in backups}) if PROJECT_NAME is not None else None
    own = re.compile(r"^大副｜[^｜]*｜\s*`?" + re.escape(on_duty) + r"(?![A-Za-z0-9_-])")
    tracked = [
        i for i in pages(f"{REPO}/issues?state=open&per_page=100")
        if "pull_request" not in i and i.get("state") == "open" and str(i["number"]) != DUTY_ISSUE
        and MANAGED_LABEL in {label["name"] for label in i["labels"]}
    ]
    issues = {}
    codex_routes = _windows_codex_routes()
    for issue in [*tracked, {"number": DUTY_ISSUE}]:
        number = str(issue["number"])
        comments = pages(f"{REPO}/issues/{number}/comments?per_page=100")
        running = delivered = endpoint = binding_cid = wake = None
        if number != DUTY_ISSUE:
            pointer = first_json(POINTER, issue.get("body")) or {}
            source = next((c for c in comments if str(c["id"]) == str(pointer.get("comment_id"))), None)
            dispatch = first_json(DISPATCH, source.get("body")) if source else None
            if dispatch and isinstance(dispatch.get("endpoint"), str):
                endpoint = dispatch["endpoint"]
                binding, _, binding_cid = _latest_binding_comment(comments, endpoint)
                running = running_session(comments, endpoint)
                if pointer.get("state") != "等负责人":
                    delivered = delivered_binding_at(
                        comments, endpoint, number, dispatch.get("version"), project_first_mates=project_first_mates
                    )
                    if (binding and binding.get("status") == "等到点"
                            and binding.get("confirmed_version") == dispatch.get("version")):
                        due = as_utc(binding.get("next_wake_at"))
                        session = binding.get("session_id")
                        if due and isinstance(session, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", session):
                            wake = {"session": session, "due": due,
                                    "last_created": max(c["created_at"] for c in comments)}
        entry = {
            "comments": {
                str(c["id"]): first_mate_entry(
                    c, own, number != DUTY_ISSUE, endpoint, project_first_mates=project_first_mates
                )
                for c in comments
            },
            "last_comment_at": max(map(comment_activity, comments), default=""),
            "running_session": running,
        }
        if endpoint:
            entry["endpoint"] = endpoint
            if binding_cid is not None:
                entry["binding_comment"] = binding_cid
                entry["bound"] = {endpoint: binding_cid}
            else:
                entry["binding_errors"] = {
                    str(c["id"]): binding_parse_error(c.get("body"), endpoint)
                    for c in comments
                }
        if endpoint in codex_routes:
            candidate = _codex_candidate(issue, comments, source, pointer, dispatch,
                                         codex_routes[endpoint], binding, binding_cid, wake)
            if candidate:
                entry["codex_candidate"] = candidate
        if wake:
            entry["wake"] = wake
        if delivered:
            entry["delivered_at"] = delivered
        issues[number] = entry
    snapshot = {"on_duty": on_duty, "on_duty_label": label, "backups": backups, "issues": issues}
    if delivery is not None:
        snapshot["on_duty_delivery"] = delivery
    return snapshot


def first_mate_entry(comment, own, managed, endpoint, project_first_mates=None):
    """[last activity, quiet, binding status, worker]; an edit shows as a new activity time.

    Own comments and claims never wake. On a managed Issue a comment whose first line is a
    new-track role line (大副｜/组长｜/工程师｜/评审者｜) is quiet unless its first three lines
    contain 【唤醒异常】 or its second line starts 【组长 and contains 唤醒异常; such a comment
    still wakes when it holds a binding of the current dispatch's endpoint that is new or has
    changed to 等大副/已交付, or when it is a new 工程师｜/评审者｜ comment.
    In projects mode (`project_first_mates` provided), a `大副｜...` comment authored outside
    `project_first_mates` is treated as an external comment (quiet=False) so it wakes this
    project's on-duty first mate.
    """
    body = (comment.get("body") or "").replace("\r\n", "\n")
    first = body.partition("\n")[0].strip()
    if own.match(first) or body.startswith(CLAIM):
        return [comment_activity(comment), True, None]
    lines = body.split("\n")
    title = second_line(body)
    wake_mark = FIRST_MATE_WAKE_MARK in "\n".join(lines[:3]) or (
        title.startswith(FIRST_MATE_DISPATCHER_TITLE) and FIRST_MATE_WAKE_WORD in title
    )
    if project_first_mates is not None and first.startswith("大副｜"):
        is_quiet_role = _is_project_first_mate_comment(body, project_first_mates)
    else:
        is_quiet_role = bool(FIRST_MATE_ROLE_LINE.match(first))
    quiet = managed and is_quiet_role and not wake_mark
    status = None
    if managed and endpoint:
        for match in BINDING_BLOCK.finditer(body):
            try:
                binding = json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
            if isinstance(binding, dict) and binding.get("endpoint") == endpoint:
                status = binding.get("status")
                break
    return [
        comment_activity(comment),
        quiet,
        status,
        managed and first.startswith(FIRST_MATE_WORKER_LINES),
    ]


def second_line(body):
    """First non-empty line after the first newline, with leading whitespace stripped."""
    lines = (body or "").replace("\r", "").split("\n")
    for line in lines[1:]:
        stripped = line.lstrip()
        if stripped:
            return stripped
    return ""


def delivered_binding_at(comments, endpoint, number, version, project_first_mates=None):
    """Activity time of endpoint's latest binding when it is 已交付, confirms `version`,
    and no comment whose second line begins `【大副 · #<number> 暂不关单` came after it."""
    binding, at = latest_binding(comments, endpoint)
    if not binding or binding.get("status") != "已交付" or binding.get("confirmed_version") != version:
        return None
    defer = f"{FIRST_MATE_REPLY} · #{number} {DEFER_CLOSE}"
    if any(
        second_line(c.get("body")).startswith(defer)
        and _is_project_first_mate_comment(c.get("body") or "", project_first_mates)
        and comment_activity(c) > at
        for c in comments
    ):
        return None
    return at


def _latest_binding_comment(comments, endpoint):
    """(binding, activity, comment_id) of the latest valid binding of endpoint, or (None, None, None)."""
    for comment in sorted(comments, key=lambda c: (comment_activity(c), c["id"]), reverse=True):
        body = comment.get("body")
        if not isinstance(body, str):
            continue
        for match in BINDING_BLOCK.finditer(body):
            try:
                binding = json.loads(match.group(1))
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
            if isinstance(binding, dict) and binding.get("endpoint") == endpoint:
                return binding, comment_activity(comment), str(comment["id"])
    return None, None, None


def latest_binding(comments, endpoint):
    """(binding, activity time of its comment) of the latest binding of endpoint, or (None, None)."""
    binding, at, _ = _latest_binding_comment(comments, endpoint)
    return binding, at


def binding_parse_error(body, endpoint):
    """Return a short Chinese parse-failure reason when body has no valid binding for endpoint, else None."""
    text = body if isinstance(body, str) else ""
    matched_block = False
    json_error = False
    for match in BINDING_BLOCK.finditer(text):
        matched_block = True
        try:
            binding = json.loads(match.group(1))
        except (json.JSONDecodeError, TypeError, ValueError):
            json_error = True
            continue
        if not isinstance(binding, dict):
            json_error = True
            continue
        if binding.get("endpoint") == endpoint:
            return None
    if json_error:
        return "JSON 解析失败"
    if matched_block:
        return "绑定块解析失败（未匹配当前执行端）"
    if not text.strip():
        return "绑定块缺失（正文为空）"
    if BROKEN_BINDING_FENCE.search(text):
        return "代码围栏损坏"
    return "绑定块缺失"


def as_utc(value):
    """An ISO time with a timezone as a GitHub-style UTC string, else None."""
    try:
        when = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        return None
    return when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def cached(pages):
    """One GitHub read per endpoint per run, shared by every route."""
    memo = {}

    def read(endpoint):
        if endpoint not in memo:
            memo[endpoint] = pages(endpoint)
        return list(memo[endpoint])
    return read


def addressed_to(endpoint, body):
    """The second line is `【大副 · 致 …】` and lists endpoint among its recipients."""
    second = second_line(body)
    match = re.match(r"【大副 · 致 ([^】：:\r\n]*)", second)
    return bool(match) and re.search(
        rf"(?<![A-Za-z0-9_-]){re.escape(endpoint)}(?![A-Za-z0-9_-])", match[1]
    ) is not None


def manager_record(comments, endpoint, signature, exclude=()):
    """[[kind, ID]] from the newest 组长 record of an engineer session for this endpoint."""
    mark = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(endpoint)}(?![A-Za-z0-9_-])")
    for comment in sorted(comments, key=lambda c: (c["created_at"], c["id"]), reverse=True):
        lines = (comment.get("body") or "").replace("\r\n", "\n").split("\n")
        head = "\n".join(lines[:3])
        if "组长" not in head or not SESSION_RECORD.search(head):
            continue
        if not (signature.search(lines[0].strip()) or mark.search(head)):
            continue
        skip = set(exclude)
        if lines[0].startswith("组长｜"):
            skip.update(RECORD_ID.findall(lines[0]))
        found = []
        for token in RECORD_ID.findall("\n".join(lines)):
            if token not in skip and all(token != value for _, value in found):
                found.append(["定时任务" if token.startswith("schedule-") else "工程师会话", token])
        return found
    return []


def unbound_record(comments, endpoint, signature):
    """(phrase, created_at, comment ID) of the newest 组长 comment for this endpoint whose first
    three lines say 已建工程师会话 or 已留启动卡片 (and not 【唤醒异常】), else None."""
    mark = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(endpoint)}(?![A-Za-z0-9_-])")
    first_line = UNBOUND_FIRST_LINE.get(endpoint, signature)
    for comment in sorted(comments, key=lambda c: (c["created_at"], c["id"]), reverse=True):
        lines = (comment.get("body") or "").replace("\r\n", "\n").split("\n")
        head = "\n".join(lines[:3])
        found = UNBOUND_RECORD.search(head)
        first = lines[0].strip()
        if (found and "组长" in head and FIRST_MATE_WAKE_MARK not in head
                and (signature.search(first) or first_line.search(first) or mark.search(head))):
            return found[0], comment["created_at"], comment["id"]
    return None


def manager_issue(comments, source, dispatch, endpoint, signature, now, prior=None, project_first_mates=None):
    """Snapshot of one Issue dispatched to a 组长 route."""
    version = dispatch.get("version")
    binding, binding_at, binding_cid = _latest_binding_comment(comments, endpoint)
    prior_cid = (prior or {}).get("binding_comment") if (prior or {}).get("endpoint", endpoint) == endpoint else None
    comment_ids = {str(c["id"]) for c in comments}
    if binding is not None:
        known_binding_cid = binding_cid
        binding_broken = False
    elif prior_cid is not None and str(prior_cid) in comment_ids:
        known_binding_cid = str(prior_cid)
        binding_broken = True
    else:
        known_binding_cid = None
        binding_broken = False
    triggers = {}
    if binding is None and not binding_broken:
        triggers[f"unbound:{version}"] = [source["created_at"], f"新单（派单 {version}，没有本执行端的绑定）"]
    elif binding is not None:
        confirmed = binding.get("confirmed_version")
        if confirmed != version:
            triggers[f"version:{version}"] = [
                source["created_at"],
                f"派单版本变了（工程师确认 {confirmed}，当前 {version}）",
            ]
        due = as_utc(binding.get("next_wake_at"))
        if due and due <= as_utc(now):
            triggers[f"due:{binding['next_wake_at']}"] = [due, "到点（next_wake_at）"]
    if binding is None and not binding_broken:
        record = unbound_record(comments, endpoint, signature)
        if record:
            start = max(record[1], source["created_at"], key=as_utc)
            waited = _age(now, start)
            if waited >= timedelta(minutes=STALL_MINUTES):
                triggers[f"unbound_record:{version}:{record[2]}"] = [
                    now,
                    f"{UNBOUND_NOTICE}{record[0]} {waited // timedelta(minutes=1)} 分钟仍没有绑定",
                ]
    replies = {
        str(c["id"]): c["created_at"]
        for c in comments
        if second_line(c.get("body")).startswith(FIRST_MATE_REPLY)
        and "```agent-waker-dispatch" not in (c.get("body") or "")
        and _is_project_first_mate_comment(c.get("body") or "", project_first_mates)
    }
    session = running_session(comments, endpoint)
    last = max(map(comment_activity, comments), default="")
    if session and last and _age(now, last) >= timedelta(minutes=STALL_MINUTES):
        triggers[f"stall:{last}"] = [
            now,
            f"{STALL_NOTICE}会话 {session} 进行中已 {_age(now, last) // timedelta(minutes=1)} "
            "分钟无动静，请核对该会话是否仍在运行",
        ]
    others = {}
    for comment in comments:
        cid = str(comment["id"])
        if binding_broken and cid == known_binding_cid:
            continue
        body = comment.get("body") or ""
        first = body.partition("\n")[0].strip()
        if not (ROLE_LINE.match(first) or signature.search(first) or "```agent-waker-" in body):
            others[cid] = comment["created_at"]
    info = {
        "version": version,
        "status": binding.get("status") if binding else None,
        "session": binding.get("session_id") if binding else None,
        "record": manager_record(comments, endpoint, signature, {dispatch.get("first_mate_session_id")}),
    }
    result = {
        "triggers": triggers,
        "others": others,
        "replies": replies,
        "info": info,
        "running_session": session,
        "last_comment_at": last,
    }
    if known_binding_cid is not None:
        result["endpoint"] = endpoint
        result["binding_comment"] = known_binding_cid
    if endpoint in _windows_codex_routes():
        # Single-project snapshots do not attest to ownership. Store only the
        # association with a binding, separate from the verified dispatch fields.
        identity = [REPO, endpoint, str(source["id"]), dispatch.get("first_mate_session_id"), version]
        same = _bound_dispatch(prior or {}) == identity
        if binding_cid or same:
            result["bound_dispatch"] = identity
            latest = (prior or {}).get("latest_binding", []) if same else []
            if binding_cid:
                latest = max(latest, [binding_at, int(binding_cid)])
            if latest:
                result["latest_binding"] = latest
    if PROJECT_NAME is not None:
        result["dispatch_comment"] = str(source["id"])
        result["dispatch_first_mate"] = str(dispatch.get("first_mate_session_id") or "").strip()
    return result


def _dispatch_header_first_mate(body: str) -> str | None:
    """If the dispatch comment's first line starts with 大副｜, return its session ID (or '' if malformed); else None."""
    first = (body or "").replace("\r\n", "\n").partition("\n")[0].strip()
    if not first.startswith("大副｜"):
        return None
    match = re.match(r"^大副｜[^｜]*｜\s*`?([A-Za-z0-9_-]+)`?(?![A-Za-z0-9_-])", first)
    return match.group(1) if match else ""


def _matches_prior_tracked_dispatch(
    comment_id: str,
    dispatch_fm: str,
    version: str | None,
    created_at: str | None,
    confirmed_session: str | None,
    prior_item: dict | None,
) -> bool:
    """Match an already tracked dispatch in a manager baseline or pending snapshot."""
    if not isinstance(prior_item, dict):
        return False
    prior_cid = prior_item.get("dispatch_comment")
    if prior_cid is not None:
        return comment_id == str(prior_cid) and dispatch_fm == str(prior_item.get("dispatch_first_mate") or "")
    # Pre-S1 baseline snapshot (no dispatch_comment yet): match version + original dispatch timestamp or bound session.
    if version is None or (prior_item.get("info") or {}).get("version") != version:
        return False
    triggers = prior_item.get("triggers") or {}
    for key in (f"unbound:{version}", f"version:{version}"):
        entry = triggers.get(key)
        if isinstance(entry, list) and entry and entry[0] == created_at:
            return True
    if confirmed_session and confirmed_session == (prior_item.get("info") or {}).get("session"):
        src_at = as_utc(created_at)
        last_at = as_utc(prior_item.get("last_comment_at"))
        return not last_at or (src_at is not None and src_at <= last_at)
    return False


def _is_authorized_dispatch(
    source: dict,
    dispatch: dict,
    comments: list[dict],
    endpoint: str,
    on_duty: str | None,
    prior_items: list[dict],
) -> bool:
    """M1 ① (C5): accept a dispatch iff authored by current on_duty OR proven already tracked pre-handover."""
    dispatch_fm = str(dispatch.get("first_mate_session_id") or "").strip()
    if not dispatch_fm:
        return False
    header_fm = _dispatch_header_first_mate(source.get("body") or "")
    if header_fm is not None and header_fm != dispatch_fm:
        return False
    if on_duty and dispatch_fm == on_duty:
        return True
    version = dispatch.get("version")
    binding, _, _ = _latest_binding_comment(comments, endpoint)
    session = binding.get("session_id") if binding and binding.get("confirmed_version") == version else None
    return any(
        _matches_prior_tracked_dispatch(str(source["id"]), dispatch_fm, version, source.get("created_at"),
                                        session, prior_item)
        for prior_item in prior_items
    )


def _filter_dispatches_without_duty(state, managers, pages):
    """A legacy duty read error must not bypass ownership checks on the manager path."""
    routes = _windows_codex_routes()
    fm = state.get("first_mate", {})
    roster = _effective_first_mate_roster(fm)
    if not routes:
        return
    target = _resolve_first_mate_target(roster) if roster else None
    if target and target["from_table"]:
        if target["delivery"] != "codex_queue":
            return
        registered = target["session_id"]
    else:
        try:
            registered = first_mate_registered()
            if not registered or not first_mate_codex(registered):
                return
        except (OSError, UnicodeError) as error:
            # The duty error is still reported after dispatch. A local read
            # failure removes registration evidence, not independent directives.
            logging.warning("FIRST_MATE_ROUTE_UNKNOWN%s %s", _target_tag("first_mate"), error)
            registered = None
    # Both reads come from the successful manager collection's per-tick cache.
    issues = {str(i["number"]): i for i in pages(f"{REPO}/issues?state=open&per_page=100")}
    for endpoint, route in routes.items():
        key = route["key"]
        current = managers.get(key, {}).get("issues", {})
        mgr = state.get(key, {})
        tracked = [mgr.get("baseline", {}), (mgr.get("pending") or {}).get("snapshot", {})]
        for number, item in list(current.items()):
            pointer = first_json(POINTER, issues[number].get("body")) or {}
            cid = str(pointer.get("comment_id"))
            comments = pages(f"{REPO}/issues/{number}/comments?per_page=100")
            source = next(c for c in comments if str(c["id"]) == cid)
            dispatch = first_json(DISPATCH, source.get("body"))
            owner = dispatch.get("first_mate_session_id")
            seen = fm.get("codex_observed", {}).get(json.dumps([REPO, number, endpoint, cid]), {})
            # Never upgrade a mere version/session match into proof of ownership.
            exact = [old for snap in tracked if (old := snap.get("issues", {}).get(number))
                     and old.get("dispatch_comment") and old.get("endpoint", endpoint) == endpoint]
            # Local registration can corroborate a new order and its directive.
            # An old order still needs its original duty or verified dispatch evidence.
            previous = (mgr.get("baseline") or {}).get("issues", {}).get(number)
            trusted = registered if not previous else roster.get("on_duty")
            if owner and seen.get("owner") == owner:
                trusted = owner
            if previous and owner == (fm.get("baseline") or {}).get("on_duty") and "owner" not in seen:
                exact.append(previous)
            if not _is_authorized_dispatch(source, dispatch, comments, endpoint, trusted, exact):
                _defer_dispatch(managers[key], mgr, number)
            elif owner != trusted and any(old.get("dispatch_comment") == cid for old in exact):
                # Preserve a proven pre-handover identity until the next successful read.
                item.update(dispatch_comment=cid, dispatch_first_mate=owner)


def collect_managers(
    pages=None,
    now=None,
    previous=None,
    ci=None,
    routes=None,
    get_issue=None,
    pending_snapshots=None,
):
    """{route key: snapshot} for every configured 组长 route, from one read of open Issues and duty issue."""
    pages = pages or github_pages
    now = now or utc_now()
    routes = MANAGER_ROUTES if routes is None else routes
    if not routes:
        return {}
    previous = previous or {}
    pending_snapshots = pending_snapshots or {}
    by_endpoint = {endpoint: key for key, (endpoint, _) in routes.items()}
    snaps = {key: {"format": MANAGER_FORMAT, "issues": {}, "duty_comments": {}, "left": {}} for key in routes}
    open_issues = {
        str(i["number"]): i for i in pages(f"{REPO}/issues?state=open&per_page=100")
        if "pull_request" not in i and i.get("state") == "open"
    }

    enforce_ownership = PROJECT_NAME is not None
    duty_loaded = False
    duty_on_duty: str | None = None
    duty_first_mates: set[str] | None = None

    def _load_duty_roster() -> tuple[str | None, set[str] | None]:
        nonlocal duty_loaded, duty_on_duty, duty_first_mates
        if not enforce_ownership:
            return None, None
        if duty_loaded:
            return duty_on_duty, duty_first_mates
        duty_loaded = True
        duty_issue_obj = open_issues.get(DUTY_ISSUE)
        duty_text = duty_issue_obj.get("body") if isinstance(duty_issue_obj, dict) else None
        if not isinstance(duty_text, str) or not duty_text.strip():
            duty_text = (get_issue or github_issue)(DUTY_ISSUE).get("body")
        duty_on_duty = _parse_on_duty_session(duty_text, allow_empty=True)
        duty_backups = backup_first_mates(duty_text)
        duty_first_mates = ({duty_on_duty} if duty_on_duty else set()) | {b["session_id"] for b in duty_backups}
        return duty_on_duty, duty_first_mates

    for number, issue in open_issues.items():
        if number == DUTY_ISSUE or MANAGED_LABEL not in {label["name"] for label in issue["labels"]}:
            continue
        pointer = first_json(POINTER, issue.get("body")) or {}
        comments = pages(f"{REPO}/issues/{number}/comments?per_page=100")
        source = next((c for c in comments if str(c["id"]) == str(pointer.get("comment_id"))), None)
        dispatch = first_json(DISPATCH, source.get("body")) if source else None
        if not dispatch or dispatch.get("endpoint") not in by_endpoint:
            continue
        key = by_endpoint[dispatch["endpoint"]]
        endpoint, signature = routes[key]
        prior_issue = ((previous.get(key) or {}).get("issues") or {}).get(number)
        pending_issue = ((pending_snapshots.get(key) or {}).get("issues") or {}).get(number)
        on_duty, project_first_mates = _load_duty_roster()
        if enforce_ownership:
            prior_items = [item for item in (prior_issue, pending_issue) if isinstance(item, dict)]
            if not _is_authorized_dispatch(source, dispatch, comments, endpoint, on_duty, prior_items):
                continue
        snaps[key]["issues"][number] = manager_issue(
            comments,
            source,
            dispatch,
            endpoint,
            signature,
            now,
            prior=prior_issue,
            project_first_mates=project_first_mates,
        )
    numbers = [number for snap in snaps.values() for number in snap["issues"]]
    if ci is not None and numbers:
        try:
            results = ci(numbers)
        except Exception as error:
            logging.error("FAILED%s ci read %s: %s", _target_tag("managers"), type(error).__name__, error)
            results = None
        for key, snap in snaps.items():
            known = (previous.get(key) or {}).get("issues") or {}
            for number, item in snap["issues"].items():
                if results is None:
                    item["triggers"].update(
                        {k: v for k, v in ((known.get(number) or {}).get("triggers") or {}).items()
                         if k.startswith("ci:")}
                    )
                    continue
                for pr, run in (results.get(number) or {}).items():
                    result = CI_RESULTS.get(run["result"], run["result"])
                    item["triggers"][f"ci:{pr}:{run['run']}:{run['result']}"] = [
                        run["at"],
                        f"PR #{pr} {CI_NOTICE}{result}（提交 {run['sha'][:7]}）",
                    ]
    for key, snap in snaps.items():
        for number in sorted(set((previous.get(key) or {}).get("issues") or ()) - snap["issues"].keys()):
            if number in open_issues:
                snap["left"][number] = open_issues[number]["updated_at"]
    directives = pages(f"{REPO}/issues/{DUTY_ISSUE}/comments?per_page=100")
    for key, (endpoint, signature) in routes.items():
        duty_comments = {}
        for c in directives:
            cid = str(c["id"])
            body = c.get("body") or ""
            matched = addressed_to(endpoint, body) and not signature.search(body.partition("\n")[0].strip())
            if matched and enforce_ownership:
                _, project_first_mates = _load_duty_roster()
                matched = _is_project_first_mate_comment(body, project_first_mates)
            duty_comments[cid] = c["created_at"] if matched else None
        snaps[key]["duty_comments"] = duty_comments
        snaps[key]["duty_texts"] = {
            cid: directive_text(c)
            for c in directives
            if snaps[key]["duty_comments"][cid := str(c["id"])] is not None
        }
    return snaps


def directive_text(comment):
    """Directive text after the second line (same recognition as second_line), truncated to DIRECTIVE_CHARS characters."""
    lines = (comment.get("body") or "").replace("\r\n", "\n").split("\n")
    start = next((i for i, line in enumerate(lines[1:], 1) if line.lstrip()), len(lines))
    text = "\n".join(lines[start + 1:]).strip()
    if len(text) > DIRECTIVE_CHARS:
        text = text[:DIRECTIVE_CHARS] + f"…（未完，见评论 {comment['id']}）"
    return text


def manager_changes(before, after, **_):
    changed = {}

    def add(number, when, kind):
        times = changed.setdefault(number, {})
        times[kind] = max(times.get(kind, ""), when)

    tracking = before.get("format") == MANAGER_FORMAT
    for number, item in after["issues"].items():
        prior = before.get("issues", {}).get(number)
        if tracking:
            seen = (prior or {}).get("triggers", {})
            for key, (when, kind) in item["triggers"].items():
                if key not in seen:
                    add(number, when, kind)
            if prior is not None:
                for key, when in item["others"].items():
                    if key not in prior.get("others", {}):
                        add(number, when, f"新评论 {key}（第一行不是角色名，多半是负责人本人）")
                item["others"] = {**prior.get("others", {}), **item["others"]}
                if "replies" in prior:
                    status = (item.get("info") or {}).get("status") or "未绑定"
                    for key, when in item.get("replies", {}).items():
                        if key not in prior["replies"]:
                            add(number, when, f"大副新回复（评论 {key}，工程师绑定状态“{status}”）")
                item["replies"] = {**prior.get("replies", {}), **item.get("replies", {})}
        stuck = item.get("stuck")
        if stuck and stuck != (prior or {}).get("stuck"):
            add(number, stuck["at"], f"{ENGINEER_NOTICE}{stuck['text']}（第 {stuck['n']} 次提醒）")
    for number, when in after.get("left", {}).items():
        if number in before.get("issues", {}):
            add(number, when, ROUTE_LEFT)
    texts = after.pop("duty_texts", {})
    if "duty_comments" in before:
        for key, when in after["duty_comments"].items():
            if key not in before["duty_comments"] and when is not None:
                text = texts.get(key)
                add(DUTY_ISSUE, when, f"大副点名（评论 {key}）" + (f"：{text}" if text else ""))
        after["duty_comments"] = {**before["duty_comments"], **after["duty_comments"]}
    return changed


def info_text(info):
    status = info.get("status")
    bound = f"绑定 {info.get('session') or '-'}（{status}）" if status is not None else "未绑定"
    record = "、".join(f"{kind} {value}" for kind, value in info.get("record") or []) or "无"
    return f"派单 {info.get('version')}｜{bound}｜组长记录：{record}"


def manager_message(key, changed, batch, current):
    header = (
        f"GitHub 有更新（项目 {PROJECT_NAME}，本机只读监听，批次 {batch}，新加坡时间）："
        if PROJECT_NAME
        else f"GitHub 有更新（本机只读监听，批次 {batch}，新加坡时间）："
    )
    prefix = f"[{PROJECT_NAME}] " if PROJECT_NAME else ""
    lines = [header]
    for number, events in sorted(changed.items(), key=lambda pair: int(pair[0])):
        details = [
            f"{datetime.fromisoformat(when).astimezone(SGT):%Y-%m-%d %H:%M:%S} {kind}"
            for kind, when in sorted(events.items())
        ]
        info = ((current.get("issues") or {}).get(number) or {}).get("info")
        lines.append(f"{prefix}#{number}  " + " / ".join(details) + (f"｜{info_text(info)}" if info else ""))
    if any(kind.startswith(UNBOUND_NOTICE) for events in changed.values() for kind in events):
        lines.append(f"未绑定提醒：按 #{DUTY_ISSUE} 与 rule/roles/dispatcher.md 写【唤醒异常】，不要重复建会话。")
    delivery = (ROUTE_CONFIGS.get(key) or {}).get("delivery")
    if delivery == "file_waiter":
        lines.append(f"请按开工说明【每次被叫醒】处理上面列出的单（#{DUTY_ISSUE} 一行是给本执行端的指示）。处理完重新起等待程序。")
        return "\n".join(lines)
    lines.append(f"请按 #{DUTY_ISSUE} 与 rule/roles/dispatcher.md 处理一次：例行情况照本通知做，信息对不上或标了异常时再只读 GitHub。")
    if delivery == "claude_waiter":
        new = sorted((n for n, events in changed.items() if any(k.startswith("新单") for k in events)), key=int)
        if new:
            lines.append(f"新单 {'、'.join('#' + n for n in new)}：有派单、无本执行端绑定，按 rule/roles/dispatcher.md 处理。")
        kinds = [kind for events in changed.values() for kind in events]
        if any(CI_NOTICE in kind and kind.startswith("PR #") for kind in kinds):
            lines.append("CI 结果：请给该单的工程师会话发消息转告结果，让它接着做（工程师不自己轮询 CI）。")
        if any(kind.startswith(ENGINEER_NOTICE) for kind in kinds):
            lines.append("工程师卡住：请给对应的工程师会话发一条消息叫醒，让它接着做；消息能把被停掉的会话拉起来。")
    return "\n".join(lines)


def manager_inbox(key):
    return ROUTE_INBOXES.get(key)


def _legacy_wake_session(delivery, number, due):
    """The old time marker survives session changes. Only a receipt names the notified worker."""
    receipt = delivery.get("receipt")
    if not receipt or receipt.startswith("failed:") or not as_utc(due):
        return None
    when = datetime.fromisoformat(due).astimezone(SGT)
    pattern = rf"{STALL_NOTICE}会话 ([A-Za-z0-9_-]+) 仍在等到点，原定 {when:%Y-%m-%d %H:%M:%S} \+08:00，"
    for kind in delivery.get("changes", {}).get(number, {}):
        match = re.match(pattern, kind)
        if match:
            return match[1]
    return None


def first_mate_changes(before, after, skipping=False, last_delivery=None, codex_routes=(), **_):
    changed = {}
    stall_notified = before.get("stall_notified", {}).copy()
    wake_notified = before.get("wake_notified", {}).copy()
    wake_receipts = before.get("wake_receipts", {}).copy()
    codex_notified = set(before.get("codex_notified", []))
    # Save the old identity before even a paused or unconfirmed snapshot can replace it.
    for number, due in list(wake_notified.items()):
        previous = before["issues"].get(number, {})
        endpoint = previous.get("endpoint")
        active = after["issues"].get(number, {}).get("endpoint") in codex_routes
        if sys.platform != "win32":
            continue
        worker = _legacy_wake_session(last_delivery or {}, number, due)
        if worker and number not in wake_receipts:
            # An old receipt names the worker but not the route. An ambiguous route only
            # suppresses the same worker at the same instant, never a different session.
            if set(previous.get("bound", {})) - {endpoint}:
                endpoint = None
            wake_receipts[number] = _codex_event(number, endpoint, {"session": worker, "due": due})
        # The original route deduplicates by issue and time even after a round
        # trip. Queue checks use the proven worker independently of that marker.
        if number in wake_receipts:
            if active:
                codex_notified.add(wake_receipts[number])
        elif number in after["issues"]:
            # A later ordinary batch can overwrite the receipt. The old snapshot is not proof
            # of who was notified, but it can rule out a binding created strictly afterwards.
            old = previous.get("wake") or {}
            evidence = previous.get("legacy_wait")
            delivered_at = as_utc((last_delivery or {}).get("at"))
            last_created = as_utc(old.get("last_created"))
            # With several historical endpoints the last wait need not be the one notified.
            if (not evidence and not (set(previous.get("bound", {})) - {endpoint})
                    and old.get("due") == due and old.get("session") and previous.get("binding_comment")
                    and endpoint and last_created and delivered_at and delivered_at >= due):
                evidence = {"due": due, "session": old["session"], "endpoint": endpoint,
                            "comment": previous["binding_comment"], "at": max(delivered_at, last_created)}
            if evidence and evidence["due"] == due:
                after["issues"][number]["legacy_wait"] = evidence

    def add(number, when, kind):
        times = changed.setdefault(number, {})
        times[kind] = max(times.get(kind, ""), when)

    for number, item in after["issues"].items():
        prior_issue = before["issues"].get(number, {})
        prior = prior_issue.get("comments", {})
        binding_errors = item.pop("binding_errors", {})
        bound = {**prior_issue.get("bound", {}), **item.get("bound", {})}
        broken_binding = dict(prior_issue.get("broken_binding", {}))
        endpoint = item.get("endpoint")
        broken_cid = None
        if endpoint:
            if item.get("binding_comment") is not None:
                bound[endpoint] = item["binding_comment"]
                broken_binding.pop(endpoint, None)
            else:
                known_cid = bound.get(endpoint)
                if known_cid is not None and known_cid in item["comments"]:
                    broken_cid = known_cid
                    when = item["comments"][known_cid][0]
                    marker = [known_cid, when]
                    if broken_binding.get(endpoint) != marker:
                        reason = binding_errors.get(known_cid) or "解析失败"
                        add(number, when, f"{MALFORMED_BINDING_NOTICE}（评论 {known_cid}，{reason}）")
                        broken_binding[endpoint] = marker
        if bound:
            item["bound"] = bound
        if broken_binding:
            item["broken_binding"] = broken_binding
        for key, (when, quiet, status, *worker) in item["comments"].items():
            if key == broken_cid:
                continue
            seen = prior.get(key)
            if seen is not None and seen[0] == when:
                continue
            was = seen[2] if seen is not None and len(seen) > 2 else None
            if (not quiet or (status in FIRST_MATE_WAKE_STATUSES and (seen is None or status != was))
                    or (seen is None and any(worker))):
                add(number, when, "新评论" if seen is None else "评论修改")
        item["comments"] = {**prior, **item["comments"]}
        session = item.get("running_session")
        activity = item.get("last_comment_at")
        if session and activity and activity > stall_notified.get(number, ""):
            now = utc_now()
            elapsed = datetime.fromisoformat(now) - datetime.fromisoformat(activity)
            if elapsed >= timedelta(minutes=STALL_MINUTES):
                minutes = elapsed // timedelta(minutes=1)
                add(number, now, f"{STALL_NOTICE}会话 {session} 进行中已 {minutes} 分钟无动静，请核对该会话是否仍在运行")
                stall_notified[number] = activity
        check = item.get("codex_check")
        if check and (check["due"] or endpoint not in bound):
            event = check["event"]
            now = utc_now()
            start = check["start"]
            minutes = _age(now, start) // timedelta(minutes=1)
            old = item.get("legacy_wait")
            newer = (old and (old["endpoint"] != endpoint or old["session"] != check["session"])
                     and old["comment"] != item.get("binding_comment") and check["binding_created"]
                     and check["binding_created"] > old["at"])
            unknown_legacy = check["due"] and ((check["due"] == wake_notified.get(number)
                                                and number not in wake_receipts and not newer)
                                               or _codex_event(number, None, check) in codex_notified)
            if not unknown_legacy and event not in codex_notified and minutes >= CODEX_CHECK_MINUTES:
                when = datetime.fromisoformat(start).astimezone(SGT)
                kind = f"到点 会话 {check['session']}" if check["due"] else "首派"
                add(number, now, f"{STALL_NOTICE}{ESCALATE_REPO} {check['version']} {endpoint} {kind}，"
                                 f"起点 {when:%Y-%m-%d %H:%M:%S} +08:00，已等 {minutes} 分钟未见响应，请核查")
                if not skipping:
                    codex_notified.add(event)
        wake = item.get("wake")
        if (wake and wake["due"] != wake_notified.get(number)
                and _codex_event(number, endpoint, wake) not in codex_notified
                and _codex_event(number, None, wake) not in codex_notified):
            now = utc_now()
            minutes = _age(now, max(wake["due"], wake["last_created"])) // timedelta(minutes=1)
            if minutes >= OVERDUE_WAKE_MINUTES:
                due = datetime.fromisoformat(wake["due"]).astimezone(SGT)
                add(number, now, f"{STALL_NOTICE}会话 {wake['session']} 仍在等到点，原定 {due:%Y-%m-%d %H:%M:%S} +08:00，"
                                 f"已连续 {minutes} 分钟无新评论，请核对是否已接手")
                if not skipping:
                    wake_notified[number] = wake["due"]
                    wake_receipts.pop(number, None)
                    item.pop("legacy_wait", None)
    if codex_notified:
        after["codex_notified"] = sorted(codex_notified)
    if wake_notified:
        after["wake_notified"] = wake_notified
    if wake_receipts:
        after["wake_receipts"] = wake_receipts
    if stall_notified:
        after["stall_notified"] = stall_notified
    close_notified = before.get("close_notified", {}).copy()
    for number, item in after["issues"].items():
        delivered = item.get("delivered_at")
        if not delivered or delivered <= close_notified.get(number, ""):
            continue
        now = utc_now()
        hours = (datetime.fromisoformat(now) - datetime.fromisoformat(delivered)) // timedelta(hours=1)
        if hours >= CLOSE_HOURS:
            add(number, now, f"已交付 {hours} 小时未关单：验收后关单，或写“{FIRST_MATE_REPLY} · #{number} {DEFER_CLOSE}：等…】”")
            if not skipping:
                close_notified[number] = delivered
    if close_notified:
        after["close_notified"] = close_notified
    after_shift_seq = after.get("on_duty_shift_seq")
    if after_shift_seq is not None:
        notified_seq = int(before.get("on_duty_notified_seq") or 0)
        if after_shift_seq > notified_seq:
            add(
                DUTY_ISSUE,
                utc_now(),
                f"{ON_DUTY_NOTICE_PREFIX}你已在岗，先读 #{DUTY_ISSUE} 最新的交接记录再处理",
            )
            after["on_duty_notified_seq"] = notified_seq if skipping else after_shift_seq
        else:
            after["on_duty_notified_seq"] = notified_seq
    else:
        last_notified = before.get("on_duty_notified") or before.get("on_duty")
        after_on_duty = after.get("on_duty")
        if last_notified and after_on_duty and last_notified != after_on_duty:
            add(
                DUTY_ISSUE,
                utc_now(),
                f"{ON_DUTY_NOTICE_PREFIX}你已在岗，先读 #{DUTY_ISSUE} 最新的交接记录再处理",
            )
            after["on_duty_notified"] = last_notified if skipping else after_on_duty
        elif last_notified or after_on_duty:
            after["on_duty_notified"] = last_notified or after_on_duty
    return changed


def batch_message(changed, batch):
    header = (
        f"GitHub 有更新（项目 {PROJECT_NAME}，本机只读监听，批次 {batch}，新加坡时间）："
        if PROJECT_NAME
        else f"GitHub 有更新（本机只读监听，批次 {batch}，新加坡时间）："
    )
    prefix = f"[{PROJECT_NAME}] " if PROJECT_NAME else ""
    lines = [header]
    for number, events in sorted(changed.items(), key=lambda pair: int(pair[0])):
        details = []
        for kind, value in sorted(events.items()):
            when = datetime.fromisoformat(value).astimezone(SGT)
            details.append(f"{when:%Y-%m-%d %H:%M:%S} {kind}")
        lines.append(f"{prefix}#{number}  " + " / ".join(details))
    lines.append(f"请按 #{DUTY_ISSUE} 与 rule/roles/dispatcher.md 处理一次，核对这些 Issue 及 #{DUTY_ISSUE} 中发给本执行端的新留言。执行前重读 GitHub。")
    return "\n".join(lines)


def batch_message_first_mate(changed, batch):
    rows = batch_message(changed, batch).rsplit("\n", 1)[0]
    return rows + (
        f"\n以上是受管 Issue 上工程师或评审者的新评论，绑定改为等大副或已交付、绑定损坏提醒、首行无角色、带【唤醒异常】的评论，"
        f"#{DUTY_ISSUE} 上别人的新评论或评论修改，以及卡住提醒或已交付未关单提醒。执行前重读 GitHub。"
    )


def notice_paths(batch, inbox):
    name = f"notice-{batch}.txt"
    return inbox / name, inbox / "delivered" / name


def deliver_notice_file(message, inbox):
    """Drop the notice for a waiter or relay; moving into delivered/ is the receipt."""
    batch = re.search(r"批次 ([0-9a-f]{32})", message)[1]
    notice, _ = notice_paths(batch, inbox)
    (inbox / "delivered").mkdir(parents=True, exist_ok=True)
    tmp = inbox / f".{notice.name}.tmp"
    tmp.write_text(message + "\n", encoding="utf-8")
    os.replace(tmp, notice)
    return None


def deliver_route(key, message):
    cfg = ROUTE_CONFIGS[key]
    if cfg["delivery"] == "codex_queue":
        return enqueue_thread(message, cfg["session_id"])
    return deliver_notice_file(message, cfg["inbox"])


def _write_atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _strip_first_mate_recipient(text: str) -> str:
    lines = text.rstrip("\r\n").split("\n")
    while lines and lines[-1].strip().startswith(RECIPIENT_LINE_PREFIX):
        lines.pop()
    return "\n".join(lines)


def _read_notice_recipient(path: Path) -> str | None:
    try:
        lines = path.read_text(encoding="utf-8").rstrip("\r\n").split("\n")
    except (OSError, UnicodeError):
        return None
    recipient = None
    for line in lines:
        trimmed = line.strip()
        if trimmed.startswith(RECIPIENT_LINE_PREFIX):
            recipient = trimmed[len(RECIPIENT_LINE_PREFIX):].strip() or None
    return recipient


def _tag_first_mate_recipient(text: str, session_id: str | None) -> str:
    body = _strip_first_mate_recipient(text)
    if not session_id:
        return body
    return f"{body}\n{RECIPIENT_LINE_PREFIX}{session_id}"


def write_first_mate_on_duty(session_id: str, endpoint_label: str, inbox: Path | None = None) -> None:
    """Atomically persist the effective on-duty first mate for wait scripts to read offline."""
    target_inbox = inbox or FIRST_MATE_INBOX
    path = target_inbox / ON_DUTY_FILE
    content = f"{session_id}\n{endpoint_label or session_id}\n"
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == content:
            return
    except (OSError, UnicodeError):
        pass
    _write_atomic_text(path, content)


def _sync_antigravity_marker(session_id: str | None, delivery: str | None, inbox: Path | None = None) -> None:
    """Keep first-mate/antigravity-session.txt aligned with the active delivery target."""
    target_inbox = inbox or FIRST_MATE_INBOX
    marker = target_inbox / "antigravity-session.txt"
    if delivery == "antigravity_relay" and session_id:
        try:
            if marker.is_file() and marker.read_text(encoding="utf-8-sig").strip() == session_id:
                return
        except (OSError, UnicodeError):
            pass
        _write_atomic_text(marker, session_id)
        return
    if not marker.exists():
        return
    if delivery in ("codex_queue", "claude_waiter"):
        marker.unlink(missing_ok=True)
        return
    try:
        existing = marker.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        marker.unlink(missing_ok=True)
        return
    if existing and existing != session_id:
        marker.unlink(missing_ok=True)


def _registered_first_mate_sender(expected_session):
    """Resolve compatibility delivery at the send boundary, after saving intent."""
    if expected_session in _dispatcher_session_ids():
        raise ValueError(f"first-mate session {expected_session} matches a local dispatcher route")
    registered = first_mate_registered()
    if registered != expected_session:
        raise RuntimeError("first-mate registration changed during delivery")
    if first_mate_codex(registered):
        return True, lambda message: enqueue_thread(_strip_first_mate_recipient(message), registered)
    return False, lambda message: deliver_notice_file(_tag_first_mate_recipient(message, registered), FIRST_MATE_INBOX)


def deliver_first_mate(message, expected_session, delivery=None):
    if expected_session in _dispatcher_session_ids():
        raise ValueError(f"first-mate session {expected_session} matches a local dispatcher route")
    if delivery == "codex_queue":
        _sync_antigravity_marker(expected_session, "codex_queue")
        return enqueue_thread(_strip_first_mate_recipient(message), expected_session)
    if delivery == "antigravity_relay":
        _sync_antigravity_marker(expected_session, "antigravity_relay")
        return deliver_notice_file(_tag_first_mate_recipient(message, expected_session), FIRST_MATE_INBOX)
    if delivery == "claude_waiter":
        _sync_antigravity_marker(expected_session, "claude_waiter")
        _write_atomic_text(FIRST_MATE_INBOX / "session.txt", expected_session)
        return deliver_notice_file(_tag_first_mate_recipient(message, expected_session), FIRST_MATE_INBOX)
    _, send = _registered_first_mate_sender(expected_session)
    return send(message)


def first_mate_registered():
    try:
        return (FIRST_MATE_INBOX / "session.txt").read_text(encoding="utf-8-sig").strip() or None
    except FileNotFoundError:
        return None


def first_mate_antigravity(session=None):
    expected = first_mate_registered() if session is None else session
    if not expected:
        return False
    try:
        agy_session = (FIRST_MATE_INBOX / "antigravity-session.txt").read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        return False
    return bool(agy_session) and agy_session == expected


def first_mate_codex(session=None):
    expected = first_mate_registered() if session is None else session
    if not expected:
        return False
    try:
        codex_session = (FIRST_MATE_INBOX / "codex-session.txt").read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        return False
    return bool(codex_session) and codex_session == expected


def claude_waiter_alive(inbox, pid_name="waiter.pid"):
    if inbox is None:
        return False
    try:
        pid = int((inbox / pid_name).read_text(encoding="utf-8-sig").strip())
    except (OSError, ValueError):
        return False
    if os.name != "nt":  # pragma: no cover - POSIX process check
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    finally:
        kernel32.CloseHandle(handle)


def last_model_reply(transcript, tail_bytes=4_000_000):
    try:
        with open(transcript, "rb") as handle:
            handle.seek(max(0, handle.seek(0, os.SEEK_END) - tail_bytes))
            lines = handle.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("type") == "assistant" and entry.get("madeBy") == "model":
            return entry.get("timestamp")
    return None


def claude_transcript(inbox):
    try:
        session = (inbox / "owner.txt").read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", session):
        return None
    return next((Path.home() / ".claude" / "projects").glob(f"*/{session}.jsonl"), None)


def _age(now, then):
    return datetime.fromisoformat(now) - datetime.fromisoformat(then)


def wake_reason(target_state, inbox, now, alive, last_reply, who="组长", *, first_mate=False, previous_batch=None):
    pending = target_state.get("pending")
    if pending and pending.get("awaiting_waiter") and (inbox / f"notice-{pending['id']}.txt").exists():
        waited = _age(now, pending["at"])
        key = f"untaken:{pending['id']}"
        if waited >= timedelta(minutes=UNTAKEN_MINUTES):
            return (
                key,
                f"有一条通知 {waited // timedelta(minutes=1)} 分钟没被取走（等待程序不在或不干活）",
            )
        if first_mate and any(
            kind.startswith(ON_DUTY_NOTICE_PREFIX) for kind in pending.get("changes", {}).get(DUTY_ISSUE, {})
        ):
            # A restarted waiter is not a receipt. Keep the same reason until the notice is taken.
            already_flagged = (target_state.get("wake") or {}).get("key") == key
            if already_flagged or (pending["id"] != previous_batch and not alive()):
                return key, "上岗通知尚未取走，写入时等待程序未运行"
    last = target_state.get("last_delivery") or {}
    if (not pending and last.get("written_at") and str(last.get("receipt", "")).startswith("waiter:")
            and _age(now, last["at"]) >= timedelta(minutes=NO_REPLY_MINUTES)):
        reply = last_reply()
        if reply is not None and datetime.fromisoformat(reply) < datetime.fromisoformat(last["written_at"]):
            return (
                f"noreply:{last['batch']}",
                f"通知已被取走 {_age(now, last['at']) // timedelta(minutes=1)} 分钟，{who}没有回应（被叫醒的那一轮可能卡住，或会话进程被停掉）",
            )
    if pending or alive():
        target_state.pop("waiter_down_since", None)
        return None
    since = target_state.setdefault("waiter_down_since", now)
    if _age(now, since) >= timedelta(minutes=WAITER_DOWN_MINUTES):
        return f"down:{since}", f"等待程序已停 {_age(now, since) // timedelta(minutes=1)} 分钟，下一条通知会送不到"
    return None


def claude_watchdog(path, state, inbox=None, alive=None, last_reply=None, target="claude", *, previous_batch=None):
    """Never raises: a watchdog problem must not affect delivery."""
    inbox = inbox or (FIRST_MATE_INBOX if target == "first_mate" else manager_inbox(target))
    if inbox is None:
        return
    try:
        target_state = state.setdefault(target, {})
        now = utc_now()
        who_label = WAITER_NAMES.get(target, "组长")
        found = wake_reason(
            target_state,
            inbox,
            now,
            alive or (lambda: claude_waiter_alive(inbox)),
            last_reply or (lambda: (lambda t: t and last_model_reply(t))(claude_transcript(inbox))),
            who=who_label,
            first_mate=target == "first_mate",
            previous_batch=previous_batch,
        )
        if found is None:
            if target_state.pop("wake", None) is not None:
                logging.info("WAKE_OK%s", _target_tag(target))
            save(path, state)
            return
        key, text = found
        previous = target_state.get("wake") or {}
        times = previous.get("times") or ([previous["at"]] if previous.get("at") else [])
        reflag = timedelta(minutes=REFLAG_MINUTES)
        if len(times) >= REMIND_LIMIT:
            if not previous.get("escalated") and _age(now, times[-1]) >= reflag:
                previous["escalated"] = now
                save(path, state)
                tried = "、".join(map(sgt_minute, times))
                escalate(
                    f"{target}-{uuid4().hex}",
                    escalation_body(
                        waiter_who(target, inbox),
                        times[0],
                        now,
                        text,
                        f"写 wake-needed 标记 {len(times)} 次（{tried}），组长的 30 分钟存活检查没有处理好"
                        if target in FILE_WAITERS else
                        f"存活检查发{'提醒' if target == 'first_mate' else '“查单”'}消息 {len(times)} 次（{tried}），没有恢复",
                    ),
                )
            else:
                save(path, state)
            return
        if previous.get("key") == key and _age(now, previous["at"]) < reflag:
            save(path, state)
            return
        target_state["wake"] = {"key": key, "at": now, "times": [*times, now]}
        save(path, state)
        flag = inbox / WAKE_FLAG
        tmp = inbox / f".{WAKE_FLAG}.tmp"
        tmp.write_text(f"{text}\n时间：{now}\n标记：{key}\n", encoding="utf-8")
        os.replace(tmp, flag)
        logging.warning("WAKE_FLAG%s key=%s", _target_tag(target), key)
    except Exception as error:  # noqa: BLE001
        logging.error("WAKE_FLAG_FAILED%s %s: %s", _target_tag(target), type(error).__name__, error)


def file_waiter_watchdog(path, state, target):
    inbox = manager_inbox(target)
    if inbox and ((inbox / WAITER_STARTED_FILE).exists() or (inbox / "lead.txt").exists()):
        claude_watchdog(
            path,
            state,
            inbox=inbox,
            alive=lambda: claude_waiter_alive(inbox),
            last_reply=lambda: None,
            target=target,
        )


RELAY_PID_FILE = "relay.pid"


def _relay_pid_target(target: str) -> tuple[Path, str]:
    """Return (inbox_dir, pid_filename) for probing the Antigravity relay sidecar.

    Legacy mode (PROJECT_NAME is None) strictly preserves the after probe order
    (antigravity_relay route inbox waiter.pid -> manager_inbox/antigravity waiter.pid),
    never reading first-mate/waiter.pid.
    In projects mode, shared first-mate/ uses dedicated relay.pid (avoiding collision with
    Claude's first-mate/waiter.pid), falling back to the project's antigravity_relay route
    inbox waiter.pid when relay.pid is absent.
    """
    if PROJECT_NAME is None:
        for cfg in ROUTE_CONFIGS.values():
            if cfg["delivery"] == "antigravity_relay" and cfg["inbox"] is not None:
                return cfg["inbox"], "waiter.pid"
        return manager_inbox(target) or (PROJECT_DIR / "antigravity"), "waiter.pid"
    if target == "first_mate":
        if (FIRST_MATE_INBOX / RELAY_PID_FILE).exists():
            return FIRST_MATE_INBOX, RELAY_PID_FILE
        for cfg in ROUTE_CONFIGS.values():
            if cfg["delivery"] == "antigravity_relay" and cfg["inbox"] is not None:
                return cfg["inbox"], "waiter.pid"
        return PROJECT_DIR / "antigravity", "waiter.pid"
    own_inbox = manager_inbox(target)
    if own_inbox is not None:
        return own_inbox, "waiter.pid"
    for cfg in ROUTE_CONFIGS.values():
        if cfg["delivery"] == "antigravity_relay" and cfg["inbox"] is not None:
            return cfg["inbox"], "waiter.pid"
    return PROJECT_DIR / "antigravity", "waiter.pid"


def _relay_pid_inbox(target: str) -> Path:
    return _relay_pid_target(target)[0]


def antigravity_watch(path, state, now=None, inbox=None, target="antigravity", session=None):
    """Never raises. Escalate once per backlog (>=10m) or failed\\ notice; clear on recovery."""
    try:
        now = now or utc_now()
        inbox = inbox or (FIRST_MATE_INBOX if target == "first_mate" else manager_inbox(target))
        if inbox is None or not inbox.exists():
            return
        target_state = state.setdefault(target, {})

        def written(p):
            return datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds").replace(
                "+00:00", "Z"
            )

        def issues(p):
            return "、".join(
                "#" + n for n in re.findall(r"^(?:\[[^\]]+\]\s+)?#(\d+)  ", p.read_text(encoding="utf-8"), re.M)
            ) or "-"

        waiting = sorted(inbox.glob("notice-*.txt"))
        last_ok = max(map(written, (inbox / "delivered").glob("notice-*.txt")), default="")
        failed = [p for p in (inbox / "failed").glob("notice-*.txt") if written(p) > last_ok]
        stale = [p for p in waiting if _age(now, written(p)) >= timedelta(minutes=AGY_BACKLOG_MINUTES)]
        if stale:
            p = stale[0]
            pid_inbox, pid_name = _relay_pid_target(target)
            relay = "在" if claude_waiter_alive(pid_inbox, pid_name) else "不在"
            found = (
                p,
                f"积压：{p.name}（{issues(p)}，{sgt_minute(written(p))} 写出）已 "
                f"{_age(now, written(p)) // timedelta(minutes=1)} 分钟没有被 sidecar 移走，sidecar {relay}运行",
                "sidecar 每 5 秒取一次通知，这一份一直没取走",
            )
        elif failed:
            p = max(failed, key=written)
            try:
                lines = (inbox / "sidecar.log").read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            reason = next(
                (line.split(f"FAILED {p.name} ", 1)[1] for line in reversed(lines) if f"FAILED {p.name} " in line),
                "sidecar.log 里没有记录",
            )[:200]
            found = (
                p,
                f"转送失败：{p.name}（{issues(p)}，{sgt_minute(written(p))} 写出）已进 `failed\\`；最后一次原因：{reason}",
                "sidecar 隔 60 秒重试，3 次都失败",
            )
        else:
            found = None
        if found is None:
            if not waiting and target_state.pop("relay_escalated", None):
                logging.info("ESCALATE_CLEAR%s", _target_tag(target))
                save(path, state)
            return
        if target_state.get("relay_escalated"):
            return
        p, situation, tried = found
        target_state["relay_escalated"] = now
        save(path, state)
        logging.error("ESCALATE%s %s", _target_tag(target), situation)
        if target == "first_mate":
            who = f"本机 Antigravity 大副会话（`{session or first_mate_registered() or '未登记'}`）的通知转送（插件 {RELAY_PLUGIN_NAME}）"
        else:
            route_sid = session or (ROUTE_CONFIGS.get(target) or {}).get("session_id") or "未配置"
            who = f"本机 Antigravity 组长会话（`{route_sid}`）的通知转送（插件 {RELAY_PLUGIN_NAME}）"
        escalate(f"{target}-{uuid4().hex}", escalation_body(who, written(p), now, situation, tried))
    except Exception as error:  # noqa: BLE001
        logging.error("ESCALATE_FAILED%s %s: %s", _target_tag(target), type(error).__name__, error)


def sgt_minute(when):
    return f"{datetime.fromisoformat(when).astimezone(SGT):%m-%d %H:%M}"


def waiter_who(target, inbox):
    if target == "first_mate":
        return f"本机登记的大副会话 `{first_mate_registered() or '未登记'}`"
    if target in FILE_WAITERS:
        return f"本机 {WAITER_NAMES[target]}会话（`{MANAGER_ROUTES[target][0]}`）"
    try:
        cli = (inbox / "owner.txt").read_text(encoding="utf-8-sig").strip()
    except OSError:
        cli = "未知"
    return f"本机组长会话（Claude Code 会话 `{cli}`）"


def escalation_body(who, since, now, situation, tried):
    minutes = _age(now, since) // timedelta(minutes=1)
    return "\n".join([
        f"存活检查｜本机 {HOST_NAME}｜监听程序生成",
        f"【存活检查 · 升级】{who}提醒没有用，请负责人或大副处理",
        "",
        f"- 谁：{who}",
        f"- 多久：{sgt_minute(since)} 第一次发现，到现在 {minutes} 分钟（新加坡时间）",
        f"- 情况：{situation}",
        f"- 试过什么：{tried}",
        "",
        "同一个问题只发这一次，本机不再重复提醒；恢复后计数清零。",
    ]) + "\n"


def escalate(name, body):
    """Leave one duty-issue comment body; post_escalations() sends it."""
    ESCALATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = ESCALATE_DIR / f".{name}.tmp"
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, ESCALATE_DIR / f"{name}.md")
    logging.warning("ESCALATE %s", name)


def _same_body(a, b):
    return a.replace("\r\n", "\n").strip() == b.replace("\r\n", "\n").strip()


def posted_escalation(body, since, pages=None):
    for comment in (pages or github_pages)(f"{REPO}/issues/{DUTY_ISSUE}/comments?since={since}&per_page=100"):
        if _same_body(comment.get("body") or "", body):
            return comment.get("html_url") or "?"
    return None


def post_escalations(find=None, run=None):
    """Post each escalate\\*.md as is on the configured duty issue only; delete only after posting."""
    find = find or posted_escalation
    run = run or run_command
    try:
        files = sorted(ESCALATE_DIR.glob("*.md"))
    except OSError as error:
        logging.error("ESCALATE_POST_FAILED listing: %s", error)
        return
    for path in files:
        try:
            body = path.read_text(encoding="utf-8")
            since = datetime.fromtimestamp(path.stat().st_mtime - 60, timezone.utc).isoformat(
                timespec="seconds"
            ).replace("+00:00", "Z")
        except FileNotFoundError:
            continue
        except OSError as error:
            logging.error("ESCALATE_POST_FAILED %s read: %s", path.name, error)
            continue
        try:
            url = find(body, since)
        except Exception as error:  # noqa: BLE001
            logging.error("ESCALATE_POST_FAILED %s check %s: %s", path.name, type(error).__name__, error)
            return
        if url:
            path.unlink(missing_ok=True)
            logging.info("ESCALATE_POSTED %s %s (already on #%s)", path.name, url, DUTY_ISSUE)
            continue
        try:
            result = run(
                [GH, "issue", "comment", DUTY_ISSUE, "--repo", ESCALATE_REPO, "--body-file", path],
                POST_TIMEOUT,
            )
        except subprocess.TimeoutExpired as error:
            logging.error("ESCALATE_POST_FAILED %s TimeoutExpired: %s", path.name, error)
            return
        except Exception as error:  # noqa: BLE001
            logging.error("ESCALATE_POST_FAILED %s %s: %s", path.name, type(error).__name__, error)
            return
        if result.returncode:
            error = (result.stderr or b"").decode("utf-8", errors="replace").strip()
            logging.error("ESCALATE_POST_FAILED %s gh exit %s: %s", path.name, result.returncode, error[:300])
            continue
        path.unlink(missing_ok=True)
        url = (result.stdout or b"").decode("utf-8", errors="replace").strip()
        logging.warning("ESCALATE_POSTED %s %s", path.name, url)


def session_statuses():
    if _RUN_PROBE_CACHE is not None and "session_statuses" in _RUN_PROBE_CACHE:
        return dict(_RUN_PROBE_CACHE["session_statuses"])
    result = run_command([CLAUDE_CLI, "agents", "--json"], 60)
    if result.returncode:
        raise RuntimeError(f"claude agents exit {result.returncode}: {result.stderr[:300]!r}")
    statuses = {a["sessionId"]: a.get("status") for a in json.loads(result.stdout) if isinstance(a, dict)}
    if _RUN_PROBE_CACHE is not None:
        _RUN_PROBE_CACHE["session_statuses"] = dict(statuses)
    return statuses


def transcript_activity(transcript, tail_bytes=4_000_000):
    try:
        with open(transcript, "rb") as handle:
            handle.seek(max(0, handle.seek(0, os.SEEK_END) - tail_bytes))
            lines = handle.read().splitlines()
    except OSError:
        return None, None, None, 0
    last_input = last_reply = None
    open_calls = {}
    background = 0
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not entry.get("timestamp"):
            continue
        content = (entry.get("message") or {}).get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if entry.get("type") == "assistant" and entry.get("madeBy") == "model":
            last_reply = entry["timestamp"]
            for block in blocks:
                if block.get("type") == "tool_use":
                    open_calls[block.get("id")] = (block.get("name"), entry["timestamp"])
                    if block.get("name") in BACKGROUND_TOOLS or (block.get("input") or {}).get("run_in_background") is True:
                        background += 1
                    elif block.get("name") == "TaskStop":
                        background -= 1
        elif entry.get("type") == "user":
            results = [b.get("tool_use_id") for b in blocks if b.get("type") == "tool_result"]
            for call in results:
                open_calls.pop(call, None)
            if not results:
                last_input = entry["timestamp"]
                background = 0
    inside = [call for call in open_calls.values() if last_reply and call[1] >= last_reply]
    return last_input, last_reply, (min(inside, key=lambda c: c[1]) if inside else None), max(background, 0)


def engineer_activity(session):
    meta = next(DESKTOP_SESSIONS.glob(f"*/claude-code-sessions/*/*/{session}.json"), None)
    try:
        data = json.loads(meta.read_text(encoding="utf-8")) if meta else None
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("isArchived"):
        return None
    cli = data.get("cliSessionId")
    if not isinstance(cli, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", cli):
        return None
    transcript = next((Path.home() / ".claude" / "projects").glob(f"*/{cli}.jsonl"), None)
    return cli, (transcript_activity(transcript) if transcript else (None, None, None, 0))


def engineer_problem(status, activity, now):
    last_input, last_reply, inside, background = activity
    if status is None and background:
        return "stopped", f"会话进程已停，它在等的 {background} 个后台任务也一起断了"
    if status == "busy" and inside and _age(now, inside[1]) >= timedelta(minutes=TOOL_STUCK_MINUTES):
        return (
            "tool",
            f"卡在工具 {inside[0]} 里已 {_age(now, inside[1]) // timedelta(minutes=1)} 分钟，"
            "发消息叫不醒，要人手动停止这一轮或处理它在等的确认",
        )
    if (status != "busy" and last_input and (last_reply is None or last_input > last_reply)
            and _age(now, last_input) >= timedelta(minutes=ENGINEER_NO_REPLY_MINUTES)):
        return "noreply", f"收到消息 {_age(now, last_input) // timedelta(minutes=1)} 分钟没有回复（那一轮可能已经断了）"
    return None


def engineer_watch(path, current, state, statuses=None, activity=None, target="claude"):
    """Never raises. Marks stuck 进行中 Claude engineers for the 组长 notice."""
    escalations = []
    try:
        now = utc_now()
        tracked = state.setdefault(target, {}).setdefault("engineers", {})
        running = {
            n: item["running_session"] for n, item in current["issues"].items()
            if str(item.get("running_session") or "").startswith("local_")
        }
        for number in set(tracked) - set(running):
            tracked.pop(number)
            logging.info("ENGINEER_OK #%s (no longer 进行中)", number)
        if not running:
            save(path, state)
            return
        live = (statuses or session_statuses)()
        if not live:
            raise RuntimeError("no running Claude Code session listed")
        for number, session in sorted(running.items()):
            known = (activity or engineer_activity)(session)
            entry = tracked.get(number)
            problem = None if known is None else engineer_problem(live.get(known[0]), known[1], now)
            if entry and (problem is None or entry["session"] != session):
                tracked.pop(number)
                entry = None
                logging.info("ENGINEER_OK #%s session=%s", number, session)
            if problem is None:
                continue
            kind, text = problem
            if entry is None:
                entry = tracked[number] = {"session": session, "since": now, "reminders": []}
                logging.warning("ENGINEER_STUCK #%s session=%s kind=%s", number, session, kind)
            reminders = entry["reminders"]
            if kind == "tool" or len(reminders) >= REMIND_LIMIT:
                if not entry.get("escalated") and (
                    kind == "tool" or _age(now, reminders[-1]) >= timedelta(minutes=ENGINEER_REMIND_MINUTES)
                ):
                    entry["escalated"] = now
                    tried = (
                        f"在组长的通知里提醒叫醒 {len(reminders)} 次（{'、'.join(map(sgt_minute, reminders))}），没有恢复"
                        if reminders else "没有提醒：它卡在一次工具调用中途，发消息叫不醒"
                    )
                    escalations.append((
                        f"engineer-{number}-{uuid4().hex}",
                        escalation_body(f"#{number} 工程师会话 `{session}`", entry["since"], now, text, tried),
                    ))
            elif not reminders or _age(now, reminders[-1]) >= timedelta(minutes=ENGINEER_REMIND_MINUTES):
                reminders.append(now)
                entry["text"] = f"会话 {session} {text}，请发消息叫醒"
            if reminders:
                current["issues"][number]["stuck"] = {
                    "session": session,
                    "n": len(reminders),
                    "text": entry["text"],
                    "at": reminders[-1],
                }
        save(path, state)
        for name, body in escalations:
            escalate(name, body)
    except Exception as error:  # noqa: BLE001
        logging.error("ENGINEER_CHECK_FAILED %s: %s", type(error).__name__, error)


def resolve_desktop_codex(os_name=None, platform=None, macos_candidates=None):
    """Locate desktop Codex CLI (Windows Appx codex.exe or macOS desktop app codex); raise if missing."""
    use_cache = _RUN_PROBE_CACHE is not None and os_name is None and platform is None and macos_candidates is None
    if use_cache and "desktop_codex" in _RUN_PROBE_CACHE:
        return _RUN_PROBE_CACHE["desktop_codex"]
    current_os = os.name if os_name is None else os_name
    current_platform = sys.platform if platform is None else platform
    if current_os == "nt":
        try:
            installed = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=15,
                creationflags=CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f"desktop codex.exe lookup failed: {type(error).__name__}: {error}") from error
        if installed.returncode == 0:
            for location in installed.stdout.splitlines():
                location = location.strip()
                if not location:
                    continue
                candidate = Path(location) / "app" / "resources" / "codex.exe"
                if candidate.is_file():
                    if use_cache:
                        _RUN_PROBE_CACHE["desktop_codex"] = candidate
                    return candidate
        detail = installed.stderr.strip()[:200] if installed.returncode else "no OpenAI.Codex app\\resources\\codex.exe"
        raise RuntimeError(f"desktop codex.exe not found (exit {installed.returncode}: {detail})")
    if current_platform == "darwin":
        candidates = MACOS_DESKTOP_CODEX_CANDIDATES if macos_candidates is None else macos_candidates
        for candidate in candidates:
            path = Path(candidate)
            if path.is_file():
                if use_cache:
                    _RUN_PROBE_CACHE["desktop_codex"] = path
                return path
        checked = ", ".join(str(p) for p in candidates)
        raise RuntimeError(f"desktop codex not found on macOS (checked {checked})")
    raise RuntimeError("desktop codex.exe resolution requires Windows or macOS")


RESUME_WARNING = re.compile(
    r"^[ \t]*warning:[^\r\n]*\b(?:(?:failed to|could not|unable to) resume\b|resume\b[^.,:;\r\n]*\bfailed\b)",
    re.I | re.M,
)


def enqueue_thread(message, thread_id):
    executable = resolve_desktop_codex()
    result = run_command([executable, "queue", "--resume", "--thread", thread_id, "--message", message], 35)
    output = (result.stdout + b"\n" + result.stderr).decode("utf-8", errors="replace")
    receipt = RECEIPT.search(output)
    if RESUME_WARNING.search(output):
        logging.warning("CODEX_RESUME_FAILED%s receipt=%s reason=resume_failed",
                        _target_tag(thread_id), receipt[1] if receipt else "-")
        # HOLD logs the exception too. Do not repeat the CLI's private diagnostic.
        output = "resume failed"
    if result.returncode or not receipt:
        raise RuntimeError(f"queue exit {result.returncode}: {output.strip()[:400]}")
    return receipt[1]


def save(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def tick_target(path, state, target_key, current, deliver, batch_msg_fn, label_name, left_kind=None,
                inbox=None, changes_fn=manager_changes, skip_reason=None, waiter_inbox=None, recipient=None,
                waiter_pid_name="waiter.pid", prepare=None):
    target_state = state.setdefault(target_key, {})
    tag = _target_tag(target_key)
    pid_inbox = waiter_inbox or inbox

    pending = target_state.get("pending")
    if pending is not None and pending.get("awaiting_waiter"):
        notice, receipt = notice_paths(pending["id"], inbox)
        if receipt.exists():
            target_state["baseline"] = pending["snapshot"]
            del target_state["pending"]
            target_state["last_delivery"] = {
                "batch": pending["id"],
                "receipt": f"waiter:{receipt.name}",
                "at": utc_now(),
                "changes": pending["changes"],
                "written_at": pending["at"],
            }
            save(path, state)
            logging.info("DELIVERED%s batch=%s", tag, pending["id"])
            pending = None
        elif notice.exists():
            logging.warning(
                "WAITING%s batch=%s since=%s waiter=%s",
                tag,
                pending["id"],
                pending["at"],
                "alive" if claude_waiter_alive(pid_inbox, waiter_pid_name) else "DOWN",
            )
            return
        elif (notice.parent / "failed" / notice.name).exists():
            target_state["baseline"] = pending["snapshot"]
            del target_state["pending"]
            target_state["last_delivery"] = {
                "batch": pending["id"],
                "receipt": f"failed:{notice.name}",
                "at": utc_now(),
                "changes": pending["changes"],
                "written_at": pending["at"],
            }
            save(path, state)
            logging.error("SKIPPED%s batch=%s the relay gave up (failed\\); not re-sent", tag, pending["id"])
            pending = None
        else:
            del pending["awaiting_waiter"]
            save(path, state)
            logging.error("HOLD%s batch=%s notice and receipt both missing; resolve manually", tag, pending["id"])
            return
    if pending is not None:
        logging.warning(
            "HOLD%s batch=%s since=%s issues=%s; verify target before resolving",
            tag,
            pending["id"],
            pending["at"],
            ",".join(pending["issues"]),
        )
        return

    baseline = target_state.get("baseline")
    if baseline is None:
        target_state["baseline"] = current
        save(path, state)
        logging.info("BASELINE%s issues=%s", tag, len(current["issues"]))
        return

    changed = changes_fn(baseline, current, label_name=label_name, left_kind=left_kind, skipping=bool(skip_reason))
    if skip_reason:
        if current != baseline:
            target_state["baseline"] = current
            save(path, state)
        logging.info("SKIP%s %s dropped=%s", tag, skip_reason, ",".join(changed) or "-")
        return
    confirm = None
    batch = uuid4().hex if changed or prepare else None
    if prepare:
        changed, confirm = prepare(baseline, current, changed, batch)
    if not changed:
        if current != baseline:
            target_state["baseline"] = current
            save(path, state)
        logging.info("NO_CHANGE%s", tag)
        return

    pending = {"id": batch, "at": utc_now(), "snapshot": current}
    if recipient:
        pending["recipient"] = recipient
    target_state["pending"] = pending
    # Only a newly prepared, provably unsent batch can be reselected. If the
    # registration keeps changing, leave the old baseline for the next poll.
    send = None
    for rebuilt in (False, True):
        pending["issues"] = list(changed)
        save(path, state)
        if confirm is None:
            break
        try:
            send = confirm()
            if send is not None:
                break
            if rebuilt:
                raise RuntimeError("first-mate route changed again before delivery")
            changed, confirm = prepare(baseline, current, changed, batch)
        except (OSError, RuntimeError, ValueError):
            del target_state["pending"]
            save(path, state)
            raise
        if not changed:
            del target_state["pending"]
            target_state["baseline"] = current
            save(path, state)
            return

    try:
        receipt = send() if send else deliver(batch_msg_fn(changed, batch))
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        logging.error("HOLD%s batch=%s issues=%s error=%s", tag, batch, ",".join(changed), error)
        raise

    if receipt is None:
        pending["awaiting_waiter"] = True
        pending["changes"] = changed
        save(path, state)
        logging.info(
            "WRITTEN%s batch=%s issues=%s waiter=%s",
            tag,
            batch,
            ",".join(changed),
            "alive" if claude_waiter_alive(pid_inbox, waiter_pid_name) else "DOWN",
        )
        for number, events in changed.items():
            if any(kind.startswith(STALL_NOTICE) for kind in events):
                logging.info("STALL_NOTICE%s batch=%s issue=%s", tag, batch, number)
        return

    target_state["baseline"] = current
    if "pending" in target_state:
        del target_state["pending"]
    target_state["last_delivery"] = {
        "batch": batch,
        "receipt": receipt,
        "at": utc_now(),
        "changes": changed,
    }
    save(path, state)
    logging.info("QUEUED%s batch=%s receipt=%s issues=%s", tag, batch, receipt, ",".join(changed))
    for number, events in changed.items():
        if any(kind.startswith(STALL_NOTICE) for kind in events):
            logging.info("STALL_NOTICE%s batch=%s issue=%s", tag, batch, number)


def _roster_from_snapshot(snapshot):
    if not isinstance(snapshot, dict) or not snapshot.get("on_duty"):
        return {}
    roster = {
        "on_duty": snapshot["on_duty"],
        "on_duty_label": snapshot.get("on_duty_label"),
        "backups": list(snapshot.get("backups") or []),
    }
    if snapshot.get("on_duty_delivery"):
        roster["on_duty_delivery"] = snapshot["on_duty_delivery"]
    return roster


def _update_first_mate_roster(fm_state, current_fm) -> bool:
    """Persist the latest duty-issue on-duty & backup roster even while a pending batch is waiting."""
    roster = _roster_from_snapshot(current_fm)
    if not roster or fm_state.get("roster") == roster:
        return False
    fm_state["roster"] = roster
    return True


def _effective_first_mate_roster(fm_state, current_fm=None):
    """Single source of truth for current duty-issue roster across delivery and watchdogs."""
    if current_fm is not None:
        return _roster_from_snapshot(current_fm)
    cached_roster = fm_state.get("roster")
    if isinstance(cached_roster, dict) and cached_roster.get("on_duty"):
        return cached_roster
    return _roster_from_snapshot(fm_state.get("baseline"))


def _resolve_first_mate_target(roster):
    on_duty = roster["on_duty"]
    backups = roster.get("backups") or []
    label = roster.get("on_duty_label") or on_duty

    for entry in backups:
        if entry.get("session_id") == on_duty:
            return {
                "session_id": on_duty,
                "endpoint": entry["endpoint"],
                "delivery": entry["delivery"],
                "from_table": True,
            }

    explicit_delivery = roster.get("on_duty_delivery")
    if explicit_delivery:
        return {
            "session_id": on_duty,
            "endpoint": label,
            "delivery": explicit_delivery,
            "from_table": True,
        }

    return {
        "session_id": on_duty,
        "endpoint": label,
        "delivery": None,
        "from_table": False,
    }


def _dispatcher_session_ids() -> set[str]:
    """Return session IDs currently registered to local dispatcher (组长) routes across all configured projects."""
    ids: set[str] = set()
    route_maps: list[dict[str, dict]] = [ROUTE_CONFIGS]
    for proj in PROJECTS:
        proj_routes = proj.get("route_configs")
        if isinstance(proj_routes, dict) and proj_routes is not ROUTE_CONFIGS:
            route_maps.append(proj_routes)
    for route_map in route_maps:
        for cfg in route_map.values():
            sid = str(cfg.get("session_id") or "").strip()
            if sid:
                ids.add(sid)
            inbox = cfg.get("inbox")
            if inbox is not None and cfg.get("delivery") == "claude_waiter":
                try:
                    file_sid = (inbox / "session.txt").read_text(encoding="utf-8-sig").strip()
                    if file_sid:
                        ids.add(file_sid)
                except (OSError, UnicodeError):
                    pass
    return ids


def _codex_due(session_id, now):
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    uri = (home / "queue_1.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute(
            "SELECT id, created_at_ms FROM queued_items WHERE thread_id=? ORDER BY created_at_ms, id",
            (session_id,),
        ).fetchall()
    if any(type(created) is not int or created <= 0 or not isinstance(key, str) or not key
           for key, created in rows):
        raise ValueError("invalid Codex queue metadata")
    return [key for key, created in rows if now - created >= UNTAKEN_MINUTES * 60_000]


class _CodexWakeRejected(ValueError):
    """A known registration or flag mismatch, distinct from a failed read."""


def _codex_registration(key, state):
    """Resolve the installed target independently of the flag and its proposed recipient."""
    if key == "first_mate":
        fm = state.get(key) or {}
        roster = fm.get("roster") or {}
        if not FIRST_MATE_ENABLED or not roster.get("on_duty") or fm.get("no_on_duty_pending"):
            return None
        target = _resolve_first_mate_target(roster)
        sid = target["session_id"]
        if not _uses_codex_queue(target):
            return None
        if sid in _dispatcher_session_ids():
            raise _CodexWakeRejected("duplicate session with local dispatcher")
        duty = FIRST_MATE_INBOX / ON_DUTY_FILE
        if (fm.get("observed_on_duty") != sid or not duty.is_file()
                or duty.read_text(encoding="utf-8-sig").splitlines() != [sid, target["endpoint"]]):
            raise _CodexWakeRejected("on-duty mismatch")
    else:
        target = ROUTE_CONFIGS.get(key)
        if not target or target["delivery"] != "codex_queue":
            return None
        sid = target["session_id"]
    if not re.fullmatch(UUID, sid) or sid == ZERO_UUID:
        raise _CodexWakeRejected("invalid session UUID")

    # Queue rows carry no project identifier. Reject ambiguous local ownership.
    for proj in PROJECTS:
        same = proj["project_dir"] == PROJECT_DIR
        for other, cfg in proj["route_configs"].items():
            if cfg["session_id"] == sid and not (same and other == key):
                raise _CodexWakeRejected("duplicate session with local route")
        if proj["first_mate_enabled"] and not (same and key == "first_mate"):
            duty = proj["first_mate_inbox"] / ON_DUTY_FILE
            if duty.is_file() and duty.read_text(encoding="utf-8-sig").splitlines()[:1] == [sid]:
                raise _CodexWakeRejected("duplicate session with on-duty first mate")

    identity = {"project": PROJECT_NAME, "repository": ESCALATE_REPO, "target": key,
                "endpoint": target["endpoint"], "session_id": sid}
    if key == "first_mate":
        identity["shift"] = fm["shift_seq"]
    return identity


def _codex_marker(wake):
    return {**wake["identity"], "batch": wake["batch"], "round": len(wake["rounds"]),
            "marked_at": wake["rounds"][-1]["marked_at"]}


def _remove_codex_marker(key, wake, log):
    sid = wake["identity"]["session_id"]
    if re.fullmatch(UUID, sid):
        flag = PROJECT_DIR / f"codex-wake-{sid}.json"
        if flag.is_file() and not flag.is_symlink():
            try:
                if json.loads(flag.read_bytes()) == _codex_marker(wake):
                    flag.unlink()
            except ValueError:
                # A damaged flag must not keep a completed batch alive.
                log.warning("CODEX_WAKE_REJECTED%s invalid marker %s", _target_tag(key), flag.name)


def _clear_codex_wake(path, state, key, wake):
    _remove_codex_marker(key, wake, logging)
    last = wake["rounds"][-1]
    if "attempt_id" in last and "finished_at" not in last:
        # The queue can drain before the desktop reports the outcome. Keep only
        # the most recent unacknowledged ID, never an actionable marker.
        state[key]["codex_cleared_attempt"] = last["attempt_id"]
    del state[key]["codex_wake"]
    save(path, state)
    logging.info("WAKE_OK%s batch=%s", _target_tag(key), wake["batch"])


def _codex_watch_target(path, state, key, now):
    identity = _codex_registration(key, state)
    wake = (state.get(key) or {}).get("codex_wake")
    if wake and wake["identity"] != identity:
        _clear_codex_wake(path, state, key, wake)
        wake = None
    if not identity:
        return

    sid = identity["session_id"]
    due = _codex_due(sid, now)
    if wake and not set(wake["items"]).intersection(due):
        _clear_codex_wake(path, state, key, wake)
        wake = None
    if not due:
        return
    if wake is None:
        wake = {"identity": identity, "batch": due[0], "items": due, "rounds": []}
    rounds = wake["rounds"]
    if rounds:
        last = rounds[-1]
        deadline = max(last["marked_at"], last.get("claimed_at", 0), last.get("finished_at", 0))
        deadline += REFLAG_MINUTES * 60_000
        if now < deadline or wake.get("escalated"):
            return
        if len(rounds) >= REMIND_LIMIT:
            start = datetime.fromtimestamp(rounds[0]["marked_at"] / 1000, timezone.utc).isoformat()
            end = datetime.fromtimestamp(deadline / 1000, timezone.utc).isoformat()
            results = "、".join(r.get("result", "未认领") for r in rounds)
            who = "大副" if key == "first_mate" else "组长"
            body = escalation_body(
                f"Codex {who}会话 `{sid}`", start, end,
                f"队列批次 {wake['batch']} 仍未取件", f"立标记 {len(rounds)} 次，依次为 {results}",
            )
            escalate(f"codex-{sid}-{rounds[0]['marked_at']}", body)
            wake["escalated"] = True
            save(path, state)
            return

    # A stopped app leaves at most one actionable flag, including after escalation.
    wake = {**wake, "rounds": [*rounds, {"marked_at": now}]}
    flag = PROJECT_DIR / f"codex-wake-{sid}.json"
    _write_atomic_text(flag, json.dumps(_codex_marker(wake), ensure_ascii=False))
    state.setdefault(key, {})["codex_wake"] = wake
    save(path, state)
    logging.warning("WAKE_FLAG%s batch=%s round=%s", _target_tag(key), wake["batch"], len(wake["rounds"]))


def codex_watchdog(path, state):
    _flush_codex_results(path, state, logging)
    keys = {k for k, cfg in ROUTE_CONFIGS.items() if cfg["delivery"] == "codex_queue"}
    if FIRST_MATE_ENABLED:
        keys.add("first_mate")
    keys.update(k for k, entry in state.items() if isinstance(entry, dict) and entry.get("codex_wake"))
    now = time.time_ns() // 1_000_000
    for key in sorted(keys):
        try:
            _codex_watch_target(path, state, key, now)
        except _CodexWakeRejected as error:
            logging.warning("CODEX_WAKE_REJECTED%s %s", _target_tag(key), error)
        except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as error:
            logging.error("CODEX_WAKE_FAILED%s %s", _target_tag(key), type(error).__name__)


def _codex_claim(flag, seen, log):
    key = "unknown"
    name = flag.name if re.fullmatch(rf"codex-wake-{UUID}\.json", flag.name) else "invalid-name"
    try:
        if flag.is_symlink() or not flag.is_file():
            raise _CodexWakeRejected("not a regular marker")
        try:
            marker = json.loads(flag.read_bytes())
        except ValueError as error:
            raise _CodexWakeRejected("invalid marker") from error
        target = marker.get("target") if isinstance(marker, dict) else None
        if not isinstance(target, str) or (target != "first_mate" and target not in ROUTE_CONFIGS):
            raise _CodexWakeRejected("unknown marker target")
        key = target
        path = PROJECT_DIR / "state.json"
        state = json.loads(path.read_bytes())
        identity = _codex_registration(key, state)
        wake = (state.get(key) or {}).get("codex_wake")
        if not identity or not wake or identity != wake["identity"] or marker != _codex_marker(wake):
            raise _CodexWakeRejected("registration or round mismatch")
        sid = identity["session_id"]
        if flag.name != f"codex-wake-{sid}.json":
            raise _CodexWakeRejected("wrong marker name")
        last = wake["rounds"][-1]
        if sid in seen or "attempt_id" in last:
            return None
        now = time.time_ns() // 1_000_000
        if not set(wake["items"]).intersection(_codex_due(sid, now)):
            raise _CodexWakeRejected("batch already taken")
        # Persist before releasing the lock. A lost result must not enable replay.
        last.update(attempt_id=uuid4().hex, claimed_at=now, result="unknown")
        save(path, state)
        log.info("CODEX_WAKE_CLAIM%s batch=%s round=%d attempt=%s",
                 _target_tag(key), wake["batch"], len(wake["rounds"]), last["attempt_id"])
        return {"session_id": sid, "attempt_id": last["attempt_id"]}
    except _CodexWakeRejected as error:
        log.warning("CODEX_WAKE_REJECTED%s %s %s", _target_tag(key), name, error)
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError, IndexError, AttributeError) as error:
        log.error("CODEX_WAKE_FAILED%s %s %s", _target_tag(key), name, type(error).__name__)
    return None


_CODEX_RESULTS = ("sent", "failed", "unavailable", "unknown")


def _defer_codex_result(attempt_id, result, finished_at, log):
    # Without watch.lock even a read handle on state.json can block os.replace
    # on Windows. Only the validated attempt ID is needed to spool the result.
    receipt = DATA_DIR / f".codex-result-{attempt_id}.json"
    if receipt.exists():
        return False
    _write_atomic_text(receipt, json.dumps({"result": result, "finished_at": finished_at}))
    log.info("CODEX_WAKE_RESULT_DEFERRED attempt=%s result=%s finished_at=%d lock_busy",
             attempt_id, result, finished_at)
    return True


def _record_codex_result(path, state, attempt_id, result, finished_at, log, *, deferred=False):
    """Match the claim, not the presence of a marker or the current queue length."""
    for key, entry in state.items():
        if not isinstance(entry, dict):
            continue
        cleared = entry.get("codex_cleared_attempt") == attempt_id
        wake = entry.get("codex_wake")
        if not cleared:
            if not wake:
                continue
            last = wake["rounds"][-1]
            if attempt_id != last.get("attempt_id") or "finished_at" in last:
                continue

        if cleared:
            del entry["codex_cleared_attempt"]
        else:
            last.update(result=result, finished_at=finished_at)
        save(path, state)
        if not cleared and result == "sent":
            _remove_codex_marker(key, wake, log)
        batch = "cleared" if cleared else f"batch={wake['batch']} round={len(wake['rounds'])}"
        log.info("CODEX_WAKE_RESULT%s %s attempt=%s result=%s finished_at=%d%s",
                 _target_tag(key), batch, attempt_id, result, finished_at, " CODEX_WAKE_APPLIED" if deferred else "")
        return True
    return False


def _flush_codex_results(path, state, log):
    """Merge a contended completion under watch.lock before checking deadlines."""
    # The project is established by its own saved claim, not by a filename.
    # Also accept outstanding receipts in the former per-project location.
    receipts = {p.name: p for root in dict.fromkeys((path.parent, DATA_DIR))
                for p in root.glob(".codex-result-*.json")}
    if not receipts:
        return
    if state is None:
        if not path.is_file():
            return
        try:
            state = json.loads(path.read_bytes())
            if not isinstance(state, dict):
                raise ValueError("invalid project state")
        except (OSError, ValueError) as error:
            log.error("CODEX_WAKE_FAILED%s %s", _target_tag("unknown"), type(error).__name__)
            return
    for key, entry in state.items():
        if not isinstance(entry, dict):
            continue
        rounds = (entry.get("codex_wake") or {}).get("rounds") or []
        current = rounds[-1].get("attempt_id") if rounds else None
        for attempt in (current, entry.get("codex_cleared_attempt")):
            if not isinstance(attempt, str) or not re.fullmatch(r"[0-9a-f]{32}", attempt):
                continue
            receipt = receipts.get(f".codex-result-{attempt}.json")
            if not receipt or receipt.is_symlink() or not receipt.is_file():
                continue
            try:
                data = json.loads(receipt.read_bytes())
                if data["result"] not in _CODEX_RESULTS or type(data["finished_at"]) is not int:
                    raise ValueError("invalid result")
                if _record_codex_result(path, state, attempt, data["result"], data["finished_at"], log, deferred=True):
                    receipt.unlink()
            except (OSError, ValueError, KeyError, TypeError) as error:
                log.error("CODEX_WAKE_FAILED%s %s %s", _target_tag(key), receipt.name, type(error).__name__)


def _codex_wake_action(config_path, seen=(), attempt_id=None, result=None):
    """One short local action per Python invocation. Never run the GitHub polling loop."""
    config_path = Path(config_path).resolve()
    configure(load_config(config_path), base_dir=config_path.parent)
    finished_at = time.time_ns() // 1_000_000
    with (DATA_DIR / "watch.lock").open("a+b") as lock:
        # A follow-up claim or a first claim with a marker needs a locked scan.
        retries = 0
        while True:
            try:
                _acquire_lock(lock)
                busy = False
                break
            except OSError as error:
                if error.errno not in (None, errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    raise
                busy = result is not None and retries >= 5
                if result is None and not seen and retries == 0:
                    # Check directory entries once. Only open markers and state under the lock.
                    busy = not any(
                        not flag.is_symlink() and flag.is_file()
                        for proj in PROJECTS
                        for flag in proj["project_dir"].glob("codex-wake-*.json")
                    )
                if busy:
                    break
                time.sleep(0.2)
                retries += 1
        if retries and not busy:
            locked_dir = DATA_DIR
            configure(load_config(config_path), base_dir=config_path.parent)
            if DATA_DIR != locked_dir:
                raise RuntimeError("Codex wake data directory changed while waiting for watch.lock")
        log = logging.Logger("codex_wake", level=logging.INFO)
        with closing(logging.FileHandler(DATA_DIR / "watch.log", encoding="utf-8")) as handler:
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            log.addHandler(handler)
            for bad_name, reason in PROJECT_ERRORS:
                log.error("CONFIG_SKIP_PROJECT [%s] %s", bad_name, reason)
            if busy:
                if result is not None:
                    return _defer_codex_result(attempt_id, result, finished_at, log)
                log.warning("CODEX_WAKE_FAILED claim watch.lock busy")
                return None
            for proj in PROJECTS:
                apply_project_context(proj)
                path = PROJECT_DIR / "state.json"
                _flush_codex_results(path, None, log)
                if result is not None:
                    if not path.is_file():
                        continue
                    try:
                        state = json.loads(path.read_bytes())
                        if _record_codex_result(path, state, attempt_id, result, finished_at, log):
                            return True
                    except (OSError, ValueError, KeyError, TypeError) as error:
                        log.error("CODEX_WAKE_FAILED%s attempt=%s %s",
                                  _target_tag("unknown"), attempt_id, type(error).__name__)
                    continue
                for flag in sorted(PROJECT_DIR.glob("codex-wake-*.json")):
                    claim = _codex_claim(flag, seen, log)
                    if claim:
                        return claim
            if result is not None:
                log.warning("CODEX_WAKE_REJECTED unmatched attempt=%s result=%s", attempt_id, result)
    return None


def claim_codex_wake(config_path, seen):
    """Return only a verified, locally registered session and its single-use attempt ID."""
    return _codex_wake_action(config_path, seen=seen)


def finish_codex_wake(config_path, attempt_id, result):
    """Record one outcome without touching a replacement marker."""
    if result not in _CODEX_RESULTS:
        raise ValueError("invalid Codex wake result")
    if not isinstance(attempt_id, str) or not re.fullmatch(r"[0-9a-f]{32}", attempt_id):
        return False
    return bool(_codex_wake_action(config_path, attempt_id=attempt_id, result=result))


def tick(
    path,
    resolution=None,
    snapshot_routes=None,
    deliver_routes=None,
    snapshot_codex=None,
    deliver_codex=None,
    snapshot_first_mate=None,
    deliver_first_mate_fn=deliver_first_mate,
):
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(state, dict):
        state = {}

    if resolution:
        target_key, outcome, batch_id = resolution
        target_dict = state.setdefault(target_key, {})
        pending = target_dict.get("pending")
        if pending is None:
            raise ValueError(f"no held batch for target '{target_key}'")
        if pending["id"] != batch_id:
            raise ValueError("held batch ID does not match")
        if outcome == "sent":
            target_dict["baseline"] = pending["snapshot"]
        del target_dict["pending"]
        save(path, state)
        logging.info("RESOLVED %s_%s %s", target_key, outcome, pending["id"])
        return

    injected_routes = dict(snapshot_routes or {})
    if snapshot_codex is not None:
        injected_routes["codex"] = snapshot_codex
    injected_delivers = dict(deliver_routes or {})
    if deliver_codex is not None:
        injected_delivers["codex"] = deliver_codex

    live = snapshot_first_mate is None and not injected_routes
    errors = []
    if live:
        pages = cached(github_pages)
        previous = {key: (state.get(key) or {}).get("baseline") or {} for key in MANAGER_ROUTES}
        if PROJECT_NAME is not None:
            # C2: in projects mode, finish all required GitHub/duty reads BEFORE any side effects
            # (engineer_watch, tick_target, watchdogs, post_escalations) so a read failure skips this
            # project cleanly without mutating state or posting/deleting escalate/*.md.
            issue_memo: dict[str, dict] = {}

            def cached_issue(number: str) -> dict:
                key_num = str(number)
                if key_num not in issue_memo:
                    issue_memo[key_num] = github_issue(key_num)
                return issue_memo[key_num]

            pending_snaps = {
                key: ((state.get(key) or {}).get("pending") or {}).get("snapshot") or {}
                for key in MANAGER_ROUTES
            }
            try:
                current = collect_managers(
                    pages=pages,
                    previous=previous,
                    ci=lambda numbers: pr_ci_results(numbers, pages=pages),
                    get_issue=cached_issue,
                    pending_snapshots=pending_snaps,
                )
            except Exception as e:
                logging.error("FAILED%s read %s: %s", _target_tag("managers"), type(e).__name__, e)
                raise
            current_fm = None
            if FIRST_MATE_ENABLED:
                try:
                    current_fm = collect_first_mate(pages=pages, get_issue=cached_issue)
                except Exception as e:
                    logging.error("FAILED%s read %s: %s", _target_tag("first_mate"), type(e).__name__, e)
                    raise
            for key, cfg in ROUTE_CONFIGS.items():
                # engineer_watch reads Windows-only claude.exe and LOCALAPPDATA/Claude-Data paths.
                if os.name == "nt" and cfg["delivery"] == "claude_waiter" and key in current:
                    engineer_watch(path, current[key], state, target=key)
            collect_fm_fn = None
        else:
            # C1: legacy single-project mode preserves exact baseline collection and error path.
            try:
                current = collect_managers(
                    pages=pages,
                    previous=previous,
                    ci=lambda numbers: pr_ci_results(numbers, pages=pages),
                )
            except Exception as e:
                logging.error("FAILED [managers] read %s: %s", type(e).__name__, e)
                current = {}
                errors.append(e)
            for key, cfg in ROUTE_CONFIGS.items():
                # engineer_watch reads Windows-only claude.exe and LOCALAPPDATA/Claude-Data paths.
                if os.name == "nt" and cfg["delivery"] == "claude_waiter" and key in current:
                    engineer_watch(path, current[key], state, target=key)
            current_fm = None
            collect_fm_fn = (lambda: collect_first_mate(pages=pages)) if FIRST_MATE_ENABLED else None
    else:
        current = {key: fn() for key, fn in injected_routes.items() if fn}
        current_fm = None
        collect_fm_fn = snapshot_first_mate

    if collect_fm_fn is not None:
        try:
            current_fm = collect_fm_fn()
        except Exception as e:
            logging.error("FAILED%s read %s: %s", _target_tag("first_mate"), type(e).__name__, e)
            errors.append(e)
            if live and PROJECT_NAME is None and current:
                _filter_dispatches_without_duty(state, current, pages)

    codex_routes = {}
    compat = False
    observations = {}
    if current_fm and current_fm.get("on_duty"):
        target = _resolve_first_mate_target(_roster_from_snapshot(current_fm))
        routes = _windows_codex_routes()
        if routes and target["session_id"] not in _dispatcher_session_ids():
            if _uses_codex_queue(target):
                codex_routes = routes
            # Evaluate against the original manager history, before its baseline
            # advances. A compatibility route can still change in either direction.
            compat = not target["from_table"] and deliver_first_mate_fn is deliver_first_mate
            observations = _observe_codex_checks(state, current_fm, current if codex_routes else {},
                                                 routes if compat else codex_routes)

    for key, snap in current.items():
        target_state = state.setdefault(key, {})
        if key in FILE_WAITERS and "baseline" not in target_state:
            target_state["baseline"] = {"format": MANAGER_FORMAT, "issues": {}}
            logging.info("BASELINE%s empty (open conditions notify)", _target_tag(key))
        deliver_fn = injected_delivers.get(key) or (lambda msg, k=key: deliver_route(k, msg))
        try:
            tick_target(
                path,
                state,
                key,
                snap,
                deliver_fn,
                lambda changed, batch, key=key, snap=snap: manager_message(key, changed, batch, snap),
                MANAGED_LABEL,
                inbox=manager_inbox(key),
            )
        except Exception as e:
            errors.append(e)

    previous_fm_batch = ((state.get("first_mate") or {}).get("pending") or {}).get("id")
    if current_fm is not None:
        fm_state = state.setdefault("first_mate", {})
        if PROJECT_NAME is not None and current_fm.get("on_duty") is None:
            # M1 ④ (A14 / R5.5 / U6b): no valid on-duty first mate in projects mode.
            # Revoke stale antigravity-session.txt and on-duty.txt, do NOT advance baseline,
            # mark no_on_duty_pending so handover windows never swallow requests, and escalate once per new/edited comment.
            (FIRST_MATE_INBOX / "antigravity-session.txt").unlink(missing_ok=True)
            (FIRST_MATE_INBOX / ON_DUTY_FILE).unlink(missing_ok=True)
            state_dirty = False
            if not fm_state.get("no_on_duty_pending"):
                fm_state["no_on_duty_pending"] = True
                state_dirty = True
            duty_comments = current_fm.get("no_on_duty_comments") or {}
            base_duty = ((fm_state.get("baseline") or {}).get("issues") or {}).get(DUTY_ISSUE, {}).get("comments") or {}
            notified = dict(fm_state.get("no_on_duty_notified") or {})
            pending_cids: list[tuple[str, str]] = []
            for cid, (activity, is_self) in sorted(duty_comments.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else kv[0]):
                if is_self:
                    continue
                seen_base = base_duty.get(cid)
                if seen_base is not None and seen_base[0] == activity:
                    continue
                if notified.get(cid) == activity:
                    continue
                pending_cids.append((cid, activity))
            if pending_cids:
                cid_list = "、".join(cid for cid, _ in pending_cids)
                esc_body = "\n".join([
                    f"存活检查｜本机 {HOST_NAME}｜监听程序生成",
                    f"【存活检查 · 无在岗大副】项目 {PROJECT_NAME}（#{DUTY_ISSUE}）当前没有有效在岗大副，请负责人指定在岗大副",
                    "",
                    f"- 项目：{PROJECT_NAME}（值班单 #{DUTY_ISSUE}）",
                    f"- 新评论 ID：{cid_list}",
                    "- 处理：监听程序未推进基线，待登记有效在岗大副后将原样送达上述请求。",
                    "",
                    "同一批评论只发这一次，本机不再重复提醒。",
                ]) + "\n"
                escalate(f"no-on-duty-{uuid4().hex}", esc_body)
                for cid, activity in pending_cids:
                    notified[cid] = activity
                fm_state["no_on_duty_notified"] = notified
                save(path, state)
                logging.warning(
                    "NO_ON_DUTY_ESCALATED%s cids=%s",
                    _target_tag("first_mate"),
                    ",".join(cid for cid, _ in pending_cids),
                )
            else:
                if state_dirty:
                    save(path, state)
                logging.info("NO_ON_DUTY%s waiting_for_owner", _target_tag("first_mate"))
        else:
            if target["session_id"] in _dispatcher_session_ids():
                # A-6: refuse to publish effective markers or deliver first-mate notices to any local dispatcher.
                (FIRST_MATE_INBOX / "antigravity-session.txt").unlink(missing_ok=True)
                logging.error(
                    "FIRST_MATE_REJECTED_DISPATCHER_SESSION%s endpoint=%s session=%s",
                    _target_tag("first_mate"),
                    target["endpoint"],
                    target["session_id"],
                )
                errors.append(
                    ValueError(f"first-mate session {target['session_id']} matches a local dispatcher route")
                )
            else:
                if _update_first_mate_roster(fm_state, current_fm):
                    save(path, state)
                if "observed_on_duty" not in fm_state:
                    prior_duty = (fm_state.get("baseline") or {}).get("on_duty")
                    fm_state["observed_on_duty"] = prior_duty or current_fm["on_duty"]
                    fm_state["shift_seq"] = 0
                    save(path, state)
                if current_fm["on_duty"] != fm_state["observed_on_duty"]:
                    fm_state["observed_on_duty"] = current_fm["on_duty"]
                    fm_state["shift_seq"] = int(fm_state.get("shift_seq") or 0) + 1
                    # Watchdog history belongs to the outgoing shift, even if the same session later returns.
                    fm_state.pop("wake", None)
                    fm_state.pop("waiter_down_since", None)
                    save(path, state)
                current_fm["on_duty_shift_seq"] = int(fm_state.get("shift_seq") or 0)

                if target["from_table"]:
                    skip = None
                else:
                    registered = first_mate_registered()
                    skip = None if registered == current_fm["on_duty"] else (
                        f"registered={registered or '-'} on_duty={current_fm['on_duty']}"
                    )

                has_no_on_duty_carryover = (
                    PROJECT_NAME is not None
                    and bool(fm_state.get("no_on_duty_pending") or fm_state.get("no_on_duty_notified"))
                )
                if has_no_on_duty_carryover and skip is not None:
                    # D2: handover window where duty issue updated to a new first mate (no delivery column)
                    # before local session.txt is written — update markers for the waiter, but DO NOT advance baseline!
                    _sync_antigravity_marker(current_fm["on_duty"], None)
                    write_first_mate_on_duty(current_fm["on_duty"], target["endpoint"])
                    logging.info("NO_ON_DUTY_WAIT_REG%s %s", _target_tag("first_mate"), skip)
                else:
                    if has_no_on_duty_carryover and skip is None:
                        if fm_state.get("baseline") is None:
                            seeded = json.loads(json.dumps(current_fm))
                            # This seed can be the only durable snapshot after a restart.
                            # Save just the eligible route, as for a regular cold start.
                            if compat:
                                codex_routes = routes if _uses_codex_queue(target) else {}
                            _select_first_mate_events(seeded, codex_routes)
                            if codex_routes:
                                fm_state.update(observations)
                            duty_entry = (seeded.get("issues") or {}).get(DUTY_ISSUE)
                            if isinstance(duty_entry, dict) and isinstance(duty_entry.get("comments"), dict):
                                # Strip non-quiet duty comments so requests arriving during or across the
                                # empty-duty handover window are delivered instead of swallowed as cold-start baseline.
                                duty_entry["comments"] = {
                                    cid: val
                                    for cid, val in duty_entry["comments"].items()
                                    if isinstance(val, list) and len(val) >= 2 and val[1] is True
                                }
                            fm_state["baseline"] = seeded
                        fm_state.pop("no_on_duty_pending", None)
                        fm_state.pop("no_on_duty_notified", None)
                        save(path, state)

                    # Isolation before visibility: revoke any mismatched antigravity-session.txt BEFORE
                    # cleaning stale notices or switching targets; grant it ONLY AFTER stale notices are gone.
                    if not target["from_table"]:
                        _sync_antigravity_marker(current_fm["on_duty"], None)
                    elif target["delivery"] != "antigravity_relay" or skip is not None:
                        _sync_antigravity_marker(target["session_id"], target["delivery"])
                    else:
                        agy_marker = FIRST_MATE_INBOX / "antigravity-session.txt"
                        if agy_marker.exists():
                            try:
                                existing_agy = agy_marker.read_text(encoding="utf-8-sig").strip()
                            except (OSError, UnicodeError):
                                existing_agy = ""
                            if existing_agy != target["session_id"]:
                                agy_marker.unlink(missing_ok=True)

                    if skip is None:
                        pending = fm_state.get("pending")
                        if pending is not None and pending.get("awaiting_waiter"):
                            p_notice, p_receipt = notice_paths(pending["id"], FIRST_MATE_INBOX)
                            p_failed = FIRST_MATE_INBOX / "failed" / p_notice.name
                            prev_recipient = pending.get("recipient") or (fm_state.get("baseline") or {}).get("on_duty")
                            if not p_receipt.exists() and prev_recipient and prev_recipient != target["session_id"]:
                                # duty issue switched to a new on-duty session before the prior recipient took the notice:
                                # drop the stale untaken batch BEFORE exposing antigravity-session.txt so relay.mjs
                                # cannot forward the previous recipient's notice, and tick_target emits one fresh batch.
                                p_notice.unlink(missing_ok=True)
                                p_failed.unlink(missing_ok=True)
                                fm_state.pop("pending", None)
                                save(path, state)
                        if target["delivery"] == "antigravity_relay" and FIRST_MATE_INBOX.exists():
                            for stray in sorted(FIRST_MATE_INBOX.glob("notice-*.txt")):
                                stray_recipient = _read_notice_recipient(stray)
                                if stray_recipient and stray_recipient != target["session_id"]:
                                    stray.unlink(missing_ok=True)

                    if target["from_table"]:
                        _sync_antigravity_marker(target["session_id"], target["delivery"])
                        if target["delivery"] == "claude_waiter":
                            _write_atomic_text(FIRST_MATE_INBOX / "session.txt", target["session_id"])
                        write_first_mate_on_duty(target["session_id"], target["endpoint"])
                    else:
                        _sync_antigravity_marker(current_fm["on_duty"], None)
                        write_first_mate_on_duty(current_fm["on_duty"], target["endpoint"])

                    fm_waiter_pid_name = "waiter.pid"
                    try:
                        if (
                            skip is None
                            and (
                                target["delivery"] == "antigravity_relay"
                                or (target["delivery"] is None and first_mate_antigravity(target["session_id"]))
                            )
                        ):
                            fm_waiter_inbox, fm_waiter_pid_name = _relay_pid_target("first_mate")
                        else:
                            fm_waiter_inbox = FIRST_MATE_INBOX
                    except OSError as error:
                        logging.warning("FIRST_MATE_ANTIGRAVITY_READ_FAILED%s %s", _target_tag("first_mate"), error)
                        fm_waiter_inbox = FIRST_MATE_INBOX

                    original = None

                    def _fm_changes(before, after, **kw):
                        nonlocal original
                        if compat and any(i.get("endpoint") in routes for i in after["issues"].values()):
                            # Changes merge comment history and update deduplication
                            # markers. Keep unmodified input until the route is final.
                            original = dict(after, issues={n: i.copy() for n, i in after["issues"].items()})
                        _select_first_mate_events(after, codex_routes)
                        return first_mate_changes(before, after, last_delivery=fm_state.get("last_delivery"),
                                                  codex_routes=codex_routes, **kw)

                    def _fm_deliver(message):
                        if target["delivery"] is None:
                            return deliver_first_mate_fn(message, target["session_id"])
                        return deliver_first_mate(message, target["session_id"], delivery=target["delivery"])

                    def _prepare_fm(before, after, changed, batch):
                        nonlocal codex_routes
                        if original is None:
                            return changed, None
                        message = batch_message_first_mate(changed, batch) if changed else None
                        session = target["session_id"]
                        queued, _ = _registered_first_mate_sender(session)
                        if queued != bool(codex_routes):
                            # No attempt yet. Rebuild events and the receipt snapshot
                            # from the same input, then send via the selected route.
                            codex_routes = routes if queued else {}
                            after.clear()
                            after.update(original, issues={n: i.copy() for n, i in original["issues"].items()})
                            _select_first_mate_events(after, codex_routes)
                            changed = first_mate_changes(before, after, last_delivery=fm_state.get("last_delivery"),
                                                         codex_routes=codex_routes)
                            message = batch_message_first_mate(changed, batch) if changed else None
                        if queued:
                            # The first snapshot and its observation share one save.
                            fm_state.update(observations)

                        def confirm():
                            actual, sender = _registered_first_mate_sender(session)
                            if actual != queued:
                                return None
                            return lambda: sender(message)

                        return changed, confirm

                    if fm_state.get("baseline") is None:
                        if compat:
                            codex_routes = routes if _uses_codex_queue(target) else {}
                        _select_first_mate_events(current_fm, codex_routes)
                    if codex_routes and (not compat or fm_state.get("baseline") is None):
                        fm_state.update(observations)
                    try:
                        tick_target(
                            path,
                            state,
                            "first_mate",
                            current_fm,
                            _fm_deliver,
                            batch_message_first_mate,
                            MANAGED_LABEL,
                            inbox=FIRST_MATE_INBOX,
                            changes_fn=_fm_changes,
                            prepare=_prepare_fm if compat else None,
                            skip_reason=skip,
                            waiter_inbox=fm_waiter_inbox,
                            recipient=target["session_id"],
                            waiter_pid_name=fm_waiter_pid_name,
                        )
                    except Exception as e:
                        errors.append(e)
                    if observations and codex_routes and original is None:
                        fm_state.update(observations)
                        save(path, state)

    if live:
        for key, cfg in ROUTE_CONFIGS.items():
            if cfg["delivery"] == "claude_waiter":
                claude_watchdog(path, state, inbox=cfg["inbox"], target=key)
            elif cfg["delivery"] == "file_waiter":
                file_waiter_watchdog(path, state, key)
            elif cfg["delivery"] == "antigravity_relay":
                antigravity_watch(path, state, inbox=cfg["inbox"], target=key, session=cfg["session_id"])

        if FIRST_MATE_ENABLED:
            fm_state = state.get("first_mate") or {}
            roster = _effective_first_mate_roster(fm_state, current_fm)
            on_duty = roster.get("on_duty")
            eff_target = _resolve_first_mate_target(roster) if on_duty else None
            dispatcher_ids = _dispatcher_session_ids()

            if eff_target and eff_target["session_id"] in dispatcher_ids:
                pass
            elif eff_target and eff_target["from_table"]:
                if eff_target["delivery"] == "codex_queue":
                    pass
                elif eff_target["delivery"] == "antigravity_relay":
                    antigravity_watch(
                        path, state, inbox=FIRST_MATE_INBOX, target="first_mate", session=eff_target["session_id"]
                    )
                elif eff_target["delivery"] == "claude_waiter":
                    claude_watchdog(path, state, inbox=FIRST_MATE_INBOX, target="first_mate",
                                    previous_batch=previous_fm_batch)
            else:
                try:
                    registered = first_mate_registered()
                    fm_on_duty = bool(registered) and registered == on_duty
                    fm_is_codex = fm_on_duty and first_mate_codex(on_duty)
                    fm_is_agy = fm_on_duty and not fm_is_codex and first_mate_antigravity(on_duty)
                except (OSError, UnicodeError) as error:
                    logging.error("WAKE_FLAG_FAILED%s registration read: %s", _target_tag("first_mate"), error)
                    fm_on_duty = fm_is_codex = fm_is_agy = False
                if fm_is_codex:
                    pass
                elif fm_is_agy:
                    antigravity_watch(path, state, inbox=FIRST_MATE_INBOX, target="first_mate", session=on_duty)
                elif fm_on_duty:
                    claude_watchdog(path, state, inbox=FIRST_MATE_INBOX, target="first_mate",
                                    previous_batch=previous_fm_batch)
        codex_watchdog(path, state)
        post_escalations()

    if errors:
        raise errors[0]


def _acquire_lock(lock_file):
    lock_file.seek(0)
    if os.name == "nt":
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
    else:  # pragma: no cover - POSIX lock fallback
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _log_config_error(config_path: Path, message: str) -> None:
    """Persist startup config errors to a predictable watch.log even under pythonw (stderr=None)."""
    target_dir = config_path.parent if config_path.parent.exists() else Path(__file__).resolve().parent
    try:
        with (target_dir / "watch.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{utc_now()} ERROR {message}\n")
    except OSError:
        pass


def _is_multiproject_mode() -> bool:
    return bool(PROJECT_ERRORS) or any(p.get("name") is not None for p in PROJECTS) or not PROJECTS


def _select_project_for_resolution(project_arg: str | None) -> dict:
    if not _is_multiproject_mode():
        if project_arg is not None:
            raise ValueError("--project is only valid when config defines 'projects'")
        return PROJECTS[0]
    if project_arg is None:
        if len(PROJECTS) == 1:
            return PROJECTS[0]
        raise ValueError("--project <name> is required for --resolve-sent/--resolve-unsent when multiple projects are configured")
    for proj in PROJECTS:
        if proj.get("name") == project_arg:
            return proj
    for bad_name, err_msg in PROJECT_ERRORS:
        if bad_name == project_arg:
            raise ValueError(f"project '{project_arg}' has a config error: {err_msg}")
    available = ", ".join(p["name"] for p in PROJECTS if p.get("name")) or "(none)"
    raise ValueError(f"unknown project '{project_arg}' (configured: {available})")


def main(argv=None):
    global _RUN_PROBE_CACHE
    parser = argparse.ArgumentParser(description="New-track GitHub collaboration watcher.")
    parser.add_argument(
        "--config",
        default=os.environ.get("MACS_CONFIG") or str(Path(__file__).resolve().parent / "config.json"),
        help="Path to external JSON configuration file.",
    )
    parser.add_argument(
        "--project",
        default=None,
        help="Project short name for --resolve-sent / --resolve-unsent when using 'projects' config.",
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--resolve-sent", nargs=2, metavar=("TARGET", "BATCH_ID"))
    actions.add_argument("--resolve-unsent", nargs=2, metavar=("TARGET", "BATCH_ID"))
    args = parser.parse_args(argv)

    resolution = None
    if args.resolve_sent:
        resolution = (args.resolve_sent[0], "sent", args.resolve_sent[1])
    elif args.resolve_unsent:
        resolution = (args.resolve_unsent[0], "unsent", args.resolve_unsent[1])
    if args.project is not None and resolution is None:
        parser.exit(1, "--project requires --resolve-sent or --resolve-unsent\n")

    config_path = Path(args.config).expanduser().resolve()
    try:
        configure(load_config(config_path), base_dir=config_path.parent)
    except Exception as error:
        msg = f"Config error ({config_path}): {error}"
        _log_config_error(config_path, msg)
        parser.exit(1, msg + "\n")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(DATA_DIR / "watch.log", maxBytes=256_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s", force=True)

    _RUN_PROBE_CACHE = {}
    try:
        with (DATA_DIR / "watch.lock").open("a+b") as lock:
            try:
                _acquire_lock(lock)
            except OSError:
                if resolution:
                    parser.exit(1, "watcher is busy; retry resolution later\n")
                logging.info("SKIPPED 跳过本轮：另一轮正在跑，这一轮没有执行")
                print("watcher is busy; this round was skipped")
                return
            try:
                if resolution:
                    target_project = _select_project_for_resolution(args.project)
                    apply_project_context(target_project)
                    PROJECT_DIR.mkdir(parents=True, exist_ok=True)
                    tick(PROJECT_DIR / "state.json", resolution=resolution)
                elif not _is_multiproject_mode():
                    if not ROUTE_CONFIGS and not FIRST_MATE_ENABLED:
                        logging.info("IDLE 没有启用的路线，大副通知也关着，这一轮什么都没检查")
                    tick(DATA_DIR / "state.json", resolution=None)
                else:
                    run_errors: list[str] = []
                    for bad_name, err_msg in PROJECT_ERRORS:
                        logging.error("CONFIG_SKIP_PROJECT [%s] %s", bad_name, err_msg)
                        run_errors.append(f"[{bad_name}] Config error: {err_msg}")
                    any_active = False
                    for proj in PROJECTS:
                        apply_project_context(proj)
                        if not ROUTE_CONFIGS and not FIRST_MATE_ENABLED:
                            continue
                        any_active = True
                        try:
                            PROJECT_DIR.mkdir(parents=True, exist_ok=True)
                            tick(PROJECT_DIR / "state.json")
                        except Exception as error:
                            logging.error("FAILED [%s] %s: %s", PROJECT_NAME, type(error).__name__, error)
                            run_errors.append(f"[{PROJECT_NAME}] {type(error).__name__}: {error}")
                    if not any_active and not run_errors:
                        logging.info("IDLE 没有启用的路线，大副通知也关着，这一轮什么都没检查")
                    if run_errors:
                        parser.exit(1, "\n".join(run_errors) + "\n")
            except SystemExit:
                raise
            except Exception as error:
                logging.error("FAILED %s: %s", type(error).__name__, error)
                parser.exit(1, f"{type(error).__name__}: {error}\n")
    finally:
        _RUN_PROBE_CACHE = None
        logging.getLogger().removeHandler(handler)
        handler.close()


if __name__ == "__main__":
    main()
