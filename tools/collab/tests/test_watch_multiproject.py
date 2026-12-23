"""TDD tests for #1359 S1 (#1362 / #1364): multi-project watcher, M1 ①②, I1-I4, X2, X3, and --project resolve."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

COLLAB_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = COLLAB_DIR.parents[1]
if str(COLLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLLAB_DIR))

import watch  # noqa: E402

BASELINE_COMMIT = "before"


def _load_baseline_watch(tmp_dir: Path):
    """Load baseline before tools/collab/watch.py from git when available (None on shallow CI clones)."""
    try:
        res = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "show", f"{BASELINE_COMMIT}:tools/collab/watch.py"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0 or not res.stdout:
        return None
    script = tmp_dir / "_baseline_watch_before.py"
    script.write_text(res.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("_baseline_watch_before", script)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _normalize_batch_ids(text: str) -> str:
    return re.sub(r"[0-9a-f]{32}", "<BATCH>", text)


TIME0 = "2026-11-30T01:00:00Z"
TIME1 = "2026-11-30T01:05:00Z"
TIME2 = "2026-11-30T01:10:00Z"
TIME3 = "2026-11-30T01:25:00Z"

FM_A1 = "local_aaaaaaaa-1111-1111-1111-111111111111"
FM_A2 = "aaaaaaaa-2222-2222-2222-222222222222"
FM_A3 = "aaaaaaaa-3333-3333-3333-333333333333"
FM_B1 = "local_bbbbbbbb-1111-1111-1111-111111111111"
FM_B2 = "bbbbbbbb-2222-2222-2222-222222222222"
FM_C1 = "local_cccccccc-1111-1111-1111-111111111111"

DISP_A_AGY = "11111111-aaaa-4aaa-8aaa-111111111111"
DISP_A_CODEX = "22222222-aaaa-4aaa-8aaa-222222222222"
DISP_B_AGY = "11111111-bbbb-4bbb-8bbb-111111111111"
DISP_B_CODEX = "22222222-bbbb-4bbb-8bbb-222222222222"
CODEX_RECEIPT = "44444444-4444-4444-4444-444444444444"


def make_duty_body(
    on_duty: str,
    *,
    software: str = "Claude 桌面应用",
    delivery: str | None = None,
    backups: list[tuple[int, str, str, str]] | None = None,
    empty_backup_section: bool = False,
) -> str:
    if delivery is not None:
        lines = [
            "## 当前在岗大副",
            "| 会话 ID | 软件 | 电脑 | 投递方式 | 上岗时间 |",
            "|---|---|---|---|---|",
            f"| `{on_duty}` | {software} | test-host | `{delivery}` | 2026-11-30 |",
        ]
    else:
        lines = [
            "## 当前在岗大副",
            "| 会话 ID | 软件 | 电脑 | 上岗时间 |",
            "|---|---|---|---|",
            f"| `{on_duty}` | {software} | test-host | 2026-11-30 |",
        ]
    if backups is not None:
        lines.extend([
            "",
            "## 备用大副",
            "| 顺位 | 执行端 | 会话 ID | 投递方式 | 说明 |",
            "|---|---|---|---|---|",
        ])
        for rank, endpoint, sid, deliv in backups:
            lines.append(f"| {rank} | `{endpoint}` | `{sid}` | `{deliv}` | 顺位 {rank} |")
    elif empty_backup_section:
        lines.extend(["", "## 备用大副", "本项目不配备用大副。"])
    return "\n".join(lines) + "\n"


def make_issue_with_dispatch(
    number: int,
    endpoint: str,
    first_mate_sid: str,
    *,
    version: str = "v1",
    dispatch_cid: int = 900,
    when: str = TIME0,
    header_fm_sid: str | None = None,
    label: str = "新轨",
) -> tuple[dict, list[dict]]:
    body = (
        f"大副｜Claude｜`{header_fm_sid or first_mate_sid}`\n"
        f"```agent-waker-pointer\n{{\"version\":\"{version}\",\"comment_id\":{dispatch_cid}}}\n```\n"
    )
    issue = {
        "number": number,
        "state": "open",
        "body": body,
        "updated_at": when,
        "labels": [{"name": label}],
    }
    dispatch_json = json.dumps(
        {"version": version, "endpoint": endpoint, "first_mate_session_id": first_mate_sid}
    )
    comments = [
        {
            "id": dispatch_cid,
            "created_at": when,
            "updated_at": when,
            "body": (
                f"大副｜Claude｜`{header_fm_sid or first_mate_sid}`\n"
                f"【大副 · #{number} 派开发任务 {version}】\n\n"
                f"```agent-waker-dispatch\n{dispatch_json}\n```\n"
            ),
        }
    ]
    return issue, comments


def make_binding_comment(
    cid: int,
    endpoint: str,
    session_id: str,
    *,
    version: str = "v1",
    status: str = "进行中",
    when: str = TIME0,
) -> dict:
    payload = json.dumps(
        {
            "endpoint": endpoint,
            "session_id": session_id,
            "confirmed_version": version,
            "status": status,
        },
        ensure_ascii=False,
    )
    return {
        "id": cid,
        "created_at": when,
        "updated_at": when,
        "body": (
            f"工程师｜Antigravity｜`{session_id}`\n"
            f"【工程师 · 绑定】\n\n"
            f"```agent-waker-binding\n{payload}\n```\n"
        ),
    }


class FakeMultiRepoHub:
    """In-memory multi-repository GitHub mock keyed by 'repos/<owner>/<repo>'."""

    def __init__(self) -> None:
        self.issues: dict[str, list[dict]] = {}
        self.comments: dict[str, dict[str, list[dict]]] = {}
        self.duty_bodies: dict[str, dict[str, str]] = {}
        self.failing_repos: set[str] = set()
        self.failing_duty_repos: set[str] = set()
        self.pulls: dict[str, list[dict]] = {}
        self.read_calls: list[str] = []

    def set_duty(self, repo: str, duty_issue: int, body: str) -> None:
        key = f"repos/{repo}"
        self.duty_bodies.setdefault(key, {})[str(duty_issue)] = body

    def add_issue(self, repo: str, issue: dict, comments: list[dict] | None = None) -> None:
        key = f"repos/{repo}"
        self.issues.setdefault(key, []).append(issue)
        self.comments.setdefault(key, {})[str(issue["number"])] = list(comments or [])

    def append_comment(self, repo: str, number: int, comment: dict) -> None:
        key = f"repos/{repo}"
        self.comments.setdefault(key, {}).setdefault(str(number), []).append(comment)

    def _split_repo(self, endpoint: str) -> tuple[str, str]:
        m = re.match(r"^(repos/[^/]+/[^/]+)(/.*)$", endpoint)
        if not m:
            raise AssertionError(f"unexpected endpoint: {endpoint}")
        return m.group(1), m.group(2)

    def pages(self, endpoint: str) -> list[dict]:
        self.read_calls.append(endpoint)
        repo_key, rest = self._split_repo(endpoint)
        if repo_key in self.failing_repos:
            raise RuntimeError(f"gh exit 1: HTTP 502 for {repo_key}")
        if rest.startswith("/issues?state=open"):
            return list(self.issues.get(repo_key, []))
        if rest.startswith("/pulls?state=open"):
            return list(self.pulls.get(repo_key, []))
        m = re.match(r"^/issues/(\d+)/comments", rest)
        if m:
            return list((self.comments.get(repo_key) or {}).get(m.group(1), []))
        raise AssertionError(f"unexpected pages endpoint: {endpoint}")

    def get_issue(self, number: str) -> dict:
        repo_key = watch.REPO
        self.read_calls.append(f"{repo_key}/issues/{number}")
        if repo_key in self.failing_repos or repo_key in self.failing_duty_repos:
            raise RuntimeError(f"gh exit 1: duty issue unavailable for {repo_key}")
        body = (self.duty_bodies.get(repo_key) or {}).get(str(number))
        if body is None:
            raise RuntimeError(f"duty issue #{number} not configured for {repo_key}")
        return {"number": int(number), "body": body}


def make_two_project_config(
    root: Path,
    *,
    alpha_root: bool = True,
    alpha_fm_enabled: bool = True,
    macs_fm_enabled: bool = True,
) -> dict:
    proj_a: dict = {
        "name": "alpha",
        "repository": "example/alpha",
        "duty_issue": 1339,
        "managed_label": "新轨",
        "first_mate": {"enabled": alpha_fm_enabled},
        "routes": {
            "antigravity": {
                "enabled": True,
                "endpoint": "test-host-antigravity",
                "delivery": "antigravity_relay",
                "session_id": DISP_A_AGY,
            },
            "codex": {
                "enabled": True,
                "endpoint": "test-host-codex",
                "delivery": "codex_queue",
                "session_id": DISP_A_CODEX,
            },
        },
    }
    if alpha_root:
        proj_a["data_dir"] = "."
    proj_b: dict = {
        "name": "macs",
        "repository": "example/macs",
        "duty_issue": 1,
        "managed_label": "新轨",
        "first_mate": {"enabled": macs_fm_enabled},
        "routes": {
            "antigravity": {
                "enabled": True,
                "endpoint": "test-host-antigravity",
                "delivery": "antigravity_relay",
                "session_id": DISP_B_AGY,
            },
            "codex": {
                "enabled": True,
                "endpoint": "test-host-codex",
                "delivery": "codex_queue",
                "session_id": DISP_B_CODEX,
            },
        },
    }
    return {
        "data_dir": str(root),
        "host_name": "test-host",
        "projects": [proj_a, proj_b],
    }


def write_config(path: Path, cfg: dict) -> Path:
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class MultiProjectLoopTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_two_projects_notify_independently_with_project_prefix(self) -> None:
        """A4 / R3.2 / R3.3 / I1-I3: two projects poll in one run with project-prefixed notices & isolated state."""
        cfg = make_two_project_config(self.root)
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1, delivery="claude_waiter"))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1, delivery="claude_waiter"))

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            # Round 1: establish baseline for both projects
            watch.main(["--config", str(cfg_path)])

        self.assertTrue((self.root / "state.json").is_file())
        self.assertTrue((self.root / "macs" / "state.json").is_file())

        # Round 2: one new issue per project dispatched by each project's own on-duty first mate
        issue_a, comments_a = make_issue_with_dispatch(1367, "test-host-antigravity", FM_A1, when=TIME1)
        issue_b, comments_b = make_issue_with_dispatch(12, "test-host-antigravity", FM_B1, when=TIME1)
        hub.add_issue("example/alpha", issue_a, comments_a)
        hub.add_issue("example/macs", issue_b, comments_b)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME1),
        ):
            watch.main(["--config", str(cfg_path)])

        notices_a = sorted((self.root / "antigravity").glob("notice-*.txt"))
        notices_b = sorted((self.root / "macs" / "antigravity").glob("notice-*.txt"))
        self.assertEqual(len(notices_a), 1)
        self.assertEqual(len(notices_b), 1)

        text_a = notices_a[0].read_text(encoding="utf-8")
        text_b = notices_b[0].read_text(encoding="utf-8")
        self.assertIn("项目 alpha", text_a)
        self.assertIn("[alpha] #1367  ", text_a)
        self.assertNotIn("[macs]", text_a)
        self.assertIn("项目 macs", text_b)
        self.assertIn("[macs] #12  ", text_b)
        self.assertNotIn("[alpha]", text_b)

        # Verify antigravity_watch extracts issue numbers from project-prefixed notice lines
        os.utime(notices_b[0], (1796000000, 1796000000))
        escalated: list[tuple[str, str]] = []
        state_b = json.loads((self.root / "macs" / "state.json").read_text(encoding="utf-8"))
        with (
            patch.object(watch, "escalate", side_effect=lambda name, body: escalated.append((name, body))),
            patch.object(watch, "claude_waiter_alive", return_value=False),
        ):
            watch.antigravity_watch(
                self.root / "macs" / "state.json",
                state_b,
                now="2026-12-01T00:00:00Z",
                inbox=self.root / "macs" / "antigravity",
                target="antigravity",
                session=DISP_B_AGY,
            )
        self.assertEqual(len(escalated), 1)
        self.assertIn("#12", escalated[0][1])

    def test_repo_failure_and_bad_project_config_isolated(self) -> None:
        """A7 / R3.4 / I1: one failing repo or bad project entry is skipped & logged; other projects still deliver."""
        # Case 1: runtime GitHub read error on alpha; macs still succeeds in the same round
        cfg = make_two_project_config(self.root)
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1, delivery="claude_waiter"))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1, delivery="claude_waiter"))

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            watch.main(["--config", str(cfg_path)])

        hub.failing_repos.add("repos/example/alpha")
        issue_b, comments_b = make_issue_with_dispatch(15, "test-host-antigravity", FM_B1, when=TIME1)
        hub.add_issue("example/macs", issue_b, comments_b)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME1),
            self.assertRaises(SystemExit) as ctx,
        ):
            watch.main(["--config", str(cfg_path)])

        self.assertNotEqual(ctx.exception.code, 0)
        notices_b = sorted((self.root / "macs" / "antigravity").glob("notice-*.txt"))
        self.assertEqual(len(notices_b), 1)
        self.assertIn("[macs] #15  ", notices_b[0].read_text(encoding="utf-8"))
        log_text = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIn("alpha", log_text)
        self.assertIn("ERROR", log_text)

        # Case 2: one project has a bad config field (placeholder repo); the other valid project still runs
        root2 = self.root / "case2"
        root2.mkdir()
        bad_cfg = make_two_project_config(root2, alpha_root=False)
        bad_cfg["projects"][0]["repository"] = "owner/repository"
        cfg2_path = write_config(root2 / "config.json", bad_cfg)
        hub2 = FakeMultiRepoHub()
        hub2.set_duty("example/macs", 1, make_duty_body(FM_B1, delivery="claude_waiter"))

        with (
            patch.object(watch, "github_pages", side_effect=hub2.pages),
            patch.object(watch, "github_issue", side_effect=hub2.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
            self.assertRaises(SystemExit) as ctx2,
        ):
            watch.main(["--config", str(cfg2_path)])

        self.assertNotEqual(ctx2.exception.code, 0)
        self.assertTrue((root2 / "macs" / "state.json").is_file())
        self.assertFalse((root2 / "alpha" / "state.json").exists())
        log2 = (root2 / "watch.log").read_text(encoding="utf-8")
        self.assertIn("alpha", log2)
        self.assertIn("ERROR", log2)

    def test_duplicate_project_dir_or_name_rejected_at_startup(self) -> None:
        """I1 / I2: duplicate directories, duplicate names, mixed legacy+projects, or 0 valid projects fail at startup."""
        # Two projects pointing to root "."
        cfg_same_root = make_two_project_config(self.root, alpha_root=True)
        cfg_same_root["projects"][1]["data_dir"] = "."
        with self.assertRaises(ValueError):
            watch.configure(cfg_same_root)

        # Project B explicitly pointing to Project A's default subdir
        cfg_collide_sub = make_two_project_config(self.root, alpha_root=False)
        cfg_collide_sub["projects"][1]["data_dir"] = "alpha"
        with self.assertRaises(ValueError):
            watch.configure(cfg_collide_sub)

        # Case-insensitive duplicate project name
        cfg_dup_name = make_two_project_config(self.root, alpha_root=False)
        cfg_dup_name["projects"][1]["name"] = "ALPHA"
        with self.assertRaises(ValueError):
            watch.configure(cfg_dup_name)

        # Mixing projects with top-level legacy repository key
        cfg_mixed = make_two_project_config(self.root)
        cfg_mixed["repository"] = "example/alpha"
        with self.assertRaises(ValueError):
            watch.configure(cfg_mixed)

        # Empty projects list
        with self.assertRaises(ValueError):
            watch.configure({"data_dir": str(self.root), "host_name": "test-host", "projects": []})

        # All projects invalid (0 valid projects remaining)
        cfg_all_bad = make_two_project_config(self.root)
        cfg_all_bad["projects"][0]["repository"] = "owner/repository"
        cfg_all_bad["projects"][1]["duty_issue"] = 0
        with self.assertRaises(ValueError):
            watch.configure(cfg_all_bad)

    def test_explicit_project_data_dir_and_idle_when_all_disabled(self) -> None:
        """I2 / #1354 compat: explicit project data_dir path works; all-disabled projects log IDLE and exit 0."""
        external_dir = self.root / "external-project-data"
        cfg_explicit = make_two_project_config(self.root, alpha_root=False)
        cfg_explicit["projects"][0]["data_dir"] = str(external_dir)
        watch.configure(cfg_explicit)
        self.assertEqual(watch.PROJECTS[0]["project_dir"], external_dir.resolve())

        # All projects explicitly disabled -> IDLE log and exit 0
        idle_root = self.root / "idle_case"
        idle_root.mkdir()
        idle_cfg = {
            "data_dir": str(idle_root),
            "host_name": "test-host",
            "projects": [
                {
                    "name": "alpha",
                    "enabled": False,
                    "repository": "example/alpha",
                    "duty_issue": 1339,
                    "managed_label": "新轨",
                    "first_mate": {"enabled": True},
                    "routes": {},
                }
            ],
        }
        idle_cfg_path = write_config(idle_root / "config.json", idle_cfg)
        watch.main(["--config", str(idle_cfg_path)])
        self.assertIn("IDLE 没有启用的路线，大副通知也关着，这一轮什么都没检查", (idle_root / "watch.log").read_text(encoding="utf-8"))

    def test_project_mkdir_error_isolated_and_disabled_project_allows_same_dir(self) -> None:
        """C3 / C10: project data_dir mkdir failure is isolated to that project; disabled entry does not trigger dir conflict."""
        # Part 1: disabled second project pointing to same "." root must NOT fail startup
        cfg_disabled_same = make_two_project_config(self.root, alpha_root=True)
        cfg_disabled_same["projects"][1]["data_dir"] = "."
        cfg_disabled_same["projects"][1]["enabled"] = False
        watch.configure(cfg_disabled_same)
        self.assertEqual([p["name"] for p in watch.PROJECTS], ["alpha"])

        # Part 2: first project's data_dir points to an existing regular file -> mkdir fails ONLY for project 1; project 2 runs!
        blocker_file = self.root / "not-a-directory"
        blocker_file.write_text("file", encoding="utf-8")
        cfg_bad_dir = make_two_project_config(self.root, alpha_root=False)
        cfg_bad_dir["projects"][0]["data_dir"] = str(blocker_file)
        cfg_path = write_config(self.root / "config-mkdir.json", cfg_bad_dir)

        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1, delivery="claude_waiter"))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1, delivery="claude_waiter"))

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
            self.assertRaises(SystemExit) as ctx,
        ):
            watch.main(["--config", str(cfg_path)])

        self.assertNotEqual(ctx.exception.code, 0)
        self.assertTrue((self.root / "macs" / "state.json").is_file())
        self.assertTrue(any("repos/example/macs" in c for c in hub.read_calls))

    def test_projects_mode_rejects_escaping_or_overlapping_route_inboxes(self) -> None:
        """C4: projects mode constrains route inbox_dir inside project data_dir and rejects cross-project inbox overlap."""
        # Case 1: project B tries to point inbox_dir to project A's absolute inbox path -> project B skipped, A unaffected
        cfg_abs = make_two_project_config(self.root, alpha_root=True)
        cfg_abs["projects"][1]["routes"]["antigravity"]["inbox_dir"] = str(self.root / "antigravity")
        watch.configure(cfg_abs)
        self.assertEqual([p["name"] for p in watch.PROJECTS], ["alpha"])
        self.assertEqual(len(watch.PROJECT_ERRORS), 1)
        self.assertEqual(watch.PROJECT_ERRORS[0][0], "macs")

        # Case 2: project B tries to escape via relative "../antigravity" -> rejected
        cfg_rel = make_two_project_config(self.root, alpha_root=True)
        cfg_rel["projects"][1]["routes"]["antigravity"]["inbox_dir"] = "../antigravity"
        watch.configure(cfg_rel)
        self.assertEqual([p["name"] for p in watch.PROJECTS], ["alpha"])
        self.assertEqual(len(watch.PROJECT_ERRORS), 1)

        # Case 3: project A (root ".") sets nested relative inbox_dir="macs/antigravity" colliding with project B -> startup ValueError
        cfg_overlap = make_two_project_config(self.root, alpha_root=True)
        cfg_overlap["projects"][0]["routes"]["antigravity"]["inbox_dir"] = "macs/antigravity"
        with self.assertRaises(ValueError):
            watch.configure(cfg_overlap)

        # Case 4 (C4 exact #1365 v2 sample): A uses root "." with route inbox "shared",
        # B uses data_dir="shared" with route inbox "failed" (nested under A's inbox!) -> startup ValueError
        cfg_nested_failed = make_two_project_config(self.root, alpha_root=True)
        cfg_nested_failed["projects"][0]["routes"]["antigravity"]["inbox_dir"] = "shared"
        cfg_nested_failed["projects"][1]["data_dir"] = "shared"
        cfg_nested_failed["projects"][1]["routes"]["antigravity"]["inbox_dir"] = "failed"
        with self.assertRaises(ValueError):
            watch.configure(cfg_nested_failed)

        # Case 5 (C4 whole-class containment): root A inbox "macs/sub" inside B's data_dir, or B data_dir inside A's inbox,
        # or same-project nested route inboxes ("shared" and "shared/delivered") -> all rejected!
        cfg_in_b_dir = make_two_project_config(self.root, alpha_root=True)
        cfg_in_b_dir["projects"][0]["routes"]["antigravity"]["inbox_dir"] = "macs/sub"
        with self.assertRaises(ValueError):
            watch.configure(cfg_in_b_dir)

        cfg_b_inside_a_inbox = make_two_project_config(self.root, alpha_root=True)
        cfg_b_inside_a_inbox["projects"][0]["routes"]["antigravity"]["inbox_dir"] = "shared"
        cfg_b_inside_a_inbox["projects"][1]["data_dir"] = "shared"
        cfg_b_inside_a_inbox["projects"][1]["first_mate"] = {"enabled": False}
        cfg_b_inside_a_inbox["projects"][1]["routes"] = {
            "codex": {
                "enabled": True,
                "endpoint": "test-host-codex",
                "delivery": "codex_queue",
                "session_id": DISP_B_CODEX,
            }
        }
        with self.assertRaises(ValueError):
            watch.configure(cfg_b_inside_a_inbox)

        cfg_same_proj_nested = make_two_project_config(self.root, alpha_root=False)
        cfg_same_proj_nested["projects"][0]["routes"]["antigravity"]["inbox_dir"] = "shared"
        cfg_same_proj_nested["projects"][0]["routes"]["claude"] = {
            "enabled": True,
            "endpoint": "test-host-claude",
            "delivery": "claude_waiter",
            "inbox_dir": "shared/delivered",
        }
        watch.configure(cfg_same_proj_nested)
        self.assertEqual([p["name"] for p in watch.PROJECTS], ["macs"])
        self.assertEqual(watch.PROJECT_ERRORS[0][0], "alpha")


class RootDirContinuityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _seed_baseline_legacy_pending(
        self,
        root: Path,
        hub: FakeMultiRepoHub,
        *,
        fm_enabled: bool,
        issue_num: int = 1364,
    ) -> tuple[Path, str]:
        """Generate starting <root>/state.json + untaken notice using real baseline before watch.py when available."""
        legacy_cfg = {
            "repository": "example/alpha",
            "duty_issue": 1339,
            "managed_label": "新轨",
            "data_dir": str(root),
            "host_name": "test-host",
            "first_mate": {"enabled": fm_enabled},
            "routes": {
                "antigravity": {
                    "enabled": True,
                    "endpoint": "test-host-antigravity",
                    "delivery": "antigravity_relay",
                    "session_id": DISP_A_AGY,
                },
                "codex": {
                    "enabled": True,
                    "endpoint": "test-host-codex",
                    "delivery": "codex_queue",
                    "session_id": DISP_A_CODEX,
                },
            },
        }
        cfg_path = write_config(root / "config.json", legacy_cfg)
        issue_agy, comments_agy = make_issue_with_dispatch(issue_num, "test-host-antigravity", FM_A1, when=TIME1)

        baseline_mod = _load_baseline_watch(root)
        if baseline_mod is not None:
            def _baseline_get_issue(num: str) -> dict:
                body = (hub.duty_bodies.get(baseline_mod.REPO) or {}).get(str(num))
                if body is None:
                    raise RuntimeError(f"duty issue #{num} missing")
                return {"number": int(num), "body": body}

            with (
                patch.object(baseline_mod, "github_pages", side_effect=hub.pages),
                patch.object(baseline_mod, "github_issue", side_effect=_baseline_get_issue),
                patch.object(baseline_mod, "post_escalations"),
                patch.object(baseline_mod, "claude_watchdog"),
                patch.object(baseline_mod, "antigravity_watch"),
                patch.object(baseline_mod, "utc_now", return_value=TIME0),
            ):
                baseline_mod.main(["--config", str(cfg_path)])

            hub.add_issue("example/alpha", issue_agy, comments_agy)
            with (
                patch.object(baseline_mod, "github_pages", side_effect=hub.pages),
                patch.object(baseline_mod, "github_issue", side_effect=_baseline_get_issue),
                patch.object(baseline_mod, "post_escalations"),
                patch.object(baseline_mod, "claude_watchdog"),
                patch.object(baseline_mod, "antigravity_watch"),
                patch.object(baseline_mod, "utc_now", return_value=TIME1),
            ):
                baseline_mod.main(["--config", str(cfg_path)])
        else:
            # Shallow-clone fallback (e.g. GitHub Actions ci-tools fetch-depth=1): exact pre-S1 state.json shape
            # (no known_first_mates, no dispatch_comment, no dispatch_first_mate).
            hub.add_issue("example/alpha", issue_agy, comments_agy)
            batch_id = "0123456789abcdef0123456789abcdef"
            (root / "antigravity" / "delivered").mkdir(parents=True, exist_ok=True)
            (root / "antigravity" / f"notice-{batch_id}.txt").write_text(
                f"GitHub 有更新（本机只读监听，批次 {batch_id}，新加坡时间）：\n"
                f"#{issue_num}  2026-11-30 09:05:00 新单（派单 v1，没有本执行端的绑定）｜派单 v1｜未绑定｜组长记录：无\n",
                encoding="utf-8",
            )
            legacy_state: dict = {
                "antigravity": {
                    "baseline": {"duty_comments": {}, "format": 2, "issues": {}, "left": {}},
                    "pending": {
                        "at": TIME1,
                        "awaiting_waiter": True,
                        "changes": {str(issue_num): {"新单（派单 v1，没有本执行端的绑定）": TIME1}},
                        "id": batch_id,
                        "issues": [str(issue_num)],
                        "snapshot": {
                            "duty_comments": {},
                            "format": 2,
                            "issues": {
                                str(issue_num): {
                                    "info": {"record": [], "session": None, "status": None, "version": "v1"},
                                    "last_comment_at": TIME1,
                                    "others": {},
                                    "replies": {},
                                    "running_session": None,
                                    "triggers": {"unbound:v1": [TIME1, "新单（派单 v1，没有本执行端的绑定）"]},
                                }
                            },
                            "left": {},
                        },
                    },
                },
                "codex": {"baseline": {"duty_comments": {}, "format": 2, "issues": {}, "left": {}}},
            }
            (root / "state.json").write_text(json.dumps(legacy_state, ensure_ascii=False), encoding="utf-8")

        [pending_notice] = sorted((root / "antigravity").glob("notice-*.txt"))
        state_before = json.loads((root / "state.json").read_text(encoding="utf-8"))
        # Confirm starting state truly lacks S1-only fields (generated by baseline before).
        self.assertNotIn("known_first_mates", state_before["antigravity"]["baseline"])
        self.assertNotIn("dispatch_comment", state_before["antigravity"]["pending"]["snapshot"]["issues"][str(issue_num)])
        return pending_notice, state_before["antigravity"]["pending"]["id"]

    def test_alpha_root_dir_migration_preserves_state_and_pending_notice(self) -> None:
        """X3 / R6.4 / C6 / #1361 #2: migrating baseline before state into projects with data_dir='.' keeps state & pending notice."""
        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1, delivery="claude_waiter"))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1, delivery="claude_waiter"))

        pending_notice, pending_batch_id = self._seed_baseline_legacy_pending(self.root, hub, fm_enabled=True)
        cfg_path = self.root / "config.json"

        # Switch config.json to multi-project 'projects' format with alpha data_dir="."
        multi_cfg = make_two_project_config(self.root, alpha_root=True)
        write_config(cfg_path, multi_cfg)

        # A brand-new Codex dispatch arrives right before the first multi-project run (must NOT be swallowed as cold BASELINE)
        issue_codex, comments_codex = make_issue_with_dispatch(1366, "test-host-codex", FM_A1, when=TIME2)
        hub.add_issue("example/alpha", issue_codex, comments_codex)
        queued_codex: list[tuple[str, str]] = []

        def fake_enqueue(msg: str, tid: str) -> str:
            queued_codex.append((msg, tid))
            return CODEX_RECEIPT

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "enqueue_thread", side_effect=fake_enqueue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME2),
        ):
            watch.main(["--config", str(cfg_path)])

        self.assertTrue(pending_notice.exists())
        self.assertEqual(len(queued_codex), 1)
        self.assertIn("[alpha] #1366  ", queued_codex[0][0])
        self.assertEqual(queued_codex[0][1], DISP_A_CODEX)
        state_mid = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state_mid["antigravity"]["pending"]["id"], pending_batch_id)
        self.assertTrue((self.root / "macs" / "state.json").is_file())
        log_text = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIn(f"WAITING [alpha/antigravity] batch={pending_batch_id}", log_text)

        # Deliver the pending notice into delivered/, verify next round advances baseline cleanly
        delivered_path = self.root / "antigravity" / "delivered" / pending_notice.name
        delivered_path.parent.mkdir(parents=True, exist_ok=True)
        pending_notice.replace(delivered_path)
        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "enqueue_thread", side_effect=fake_enqueue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME3),
        ):
            watch.main(["--config", str(cfg_path)])

        state_after = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("pending", state_after["antigravity"])
        self.assertIn("1364", state_after["antigravity"]["baseline"]["issues"])

    def test_baseline_migration_with_simultaneous_zero_backup_handover(self) -> None:
        """C6 / X3 / M1 ①: migrating baseline before state (first_mate disabled) with simultaneous 0-backup handover keeps tracked issue."""
        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1))

        # Seed legacy state.json + untaken v1 pending batch using baseline before (first_mate.enabled=False!)
        pending_notice, pending_batch_id = self._seed_baseline_legacy_pending(self.root, hub, fm_enabled=False)

        # Simultaneous 0-backup handover BEFORE migrating to projects: FM_A1 -> FM_A2
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A2))
        multi_cfg = make_two_project_config(self.root, alpha_root=True, alpha_fm_enabled=False, macs_fm_enabled=False)
        cfg_path = write_config(self.root / "config.json", multi_cfg)

        # Round 1 after migration: pending stays WAITING
        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME2),
        ):
            watch.main(["--config", str(cfg_path)])
        self.assertTrue(pending_notice.exists())
        state_mid = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state_mid["antigravity"]["pending"]["id"], pending_batch_id)

        # Receipt arrives -> Round 2 must KEEP #1364 in baseline (NOT drop it or emit ROUTE_LEFT!)
        delivered_path = self.root / "antigravity" / "delivered" / pending_notice.name
        delivered_path.parent.mkdir(parents=True, exist_ok=True)
        pending_notice.replace(delivered_path)
        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME3),
        ):
            watch.main(["--config", str(cfg_path)])

        state_after = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("pending", state_after["antigravity"])
        self.assertIn("1364", state_after["antigravity"]["baseline"]["issues"])
        self.assertEqual(state_after["antigravity"]["baseline"]["issues"]["1364"]["dispatch_first_mate"], FM_A1)
        # No spurious ROUTE_LEFT notice emitted!
        self.assertEqual(list((self.root / "antigravity").glob("notice-*.txt")), [])


class MultiProjectWatchdogAndResolveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_watchdogs_and_escalations_scoped_per_project(self) -> None:
        """X2 / #1361 #4: watchdogs & post_escalations run per project and post ONLY to each project's own duty issue."""
        cfg = {
            "data_dir": str(self.root),
            "host_name": "test-host",
            "projects": [
                {
                    "name": "alpha",
                    "repository": "example/alpha",
                    "duty_issue": 10,
                    "managed_label": "新轨",
                    "first_mate": {"enabled": False},
                    "routes": {
                        "antigravity": {
                            "enabled": True,
                            "endpoint": "test-host-antigravity",
                            "delivery": "antigravity_relay",
                            "session_id": DISP_A_AGY,
                        },
                    },
                },
                {
                    "name": "beta",
                    "repository": "example/beta",
                    "duty_issue": 20,
                    "managed_label": "新轨",
                    "first_mate": {"enabled": False},
                    "routes": {
                        "claude": {
                            "enabled": True,
                            "endpoint": "test-host-claude",
                            "delivery": "claude_waiter",
                        },
                    },
                },
            ],
        }
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 10, make_duty_body(FM_A1))
        hub.set_duty("example/beta", 20, make_duty_body(FM_B1))

        # Seed a stale notice in alpha's antigravity inbox and a waiter_down_since in beta's state.json
        alpha_agy = self.root / "alpha" / "antigravity"
        (alpha_agy / "delivered").mkdir(parents=True)
        stale_notice = alpha_agy / "notice-0123456789abcdef0123456789abcdef.txt"
        stale_notice.write_text(
            "GitHub 有更新（项目 alpha，本机只读监听，批次 0123456789abcdef0123456789abcdef，新加坡时间）：\n"
            "[alpha] #101  2026-11-30 09:00:00 新单\n",
            encoding="utf-8",
        )
        os.utime(stale_notice, (1796000000, 1796000000))

        beta_dir = self.root / "beta"
        (beta_dir / "claude").mkdir(parents=True)
        (beta_dir / "state.json").write_text(
            json.dumps({"claude": {"waiter_down_since": TIME0}}),
            encoding="utf-8",
        )

        posted_cmds: list[list[str]] = []

        def fake_run(args, timeout, env=None):
            posted_cmds.append([str(a) for a in args])
            return subprocess.CompletedProcess(args, 0, stdout=b"https://example/comment/1\n", stderr=b"")

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "claude_waiter_alive", return_value=False),
            patch.object(watch, "posted_escalation", return_value=None),
            patch.object(watch, "run_command", side_effect=fake_run),
            patch.object(watch, "utc_now", return_value=TIME3),
        ):
            watch.main(["--config", str(cfg_path)])

        # Alpha's escalation was posted ONLY to example/alpha #10 (never to example/beta #20)
        self.assertEqual(len(posted_cmds), 1)
        cmd = posted_cmds[0]
        self.assertIn("10", cmd)
        self.assertIn("example/alpha", cmd)
        self.assertNotIn("example/beta", cmd)
        self.assertEqual(list((self.root / "alpha" / "escalate").glob("*.md")), [])

        # Beta's claude watchdog wrote wake-needed.txt into beta's own claude inbox
        self.assertTrue((beta_dir / "claude" / watch.WAKE_FLAG).is_file())
        self.assertFalse((self.root / "alpha" / "claude" / watch.WAKE_FLAG).exists())

    def test_machine_probe_cache_reused_within_single_run(self) -> None:
        """X2: machine-level read-only probes (session_statuses) are cached within one run and cleared afterward."""
        calls = 0

        def fake_run(args, timeout, env=None):
            nonlocal calls
            calls += 1
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=json.dumps([{"sessionId": "cli-1", "status": "idle"}]).encode("utf-8"),
                stderr=b"",
            )

        self.assertIsNone(watch._RUN_PROBE_CACHE)
        watch._RUN_PROBE_CACHE = {}
        try:
            with patch.object(watch, "run_command", side_effect=fake_run):
                first = watch.session_statuses()
                second = watch.session_statuses()
        finally:
            watch._RUN_PROBE_CACHE = None
        self.assertEqual(calls, 1)
        self.assertEqual(first, {"cli-1": "idle"})
        self.assertEqual(second, {"cli-1": "idle"})

    def test_resolve_cli_requires_and_scopes_by_project(self) -> None:
        """M1 / X2: --resolve-sent/--resolve-unsent --project targets only that project's state.json."""
        cfg = make_two_project_config(self.root, alpha_root=True)
        cfg_path = write_config(self.root / "config.json", cfg)

        state_a = {
            "codex": {
                "baseline": {"issues": {}},
                "pending": {"id": "batch-a", "at": TIME0, "issues": ["100"], "snapshot": {"issues": {"100": {}}}},
            }
        }
        state_b = {
            "codex": {
                "baseline": {"issues": {}},
                "pending": {"id": "batch-b", "at": TIME0, "issues": ["200"], "snapshot": {"issues": {"200": {}}}},
            }
        }
        (self.root / "state.json").write_text(json.dumps(state_a), encoding="utf-8")
        (self.root / "macs").mkdir(parents=True, exist_ok=True)
        (self.root / "macs" / "state.json").write_text(json.dumps(state_b), encoding="utf-8")

        # Multi-project without --project must fail and modify nothing
        with self.assertRaises(SystemExit) as ctx_missing:
            watch.main(["--config", str(cfg_path), "--resolve-sent", "codex", "batch-b"])
        self.assertNotEqual(ctx_missing.exception.code, 0)
        self.assertIn("pending", json.loads((self.root / "macs" / "state.json").read_text(encoding="utf-8"))["codex"])

        # Unknown project name must fail
        with self.assertRaises(SystemExit) as ctx_unknown:
            watch.main(["--config", str(cfg_path), "--project", "nope", "--resolve-sent", "codex", "batch-b"])
        self.assertNotEqual(ctx_unknown.exception.code, 0)

        # --project without --resolve-* must fail
        with self.assertRaises(SystemExit) as ctx_no_resolve:
            watch.main(["--config", str(cfg_path), "--project", "macs"])
        self.assertNotEqual(ctx_no_resolve.exception.code, 0)

        # --project macs resolves ONLY macs and leaves alpha held batch untouched
        watch.main(["--config", str(cfg_path), "--project", "macs", "--resolve-sent", "codex", "batch-b"])
        after_a = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        after_b = json.loads((self.root / "macs" / "state.json").read_text(encoding="utf-8"))
        self.assertIn("pending", after_a["codex"])
        self.assertNotIn("pending", after_b["codex"])
        self.assertIn("200", after_b["codex"]["baseline"]["issues"])

        # Single-project 'projects' config allows omitting --project for --resolve-unsent
        single_proj_cfg = {
            "data_dir": str(self.root),
            "host_name": "test-host",
            "projects": [cfg["projects"][0]],
        }
        single_cfg_path = write_config(self.root / "single-projects.json", single_proj_cfg)
        watch.main(["--config", str(single_cfg_path), "--resolve-unsent", "codex", "batch-a"])
        after_a2 = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("pending", after_a2["codex"])
        self.assertEqual(after_a2["codex"]["baseline"]["issues"], {})

        # C8: 1 valid project + 1 invalid project entry -> omitting --project resolves the sole valid project!
        (self.root / "state.json").write_text(json.dumps(state_a), encoding="utf-8")
        one_valid_cfg = make_two_project_config(self.root, alpha_root=True)
        one_valid_cfg["projects"][1]["repository"] = "owner/repository"
        one_valid_path = write_config(self.root / "one-valid-projects.json", one_valid_cfg)
        watch.main(["--config", str(one_valid_path), "--resolve-unsent", "codex", "batch-a"])
        after_a3 = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("pending", after_a3["codex"])

    def test_relay_pid_inbox_never_falls_back_to_other_project_root(self) -> None:
        """C7: _relay_pid_inbox stays strictly within the active project's directory and never reads another project's PID."""
        cfg = make_two_project_config(self.root, alpha_root=True)
        cfg["projects"][1]["routes"] = {}  # macs has no antigravity dispatcher route
        watch.configure(cfg)
        (self.root / "antigravity").mkdir(parents=True, exist_ok=True)
        (self.root / "antigravity" / "waiter.pid").write_text("99999", encoding="utf-8")

        watch.apply_project_context(watch.PROJECTS[1])  # macs
        self.assertEqual(watch._relay_pid_inbox("first_mate"), (self.root / "macs" / "antigravity").resolve())


class DispatchOwnershipTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_foreign_first_mate_dispatch_ignored_including_mac_mode(self) -> None:
        """A29 / R3.1 / M1 ① / #1361 #1: foreign project first-mate dispatch never wakes local dispatcher, even with first_mate disabled."""
        for fm_enabled in (True, False):
            with self.subTest(first_mate_enabled=fm_enabled):
                sub = self.root / f"fm_{fm_enabled}"
                sub.mkdir()
                cfg = make_two_project_config(sub, alpha_fm_enabled=fm_enabled)
                cfg_path = write_config(sub / "config.json", cfg)
                hub = FakeMultiRepoHub()
                hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1, delivery="claude_waiter"))
                hub.set_duty("example/macs", 1, make_duty_body(FM_B1, delivery="claude_waiter"))

                with (
                    patch.object(watch, "github_pages", side_effect=hub.pages),
                    patch.object(watch, "github_issue", side_effect=hub.get_issue),
                    patch.object(watch, "post_escalations"),
                    patch.object(watch, "claude_watchdog"),
                    patch.object(watch, "antigravity_watch"),
                    patch.object(watch, "utc_now", return_value=TIME0),
                ):
                    watch.main(["--config", str(cfg_path)])

                # Foreign FM_B1 writes a dispatch in alpha repo; also a spoofed header mismatch
                foreign_issue, foreign_comments = make_issue_with_dispatch(
                    1369, "test-host-antigravity", FM_B1, when=TIME1
                )
                spoof_issue, spoof_comments = make_issue_with_dispatch(
                    1370, "test-host-antigravity", FM_A1, header_fm_sid=FM_B1, when=TIME1
                )
                hub.add_issue("example/alpha", foreign_issue, foreign_comments)
                hub.add_issue("example/alpha", spoof_issue, spoof_comments)

                with (
                    patch.object(watch, "github_pages", side_effect=hub.pages),
                    patch.object(watch, "github_issue", side_effect=hub.get_issue),
                    patch.object(watch, "post_escalations"),
                    patch.object(watch, "claude_watchdog"),
                    patch.object(watch, "antigravity_watch"),
                    patch.object(watch, "utc_now", return_value=TIME1),
                ):
                    watch.main(["--config", str(cfg_path)])

                self.assertEqual(list((sub / "antigravity").glob("notice-*.txt")), [])

    def test_duty_read_failure_fails_closed_for_dispatch_ownership(self) -> None:
        """First Mate Note #2 / C2: duty issue read failure fails closed with ZERO side effects (watchdogs/escalations untouched)."""
        cfg = make_two_project_config(self.root, alpha_fm_enabled=False, macs_fm_enabled=False)
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1))

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            watch.main(["--config", str(cfg_path)])

        # Pre-seed an escalation file for alpha; do NOT mock out post_escalations()!
        esc_dir = self.root / "escalate"
        esc_dir.mkdir(parents=True, exist_ok=True)
        pending_esc = esc_dir / "keep-me.md"
        pending_esc.write_text("pending escalation body\n", encoding="utf-8")

        # Now alpha's duty issue fails to read while a foreign dispatch exists; macs has a valid new dispatch
        hub.failing_duty_repos.add("repos/example/alpha")
        foreign_issue, foreign_comments = make_issue_with_dispatch(1371, "test-host-antigravity", FM_B1, when=TIME1)
        hub.add_issue("example/alpha", foreign_issue, foreign_comments)
        valid_b, valid_b_comments = make_issue_with_dispatch(21, "test-host-antigravity", FM_B1, when=TIME1)
        hub.add_issue("example/macs", valid_b, valid_b_comments)

        posted_cmds: list[list[str]] = []

        def fake_run(args, timeout, env=None):
            posted_cmds.append([str(a) for a in args])
            return subprocess.CompletedProcess(args, 0, stdout=b"https://example/comment/1\n", stderr=b"")

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "posted_escalation", return_value=None),
            patch.object(watch, "run_command", side_effect=fake_run),
            patch.object(watch, "antigravity_watch") as agy_wd,
            patch.object(watch, "utc_now", return_value=TIME1),
            self.assertRaises(SystemExit) as ctx,
        ):
            watch.main(["--config", str(cfg_path)])

        self.assertNotEqual(ctx.exception.code, 0)
        # Alpha failed closed with ZERO side effects: 0 notices, 0 escalations posted, queue file preserved, watchdog skipped!
        self.assertEqual(list((self.root / "antigravity").glob("notice-*.txt")), [])
        self.assertEqual(posted_cmds, [])
        self.assertTrue(pending_esc.is_file())
        self.assertTrue(all(call.kwargs.get("inbox") != (self.root / "antigravity").resolve() for call in agy_wd.call_args_list))
        # Macs succeeded in the same round!
        self.assertEqual(len(list((self.root / "macs" / "antigravity").glob("notice-*.txt"))), 1)

    def test_foreign_dispatch_with_same_bound_version_still_rejected(self) -> None:
        """C5 / M1 ① / A29: a foreign first mate's v1 dispatch is rejected even when the issue already has a v1 binding + due next_wake_at."""
        cfg = make_two_project_config(self.root, alpha_fm_enabled=False, macs_fm_enabled=False)
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1))

        # Round 1: establish empty baseline
        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            watch.main(["--config", str(cfg_path)])

        # Issue #50 points to FOREIGN FM_B1's v1 dispatch AND already carries a v1 binding with a past due next_wake_at!
        foreign_issue, foreign_comments = make_issue_with_dispatch(50, "test-host-antigravity", FM_B1, when=TIME1)
        due_binding = json.dumps(
            {
                "endpoint": "test-host-antigravity",
                "session_id": "eng-50",
                "confirmed_version": "v1",
                "status": "等到点",
                "next_wake_at": "2026-11-30T08:00:00+08:00",
            },
            ensure_ascii=False,
        )
        foreign_comments.append(
            {
                "id": 960,
                "created_at": TIME1,
                "updated_at": TIME1,
                "body": f"工程师｜Antigravity｜`eng-50`\n【工程师 · 绑定】\n```agent-waker-binding\n{due_binding}\n```\n",
            }
        )
        hub.add_issue("example/alpha", foreign_issue, foreign_comments)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME2),
        ):
            watch.main(["--config", str(cfg_path)])

        # Must NOT accept the foreign dispatch or send a due notice!
        self.assertEqual(list((self.root / "antigravity").glob("notice-*.txt")), [])

    def test_former_first_mate_untracked_issue_with_same_bound_version_rejected_after_handover(self) -> None:
        """C5 (#1365 v2 exact sample): after handover, former FM dispatching a brand-new untracked issue with v1 binding + due is rejected."""
        cfg = make_two_project_config(self.root, alpha_fm_enabled=False, macs_fm_enabled=False)
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        backups_a = [
            (1, "test-host-claude", FM_A1, "claude_waiter"),
            (2, "test-host-antigravity", FM_A2, "antigravity_relay"),
            (3, "test-host-codex", FM_A3, "codex_queue"),
        ]
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1, backups=backups_a))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1))

        # Round 1: track already-bound issue #100 dispatched by FM_A1 while FM_A1 is on duty
        issue100, comments100 = make_issue_with_dispatch(100, "test-host-antigravity", FM_A1, when=TIME0)
        comments100.append(make_binding_comment(950, "test-host-antigravity", "eng-100", version="v1", when=TIME0))
        hub.add_issue("example/alpha", issue100, comments100)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            watch.main(["--config", str(cfg_path)])

        # Handover FM_A1 -> FM_A2; former FM_A1 mistakenly dispatches untracked issue #105 that already has v1 binding + past due!
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A2, backups=backups_a))
        issue105, comments105 = make_issue_with_dispatch(105, "test-host-antigravity", FM_A1, when=TIME1)
        due_binding = json.dumps(
            {
                "endpoint": "test-host-antigravity",
                "session_id": "eng-105",
                "confirmed_version": "v1",
                "status": "等到点",
                "next_wake_at": "2026-11-30T08:00:00+08:00",
            },
            ensure_ascii=False,
        )
        comments105.append(
            {
                "id": 970,
                "created_at": TIME1,
                "updated_at": TIME1,
                "body": f"工程师｜Antigravity｜`eng-105`\n【工程师 · 绑定】\n```agent-waker-binding\n{due_binding}\n```\n",
            }
        )
        hub.add_issue("example/alpha", issue105, comments105)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME2),
        ):
            watch.main(["--config", str(cfg_path)])

        # #100 stays tracked (no ROUTE_LEFT), and untracked #105 is rejected (0 notices sent)!
        self.assertEqual(list((self.root / "antigravity").glob("notice-*.txt")), [])
        state_a = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertIn("100", state_a["antigravity"]["baseline"]["issues"])
        self.assertNotIn("105", state_a["antigravity"]["baseline"]["issues"])

    def test_handover_preserves_bound_in_progress_issues(self) -> None:
        """M1 ① / R3.1 / R6.4: handover keeps bound in-progress issues without ROUTE_LEFT; blocks new dispatches from off-duty FM."""
        cfg = make_two_project_config(self.root, alpha_fm_enabled=False, macs_fm_enabled=False)
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        # Zero-backup duty table (harder case: FM_A1 is not in any backup table after handover!)
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1))

        # Bound in-progress issue #100 and already-tracked unbound issue #101 dispatched by FM_A1
        issue100, comments100 = make_issue_with_dispatch(100, "test-host-antigravity", FM_A1, when=TIME0)
        comments100.append(make_binding_comment(950, "test-host-antigravity", "eng-100", version="v1", when=TIME0))
        hub.add_issue("example/alpha", issue100, comments100)

        issue101, comments101 = make_issue_with_dispatch(101, "test-host-antigravity", FM_A1, when=TIME0)
        hub.add_issue("example/alpha", issue101, comments101)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            watch.main(["--config", str(cfg_path)])

        # Handover: FM_A1 -> FM_A2
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A2))
        # Off-duty FM_A1 writes a brand-new issue #102 (must be ignored!)
        issue102, comments102 = make_issue_with_dispatch(102, "test-host-antigravity", FM_A1, when=TIME1)
        hub.add_issue("example/alpha", issue102, comments102)
        # New on-duty FM_A2 writes a brand-new issue #103 (must notify!)
        issue103, comments103 = make_issue_with_dispatch(103, "test-host-antigravity", FM_A2, when=TIME1)
        hub.add_issue("example/alpha", issue103, comments103)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME1),
        ):
            watch.main(["--config", str(cfg_path)])

        [notice] = sorted((self.root / "antigravity").glob("notice-*.txt"))
        text = notice.read_text(encoding="utf-8")
        self.assertIn("[alpha] #103  ", text)
        self.assertNotIn("#102", text)
        self.assertNotIn(watch.ROUTE_LEFT, text)
        state_a = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        # Move notice to delivered and verify #100 and #101 remain tracked in baseline
        self.assertIn("100", state_a["antigravity"]["pending"]["snapshot"]["issues"])
        self.assertIn("101", state_a["antigravity"]["pending"]["snapshot"]["issues"])
        self.assertNotIn("102", state_a["antigravity"]["pending"]["snapshot"]["issues"])


class MultiProjectFirstMateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_project_a_handover_does_not_affect_project_b(self) -> None:
        """A17 / R2.1 / U8: switching project A's first mate does not disturb project B's first mate or notices."""
        cfg = make_two_project_config(self.root, alpha_root=True)
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        backups_a = [
            (1, "test-host-claude", FM_A1, "claude_waiter"),
            (2, "test-host-antigravity", FM_A2, "antigravity_relay"),
            (3, "test-host-codex", FM_A3, "codex_queue"),
        ]
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1, backups=backups_a))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1, delivery="claude_waiter"))
        issue_b, comments_b = make_issue_with_dispatch(5, "test-host-antigravity", FM_B1, when=TIME0)
        hub.add_issue("example/macs", issue_b, comments_b)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            watch.main(["--config", str(cfg_path)])

        # Switch project A to FM_A2 (Antigravity); add engineer comment on project B #5
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A2, backups=backups_a))
        hub.append_comment(
            "example/macs",
            5,
            {
                "id": 999,
                "created_at": TIME1,
                "updated_at": TIME1,
                "body": "工程师｜Antigravity｜`eng-5`\n【工程师 · #5 进展】完成",
            },
        )

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME1),
        ):
            watch.main(["--config", str(cfg_path)])

        # Only project A's new first mate gets an R7 on-duty notice
        [fm_a_notice] = sorted((self.root / "first-mate").glob("notice-*.txt"))
        fm_a_text = fm_a_notice.read_text(encoding="utf-8")
        self.assertIn("你已在岗，先读 #1339 最新的交接记录再处理", fm_a_text)
        self.assertIn(f"收件大副：{FM_A2}", fm_a_text)
        self.assertTrue((self.root / "first-mate" / "on-duty.txt").read_text(encoding="utf-8").startswith(FM_A2))

        # Project B's original first mate FM_B1 gets #5 comment (no on-duty notice)
        [fm_b_notice] = sorted((self.root / "macs" / "first-mate").glob("notice-*.txt"))
        fm_b_text = fm_b_notice.read_text(encoding="utf-8")
        self.assertIn("[macs] #5  ", fm_b_text)
        self.assertNotIn("你已在岗", fm_b_text)
        self.assertIn(f"收件大副：{FM_B1}", fm_b_text)
        self.assertTrue((self.root / "macs" / "first-mate" / "on-duty.txt").read_text(encoding="utf-8").startswith(FM_B1))

    def test_arbitrary_backup_counts_and_three_row_order_validation(self) -> None:
        """R2.2 / A18 / M1 ② / #1361 #7: projects mode allows 0, 1, 2, or ordered 3 backups; rejects placeholders & wrong 3-row order."""
        cfg = make_two_project_config(self.root)
        watch.configure(cfg)
        watch.apply_project_context(watch.PROJECTS[0])

        # 0 backups (no heading or empty section)
        self.assertEqual(watch.backup_first_mates(make_duty_body(FM_A1)), [])
        self.assertEqual(watch.backup_first_mates(make_duty_body(FM_A1, empty_backup_section=True)), [])

        # 1 backup row
        one = watch.backup_first_mates(
            make_duty_body(FM_A1, backups=[(1, "test-host-claude", FM_A1, "claude_waiter")])
        )
        self.assertEqual([e["session_id"] for e in one], [FM_A1])

        # 2 backup rows sorted by rank
        two = watch.backup_first_mates(
            make_duty_body(
                FM_A1,
                backups=[
                    (2, "test-host-codex", FM_A3, "codex_queue"),
                    (1, "test-host-claude", FM_A1, "claude_waiter"),
                ],
            )
        )
        self.assertEqual([e["delivery"] for e in two], ["claude_waiter", "codex_queue"])

        # 3 backup rows: valid order passes, wrong order raises ValueError
        three_ok = watch.backup_first_mates(
            make_duty_body(
                FM_A1,
                backups=[
                    (1, "test-host-claude", FM_A1, "claude_waiter"),
                    (2, "test-host-antigravity", FM_A2, "antigravity_relay"),
                    (3, "test-host-codex", FM_A3, "codex_queue"),
                ],
            )
        )
        self.assertEqual(len(three_ok), 3)

        three_bad_order = make_duty_body(
            FM_A1,
            backups=[
                (1, "test-host-antigravity", FM_A2, "antigravity_relay"),
                (2, "test-host-claude", FM_A1, "claude_waiter"),
                (3, "test-host-codex", FM_A3, "codex_queue"),
            ],
        )
        with self.assertRaises(ValueError):
            watch.backup_first_mates(three_bad_order)

        # Placeholder row or duplicate delivery still rejected
        with self.assertRaises(ValueError):
            watch.backup_first_mates(
                make_duty_body(
                    FM_A1,
                    backups=[
                        (1, "test-host-claude", FM_A1, "claude_waiter"),
                        (2, "test-host-codex", "<pending>", "codex_queue"),
                    ],
                )
            )
        with self.assertRaises(ValueError):
            watch.backup_first_mates(
                make_duty_body(
                    FM_A1,
                    backups=[
                        (1, "test-host-claude", FM_A1, "claude_waiter"),
                        (2, "test-host-claude-2", FM_B1, "claude_waiter"),
                    ],
                )
            )

        # Cross-project dispatcher session ID guard: project A rejects project B's dispatcher session ID
        self.assertIn(DISP_B_AGY, watch._dispatcher_session_ids())
        self.assertIn(DISP_A_AGY, watch._dispatcher_session_ids())

    def test_zero_backup_on_duty_delivery_and_u8a_handover_no_drop(self) -> None:
        """U8a / M1 ② / #1360 F2: 0-backup project with 投递方式 in ## 当前在岗大副 delivers U8a takeover notice without dropping comments."""
        cfg = make_two_project_config(self.root, alpha_fm_enabled=False, macs_fm_enabled=True)
        cfg_path = write_config(self.root / "config.json", cfg)
        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1))
        hub.set_duty("example/macs", 1, make_duty_body(FM_B1, delivery="claude_waiter"))
        issue_b, comments_b = make_issue_with_dispatch(7, "test-host-antigravity", FM_B1, when=TIME0)
        hub.add_issue("example/macs", issue_b, comments_b)

        # Baseline with FM_B1
        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            watch.main(["--config", str(cfg_path)])

        # U8a: FM_B1 died; owner opens brand-new Codex session FM_B2 and writes it into ## 当前在岗大副 with codex_queue
        # (NO ## 备用大副 table and NO manual session.txt edit!) while a new comment arrives on #7.
        hub.set_duty("example/macs", 1, make_duty_body(FM_B2, software="Codex", delivery="codex_queue"))
        hub.append_comment(
            "example/macs",
            7,
            {
                "id": 888,
                "created_at": TIME1,
                "updated_at": TIME1,
                "body": "工程师｜Antigravity｜`eng-7`\n【工程师 · #7 交付】请验收",
            },
        )
        queued: list[tuple[str, str]] = []

        def fake_enqueue(msg: str, tid: str) -> str:
            queued.append((msg, tid))
            return CODEX_RECEIPT

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "enqueue_thread", side_effect=fake_enqueue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME1),
        ):
            watch.main(["--config", str(cfg_path)])

        self.assertEqual(len(queued), 1)
        msg, tid = queued[0]
        self.assertEqual(tid, FM_B2)
        self.assertIn("你已在岗，先读 #1 最新的交接记录再处理", msg)
        self.assertIn("[macs] #7  ", msg)
        self.assertTrue((self.root / "macs" / "first-mate" / "on-duty.txt").read_text(encoding="utf-8").startswith(FM_B2))

        # Next poll must not repeat the on-duty notice
        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "enqueue_thread", side_effect=fake_enqueue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME2),
        ):
            watch.main(["--config", str(cfg_path)])
        self.assertEqual(len(queued), 1)

        # Invalid 投递方式 in ## 当前在岗大副 raises ValueError
        with self.assertRaises(ValueError):
            watch.on_duty_delivery(make_duty_body(FM_B2, delivery="invalid_channel"))


class RealSampleAndCompatTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_legacy_config_byte_identical_output_and_state_keys(self) -> None:
        """First Mate Note #1 / R6.4 / I3: legacy single-project config yields byte-identical notices, log tags & state keys."""
        legacy_cfg = {
            "repository": "example/alpha",
            "duty_issue": 1339,
            "managed_label": "新轨",
            "data_dir": str(self.root),
            "host_name": "test-host",
            "first_mate": {"enabled": True},
            "routes": {
                "antigravity": {
                    "enabled": True,
                    "endpoint": "test-host-antigravity",
                    "delivery": "antigravity_relay",
                    "session_id": DISP_A_AGY,
                }
            },
        }
        cfg_path = write_config(self.root / "config.json", legacy_cfg)
        fm_inbox = self.root / "first-mate"
        fm_inbox.mkdir(parents=True)
        (fm_inbox / "session.txt").write_text(FM_A1, encoding="utf-8")

        hub = FakeMultiRepoHub()
        hub.set_duty("example/alpha", 1339, make_duty_body(FM_A1))

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME0),
        ):
            watch.main(["--config", str(cfg_path)])

        issue, comments = make_issue_with_dispatch(1364, "test-host-antigravity", FM_A1, when=TIME1)
        comments.append(
            {
                "id": 999,
                "created_at": TIME1,
                "updated_at": TIME1,
                "body": "工程师｜Antigravity｜`eng-1364`\n【工程师 · #1364 交付】已交",
            }
        )
        hub.add_issue("example/alpha", issue, comments)

        with (
            patch.object(watch, "github_pages", side_effect=hub.pages),
            patch.object(watch, "github_issue", side_effect=hub.get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "utc_now", return_value=TIME1),
        ):
            watch.main(["--config", str(cfg_path)])

        [mgr_notice] = sorted((self.root / "antigravity").glob("notice-*.txt"))
        [fm_notice] = sorted((self.root / "first-mate").glob("notice-*.txt"))
        mgr_text = mgr_notice.read_text(encoding="utf-8")
        fm_text = fm_notice.read_text(encoding="utf-8")

        self.assertTrue(mgr_text.startswith("GitHub 有更新（本机只读监听，批次 "))
        self.assertIn("\n#1364  ", mgr_text)
        self.assertNotIn("项目 ", mgr_text)
        self.assertTrue(fm_text.startswith("GitHub 有更新（本机只读监听，批次 "))
        self.assertIn("\n#1364  ", fm_text)
        self.assertNotIn("项目 ", fm_text)

        state = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(state.keys()), ["antigravity", "first_mate"])

        log_text = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIn("BASELINE [antigravity]", log_text)
        self.assertIn("WRITTEN [antigravity]", log_text)
        self.assertIn("WRITTEN [first_mate]", log_text)

        # Legacy config rejects --project flag
        with self.assertRaises(SystemExit) as ctx:
            watch.main(["--config", str(cfg_path), "--project", "alpha", "--resolve-sent", "antigravity", "x"])
        self.assertNotEqual(ctx.exception.code, 0)

    def test_legacy_config_matches_baseline_when_duty_unavailable_and_fm_disabled(self) -> None:
        """C1 / R6.4 / A20: legacy config (first_mate.enabled=False, duty read broken) matches baseline before identically."""
        def run_legacy_scenario(mod, work_dir: Path) -> tuple[str, dict]:
            legacy_cfg = {
                "repository": "example/alpha",
                "duty_issue": 1339,
                "managed_label": "新轨",
                "data_dir": str(work_dir),
                "host_name": "test-host",
                "first_mate": {"enabled": False},
                "routes": {
                    "antigravity": {
                        "enabled": True,
                        "endpoint": "test-host-antigravity",
                        "delivery": "antigravity_relay",
                        "session_id": DISP_A_AGY,
                    }
                },
            }
            cfg_path = write_config(work_dir / "config.json", legacy_cfg)
            hub = FakeMultiRepoHub()
            hub.failing_duty_repos.add("repos/example/alpha")

            def broken_issue(_num: str) -> dict:
                raise RuntimeError("duty issue body unreadable")

            with (
                patch.object(mod, "github_pages", side_effect=hub.pages),
                patch.object(mod, "github_issue", side_effect=broken_issue),
                patch.object(mod, "post_escalations"),
                patch.object(mod, "antigravity_watch"),
                patch.object(mod, "utc_now", return_value=TIME0),
            ):
                mod.main(["--config", str(cfg_path)])

            issue, comments = make_issue_with_dispatch(1364, "test-host-antigravity", FM_A1, when=TIME1)
            hub.add_issue("example/alpha", issue, comments)
            with (
                patch.object(mod, "github_pages", side_effect=hub.pages),
                patch.object(mod, "github_issue", side_effect=broken_issue),
                patch.object(mod, "post_escalations"),
                patch.object(mod, "antigravity_watch"),
                patch.object(mod, "utc_now", return_value=TIME1),
            ):
                mod.main(["--config", str(cfg_path)])

            [notice] = sorted((work_dir / "antigravity").glob("notice-*.txt"))
            state = json.loads((work_dir / "state.json").read_text(encoding="utf-8"))
            return _normalize_batch_ids(notice.read_text(encoding="utf-8")), state

        cand_dir = self.root / "candidate"
        cand_dir.mkdir()
        cand_notice, cand_state = run_legacy_scenario(watch, cand_dir)
        self.assertIn("#1364  ", cand_notice)
        self.assertNotIn("known_first_mates", cand_state["antigravity"]["baseline"])
        self.assertNotIn("dispatch_comment", cand_state["antigravity"]["pending"]["snapshot"]["issues"]["1364"])

        fixture_path = Path(__file__).resolve().parent / "fixtures" / "legacy_c1_duty_unavailable_before.json"
        self.assertTrue(fixture_path.is_file(), f"missing baseline fixture: {fixture_path}")
        expected_base = json.loads(fixture_path.read_text(encoding="utf-8"))
        self.assertEqual(expected_base["source_commit"], BASELINE_COMMIT)
        self.assertEqual(cand_notice, expected_base["notice"])
        self.assertEqual(cand_state["antigravity"]["baseline"], expected_base["antigravity_baseline"])
        self.assertEqual(
            cand_state["antigravity"]["pending"]["snapshot"],
            expected_base["antigravity_pending_snapshot"],
        )

        baseline_mod = _load_baseline_watch(self.root)
        if baseline_mod is not None:
            base_dir = self.root / "baseline"
            base_dir.mkdir()
            base_notice, base_state = run_legacy_scenario(baseline_mod, base_dir)
            self.assertEqual(cand_notice, base_notice)
            self.assertEqual(cand_state["antigravity"]["baseline"], base_state["antigravity"]["baseline"])
            self.assertEqual(
                cand_state["antigravity"]["pending"]["snapshot"],
                base_state["antigravity"]["pending"]["snapshot"],
            )

        # Also verify legacy mode does NOT enable the new ## 当前在岗大副 投递方式 column without ## 备用大副
        legacy_fm_dir = self.root / "legacy_fm"
        legacy_fm_dir.mkdir()
        legacy_fm_cfg = {
            "repository": "example/alpha",
            "duty_issue": 1339,
            "managed_label": "新轨",
            "data_dir": str(legacy_fm_dir),
            "host_name": "test-host",
            "first_mate": {"enabled": True},
            "routes": {},
        }
        watch.configure(legacy_fm_cfg)
        snap = watch.collect_first_mate(
            pages=lambda _url: [],
            get_issue=lambda _num: {"body": make_duty_body(FM_A1, delivery="codex_queue")},
        )
        self.assertNotIn("on_duty_delivery", snap)

    def test_legacy_duplicate_delivery_row_rejected_like_baseline(self) -> None:
        """C1 (#1365 v2 exact sample): legacy config with extra duplicate-delivery row in ## 备用大副 exits 1 without writing state, matching baseline before."""
        dup_duty = make_duty_body(
            FM_A1,
            backups=[
                (1, "test-host-claude", FM_A1, "claude_waiter"),
                (2, "test-host-antigravity", FM_A2, "antigravity_relay"),
                (3, "test-host-codex", FM_A3, "codex_queue"),
                (4, "test-host-claude-extra", FM_C1, "claude_waiter"),
            ],
        )

        def run_dup(mod, work_dir: Path) -> tuple[int, bool]:
            legacy_cfg = {
                "repository": "example/alpha",
                "duty_issue": 1339,
                "managed_label": "新轨",
                "data_dir": str(work_dir),
                "host_name": "test-host",
                "first_mate": {"enabled": True},
                "routes": {},
            }
            cfg_path = write_config(work_dir / "config.json", legacy_cfg)
            exit_code = 0
            try:
                with (
                    patch.object(mod, "github_pages", return_value=[]),
                    patch.object(mod, "github_issue", return_value={"number": 1339, "body": dup_duty}),
                    patch.object(mod, "post_escalations"),
                    patch.object(mod, "claude_watchdog"),
                    patch.object(mod, "antigravity_watch"),
                    patch.object(mod, "utc_now", return_value=TIME0),
                ):
                    mod.main(["--config", str(cfg_path)])
            except SystemExit as exc:
                exit_code = exc.code if isinstance(exc.code, int) else 1
            return exit_code, (work_dir / "state.json").exists()

        cand_dir = self.root / "cand_dup"
        cand_dir.mkdir()
        cand_code, cand_has_state = run_dup(watch, cand_dir)
        self.assertEqual(cand_code, 1)
        self.assertFalse(cand_has_state)

        baseline_mod = _load_baseline_watch(self.root)
        if baseline_mod is not None:
            base_dir = self.root / "base_dup"
            base_dir.mkdir()
            base_code, base_has_state = run_dup(baseline_mod, base_dir)
            self.assertEqual(cand_code, base_code)
            self.assertEqual(cand_has_state, base_has_state)

    def test_synthetic_dispatch_and_binding_samples_parse_unchanged(self) -> None:
        """A20 / I4: synthetic pointer, dispatch, and binding samples across all 5 statuses parse identically."""
        pointer_body = (
            "大副｜Claude｜`local_11111111-1111-1111-1111-111111111111`\n"
            "> 唯一当前派单：[v1](https://example.invalid/issues/42#issuecomment-901)\n\n"
            "```agent-waker-pointer\n"
            "{\"version\":\"v1\",\"comment_id\":901}\n"
            "```\n"
        )
        dispatch_body = (
            "大副｜Claude｜`local_11111111-1111-1111-1111-111111111111`\n"
            "【大副 · #42 派开发任务 v1：#41 示例功能】\n\n"
            "```agent-waker-dispatch\n"
            "{\"version\":\"v1\",\"endpoint\":\"example-win-antigravity\","
            "\"first_mate_session_id\":\"local_11111111-1111-1111-1111-111111111111\"}\n"
            "```\n"
        )
        self.assertEqual(watch.first_json(watch.POINTER, pointer_body), {"version": "v1", "comment_id": 901})
        self.assertEqual(
            watch.first_json(watch.DISPATCH, dispatch_body),
            {
                "version": "v1",
                "endpoint": "example-win-antigravity",
                "first_mate_session_id": "local_11111111-1111-1111-1111-111111111111",
            },
        )

        own = re.compile(r"^大副｜[^｜]*｜\s*`?local_11111111-1111-1111-1111-111111111111(?![A-Za-z0-9_-])")
        for status in ("进行中", "等大副", "等负责人", "等到点", "已交付"):
            extra = ',"next_wake_at":"2026-11-30T10:00:00+08:00"' if status == "等到点" else ""
            binding_comment = {
                "id": 902,
                "created_at": TIME0,
                "updated_at": TIME1,
                "body": (
                    "工程师｜Antigravity｜`22222222-2222-2222-2222-222222222222`\n"
                    f"【工程师 · #42 绑定：{status}】\n\n"
                    "```agent-waker-binding\n"
                    '{"endpoint":"example-win-antigravity","session_id":"22222222-2222-2222-2222-222222222222",'
                    f'"confirmed_version":"v1","status":"{status}"{extra}}}\n'
                    "```\n"
                ),
            }
            binding, at, cid = watch._latest_binding_comment([binding_comment], "example-win-antigravity")
            self.assertIsNotNone(binding)
            self.assertEqual(binding["status"], status)
            self.assertEqual(at, TIME1)
            self.assertEqual(cid, "902")
            entry = watch.first_mate_entry(binding_comment, own, True, "example-win-antigravity")
            self.assertEqual(entry[2], status)
            if status == "进行中":
                self.assertEqual(
                    watch.running_session([binding_comment], "example-win-antigravity"),
                    "22222222-2222-2222-2222-222222222222",
                )
            else:
                self.assertIsNone(watch.running_session([binding_comment], "example-win-antigravity"))
            if status == "已交付":
                self.assertEqual(
                    watch.delivered_binding_at([binding_comment], "example-win-antigravity", "42", "v1"),
                    TIME1,
                )


if __name__ == "__main__":
    unittest.main()
