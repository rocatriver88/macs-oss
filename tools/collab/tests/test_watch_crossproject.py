"""TDD tests for #1359 S1b (#1363 / #1368): M1 ③④, M11 missed-check-query.sh, _relay_pid_inbox, and legacy baselines."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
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

BASELINE_PRE_S1 = "before"
BASELINE_POST_S1 = "after"

TIME0 = "2026-11-30T01:00:00Z"
TIME1 = "2026-11-30T01:05:00Z"
TIME2 = "2026-11-30T01:10:00Z"
TIME3 = "2026-11-30T01:25:00Z"
TIME_DELIVERED = "2026-11-30T01:02:00Z"

FM_A1 = "local_aaaaaaaa-1111-1111-1111-111111111111"
FM_A2 = "aaaaaaaa-2222-2222-2222-222222222222"
FM_B1 = "local_bbbbbbbb-1111-1111-1111-111111111111"
FM_B2 = "local_bbbbbbbb-2222-2222-2222-222222222222"
DISP_A_AGY = "11111111-aaaa-4aaa-8aaa-111111111111"


def _find_bash() -> str | None:
    if os.name == "nt":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if git_bash.is_file():
            return str(git_bash)
    return shutil.which("bash")


def _is_full_git_checkout() -> bool | None:
    """Return True if REPO_ROOT is a readable non-shallow git checkout, False if shallow, None if git unavailable."""
    try:
        res = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--is-shallow-repository"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout.strip().lower() == "false"


def _load_watch_at(tmp_dir: Path, commit_prefix: str):
    """Load tools/collab/watch.py from a historical git commit when present (None in shallow clones)."""
    try:
        res = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "show", f"{commit_prefix}:tools/collab/watch.py"],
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
    mod_name = f"_baseline_watch_{commit_prefix[:8]}"
    script = tmp_dir / f"{mod_name}.py"
    script.write_text(res.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(mod_name, script)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_duty_body(
    on_duty: str | None,
    *,
    delivery: str | None = None,
    backups: list[tuple[int, str, str, str]] | None = None,
    include_heading: bool = True,
    extra_on_duty_rows: list[str] | None = None,
) -> str:
    lines: list[str] = []
    if include_heading:
        lines.append("## 当前在岗大副")
        if delivery is not None:
            lines.append("| 会话 ID | 软件 | 电脑 | 投递方式 | 上岗时间 |")
            lines.append("|---|---|---|---|---|")
            if on_duty is not None:
                lines.append(f"| `{on_duty}` | Claude 桌面应用 | test-host | `{delivery}` | 2026-11-30 |")
        else:
            lines.append("| 会话 ID | 软件 | 电脑 | 上岗时间 |")
            lines.append("|---|---|---|---|")
            if on_duty is not None:
                lines.append(f"| `{on_duty}` | Claude 桌面应用 | test-host | 2026-11-30 |")
        for extra in extra_on_duty_rows or ():
            lines.append(extra)
    if backups is not None:
        lines.extend([
            "",
            "## 备用大副",
            "| 顺位 | 执行端 | 会话 ID | 投递方式 | 说明 |",
            "|---|---|---|---|---|",
        ])
        for rank, endpoint, sid, deliv in backups:
            lines.append(f"| {rank} | `{endpoint}` | `{sid}` | `{deliv}` | 顺位 {rank} |")
    return "\n".join(lines) + "\n"


def make_managed_issue(number: int, endpoint: str, fm_sid: str, dispatch_cid: int = 900) -> tuple[dict, list[dict]]:
    issue_body = (
        "```agent-waker-pointer\n"
        + json.dumps({"comment_id": dispatch_cid, "state": "进行中"}, ensure_ascii=False)
        + "\n```\n"
    )
    issue = {
        "number": number,
        "state": "open",
        "labels": [{"name": "新轨"}],
        "body": issue_body,
        "updated_at": TIME0,
    }
    dispatch_comment = {
        "id": dispatch_cid,
        "created_at": TIME0,
        "updated_at": TIME0,
        "body": (
            f"大副｜Claude 桌面应用｜`{fm_sid}`\n"
            f"【大副 · #{number} 派单】\n\n"
            "```agent-waker-dispatch\n"
            + json.dumps(
                {
                    "version": "v1",
                    "endpoint": endpoint,
                    "first_mate_session_id": fm_sid,
                    "task": "test",
                },
                ensure_ascii=False,
            )
            + "\n```\n"
        ),
    }
    binding_comment = {
        "id": dispatch_cid + 1,
        "created_at": TIME0,
        "updated_at": TIME0,
        "body": (
            f"工程师｜Antigravity｜`eng-session-1`\n"
            f"【工程师 · #{number} 绑定】\n\n"
            "```agent-waker-binding\n"
            + json.dumps(
                {
                    "endpoint": endpoint,
                    "role": "engineer",
                    "software": "Antigravity",
                    "session_id": "eng-session-1",
                    "confirmed_version": "v1",
                    "status": "进行中",
                },
                ensure_ascii=False,
            )
            + "\n```\n"
        ),
    }
    return issue, [dispatch_comment, binding_comment]


def make_multiproject_cfg(root: Path) -> dict:
    return {
        "data_dir": str(root),
        "host_name": "test-host",
        "projects": [
            {
                "name": "alpha",
                "repository": "example/repo-alpha",
                "duty_issue": 10,
                "managed_label": "新轨",
                "first_mate": {"enabled": True},
                "routes": {
                    "antigravity": {
                        "endpoint": "test-host-antigravity",
                        "delivery": "antigravity_relay",
                        "session_id": DISP_A_AGY,
                    }
                },
            },
            {
                "name": "beta",
                "repository": "example/repo-beta",
                "duty_issue": 20,
                "managed_label": "新轨",
                "first_mate": {"enabled": True},
                "routes": {
                    "antigravity": {
                        "endpoint": "test-host-antigravity",
                        "delivery": "antigravity_relay",
                        "session_id": "22222222-bbbb-4bbb-8bbb-222222222222",
                    }
                },
            },
        ],
    }


def make_legacy_cfg(root: Path) -> dict:
    return {
        "data_dir": str(root),
        "host_name": "test-host",
        "repository": "example/repo-alpha",
        "duty_issue": 10,
        "managed_label": "新轨",
        "first_mate": {"enabled": True},
        "routes": {
            "antigravity": {
                "endpoint": "test-host-antigravity",
                "delivery": "antigravity_relay",
                "session_id": DISP_A_AGY,
            }
        },
    }


class ForeignFirstMateRecognitionTest(unittest.TestCase):
    """M1 ③ (A13 / R5.4 / U6a): foreign first-mate comments wake own first mate and stay silent for dispatcher."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_foreign_first_mate_wakes_own_first_mate_and_not_dispatcher_in_projects_mode(self):
        watch.configure(make_multiproject_cfg(self.root), base_dir=self.root)
        watch.apply_project_context(watch.PROJECTS[0])

        duty_body = make_duty_body(
            FM_A1,
            backups=[(1, "test-host-claude", FM_A1, "claude_waiter"), (2, "test-host-agy", FM_A2, "antigravity_relay")],
        )
        issue, base_comments = make_managed_issue(200, "test-host-antigravity", FM_A1)
        delivered_binding = {
            "id": 902,
            "created_at": TIME_DELIVERED,
            "updated_at": TIME_DELIVERED,
            "body": (
                "工程师｜Antigravity｜`eng-session-1`\n"
                "【工程师 · #200 绑定】\n\n"
                "```agent-waker-binding\n"
                + json.dumps(
                    {
                        "endpoint": "test-host-antigravity",
                        "role": "engineer",
                        "software": "Antigravity",
                        "session_id": "eng-session-1",
                        "confirmed_version": "v1",
                        "status": "已交付",
                    },
                    ensure_ascii=False,
                )
                + "\n```\n"
            ),
        }
        duty_comments: list[dict] = []
        issue_comments = list(base_comments) + [delivered_binding]

        def pages(endpoint):
            if endpoint.startswith("repos/example/repo-alpha/issues?state=open"):
                return [issue]
            if endpoint.startswith("repos/example/repo-alpha/issues/200/comments"):
                return list(issue_comments)
            if endpoint.startswith("repos/example/repo-alpha/issues/10/comments"):
                return list(duty_comments)
            return []

        get_issue = lambda num: {"number": int(num), "body": duty_body}

        # Baseline snapshots before foreign comment arrives
        fm_before = watch.collect_first_mate(pages=pages, get_issue=get_issue)
        mgr_before = watch.collect_managers(pages=pages, now=TIME0, get_issue=get_issue)["antigravity"]

        # Foreign project B first mate posts close receipt, reject notice, defer-close, and duty directive
        foreign_receipt = {
            "id": 910,
            "created_at": TIME1,
            "updated_at": TIME1,
            "body": f"大副｜Claude 桌面应用｜`{FM_B1}`\n【大副 · 跨项目回执】项目 beta 已收单\n",
        }
        foreign_reject = {
            "id": 911,
            "created_at": TIME1,
            "updated_at": TIME1,
            "body": f"大副｜Claude 桌面应用｜`{FM_B1}`\n【大副 · 跨项目退回 #200】非本项目范围\n",
        }
        foreign_defer = {
            "id": 912,
            "created_at": TIME1,
            "updated_at": TIME1,
            "body": f"大副｜Claude 桌面应用｜`{FM_B1}`\n【大副 · #200 暂不关单：外部测试】\n",
        }
        foreign_duty_call = {
            "id": 913,
            "created_at": TIME1,
            "updated_at": TIME1,
            "body": f"大副｜Claude 桌面应用｜`{FM_B1}`\n【大副 · 致 test-host-antigravity】\n外项目冒充点名\n",
        }
        issue_comments.extend([foreign_receipt, foreign_reject, foreign_defer])
        duty_comments.append(foreign_duty_call)

        fm_after = watch.collect_first_mate(pages=pages, get_issue=get_issue)
        fm_changed = watch.first_mate_changes(fm_before, fm_after)
        self.assertIn("200", fm_changed, "foreign first-mate comment must wake own on-duty first mate")
        self.assertIn("新评论", fm_changed["200"])
        self.assertFalse(fm_after["issues"]["200"]["comments"]["910"][1], "foreign first-mate entry must have quiet=False")
        self.assertEqual(
            fm_after["issues"]["200"].get("delivered_at"),
            TIME_DELIVERED,
            "foreign first-mate 暂不关单 must not suppress delivered_at",
        )

        mgr_after = watch.collect_managers(pages=pages, now=TIME1, previous={"antigravity": mgr_before}, get_issue=get_issue)["antigravity"]
        self.assertNotIn("910", mgr_after["issues"]["200"]["replies"])
        self.assertNotIn("911", mgr_after["issues"]["200"]["replies"])
        self.assertNotIn("910", mgr_after["issues"]["200"]["others"])
        self.assertNotIn("911", mgr_after["issues"]["200"]["others"])
        self.assertIsNone(mgr_after["duty_comments"]["913"])
        mgr_changed = watch.manager_changes(mgr_before, mgr_after)
        self.assertEqual(mgr_changed, {}, f"foreign first-mate comments must not notify dispatcher: {mgr_changed}")

        # Now own backup FM_A2 replies, defers close, and sends a duty directive -> all recognized!
        own_reply = {
            "id": 920,
            "created_at": TIME2,
            "updated_at": TIME2,
            "body": f"大副｜Antigravity｜`{FM_A2}`\n【大副 · #200 暂不关单：等联调】\n",
        }
        own_duty_call = {
            "id": 921,
            "created_at": TIME2,
            "updated_at": TIME2,
            "body": f"大副｜Antigravity｜`{FM_A2}`\n【大副 · 致 test-host-antigravity】\n本项目点名\n",
        }
        issue_comments.append(own_reply)
        duty_comments.append(own_duty_call)

        fm_after2 = watch.collect_first_mate(pages=pages, get_issue=get_issue)
        self.assertTrue(fm_after2["issues"]["200"]["comments"]["920"][1], "own backup comment on managed issue stays quiet")
        self.assertNotIn("delivered_at", fm_after2["issues"]["200"], "own first-mate 暂不关单 clears delivered_at")

        mgr_after2 = watch.collect_managers(pages=pages, now=TIME2, previous={"antigravity": mgr_after}, get_issue=get_issue)["antigravity"]
        self.assertIn("920", mgr_after2["issues"]["200"]["replies"])
        self.assertIsNotNone(mgr_after2["duty_comments"]["921"])
        mgr_changed2 = watch.manager_changes(mgr_after, mgr_after2)
        self.assertIn("200", mgr_changed2)
        self.assertIn("10", mgr_changed2)

    def test_legacy_mode_m1_3_behavior_unchanged(self):
        watch.configure(make_legacy_cfg(self.root), base_dir=self.root)
        duty_body = make_duty_body(
            FM_A1,
            backups=[
                (1, "test-host-claude", FM_A1, "claude_waiter"),
                (2, "test-host-agy", FM_A2, "antigravity_relay"),
                (3, "test-host-codex", "aaaaaaaa-3333-3333-3333-333333333333", "codex_queue"),
            ],
        )
        issue, comments = make_managed_issue(200, "test-host-antigravity", FM_A1)
        old_fm_comment = {
            "id": 910,
            "created_at": TIME1,
            "updated_at": TIME1,
            "body": f"大副｜Claude 桌面应用｜`{FM_B1}`\n【大副 · 审阅意见】旧模式兼容\n",
        }
        comments_all = list(comments) + [old_fm_comment]

        def pages(endpoint):
            if endpoint.startswith("repos/example/repo-alpha/issues?state=open"):
                return [issue]
            if endpoint.startswith("repos/example/repo-alpha/issues/200/comments"):
                return list(comments_all)
            return []

        fm_snap = watch.collect_first_mate(pages=pages, get_issue=lambda _n: {"body": duty_body})
        self.assertTrue(fm_snap["issues"]["200"]["comments"]["910"][1], "legacy mode keeps 大副｜ quiet on managed issue")

        mgr_snap = watch.collect_managers(pages=pages, now=TIME1)["antigravity"]
        self.assertIn("910", mgr_snap["issues"]["200"]["replies"], "legacy mode keeps 【大副 in replies")


class NoOnDutyFirstMateTest(unittest.TestCase):
    """M1 ④ (A14 / R5.5 / U6b): empty on-duty first mate preserves baseline, escalates once, delivers on takeover."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_no_on_duty_preserves_baseline_escalates_once_and_delivers_on_takeover(self):
        watch.configure(make_multiproject_cfg(self.root), base_dir=self.root)
        watch.apply_project_context(watch.PROJECTS[1])  # beta, duty_issue = 20
        state_path = watch.PROJECT_DIR / "state.json"

        # Seed established baseline + stale antigravity-session.txt
        watch.FIRST_MATE_INBOX.mkdir(parents=True, exist_ok=True)
        agy_marker = watch.FIRST_MATE_INBOX / "antigravity-session.txt"
        agy_marker.write_text(FM_B1 + "\n", encoding="utf-8")

        initial_duty_comments = [
            {"id": 100, "created_at": TIME0, "updated_at": TIME0, "body": "负责人说明：初始值班单\n"},
        ]
        duty_body_box = [make_duty_body(FM_B1, delivery="claude_waiter")]

        def pages(endpoint):
            if endpoint.startswith("repos/example/repo-beta/issues?state=open"):
                return []
            if endpoint.startswith("repos/example/repo-beta/issues/20/comments"):
                return list(initial_duty_comments)
            return []

        get_issue = lambda _n: {"number": 20, "body": duty_body_box[0]}

        # Round 0: establish baseline while FM_B1 is on duty
        with (
            patch.object(watch, "github_pages", side_effect=pages),
            patch.object(watch, "github_issue", side_effect=get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            watch.tick(state_path)
        baseline_before = json.loads(state_path.read_text(encoding="utf-8"))["first_mate"]["baseline"]
        self.assertIn("100", baseline_before["issues"]["20"]["comments"])

        # Now beta has NO valid on-duty first mate (placeholder 待登记) and alpha's first mate sends a request!
        duty_body_box[0] = make_duty_body("待登记")
        cross_req = {
            "id": 101,
            "created_at": TIME1,
            "updated_at": TIME1,
            "body": f"大副｜Claude 桌面应用｜`{FM_A1}`\n【大副 · 跨项目协作请求】请项目 beta 配合处理\n",
        }
        initial_duty_comments.append(cross_req)
        agy_marker.write_text(FM_B1 + "\n", encoding="utf-8")

        posted_bodies: list[str] = []

        def fake_post_escalations():
            for md in sorted(watch.ESCALATE_DIR.glob("*.md")):
                posted_bodies.append(md.read_text(encoding="utf-8"))
                md.unlink()

        # Round 1: no on-duty -> do NOT advance baseline, revoke agy marker, escalate once
        with (
            patch.object(watch, "github_pages", side_effect=pages),
            patch.object(watch, "github_issue", side_effect=get_issue),
            patch.object(watch, "post_escalations", side_effect=fake_post_escalations),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            watch.tick(state_path)

        state_after_r1 = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(
            state_after_r1["first_mate"]["baseline"],
            baseline_before,
            "baseline MUST NOT advance when no valid on-duty first mate exists",
        )
        self.assertFalse(agy_marker.exists(), "stale antigravity-session.txt must be revoked when on_duty is None")
        self.assertEqual(len(posted_bodies), 1, f"expected 1 escalation comment, got {len(posted_bodies)}")
        self.assertTrue(posted_bodies[0].startswith("存活检查｜"))
        self.assertIn("beta", posted_bodies[0])
        self.assertIn("101", posted_bodies[0])
        self.assertIn("未推进基线", posted_bodies[0])

        # Round 2: watcher's own escalation comment now appears on #20 -> MUST NOT re-escalate or self-loop
        initial_duty_comments.append(
            {"id": 102, "created_at": TIME2, "updated_at": TIME2, "body": posted_bodies[0]}
        )
        with (
            patch.object(watch, "github_pages", side_effect=pages),
            patch.object(watch, "github_issue", side_effect=get_issue),
            patch.object(watch, "post_escalations", side_effect=fake_post_escalations),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            watch.tick(state_path)

        self.assertEqual(len(posted_bodies), 1, "must not escalate twice or self-loop on 存活检查｜ comment")
        self.assertEqual(
            json.loads(state_path.read_text(encoding="utf-8"))["first_mate"]["baseline"],
            baseline_before,
        )

        # Round 3: Owner registers new on-duty first mate FM_B2 -> preserved request #101 is delivered!
        duty_body_box[0] = make_duty_body(FM_B2, delivery="claude_waiter")
        with (
            patch.object(watch, "github_pages", side_effect=pages),
            patch.object(watch, "github_issue", side_effect=get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            watch.tick(state_path)

        notices = sorted(watch.FIRST_MATE_INBOX.glob("notice-*.txt"))
        self.assertEqual(len(notices), 1, "new on-duty first mate must receive preserved request notice")
        notice_text = notices[0].read_text(encoding="utf-8")
        self.assertIn(f"收件大副：{FM_B2}", notice_text)
        self.assertIn("[beta] #20", notice_text)
        # D2: structured change assertion (not merely matching footer text)
        state_after_r3 = json.loads(state_path.read_text(encoding="utf-8"))
        changes_r3 = (state_after_r3["first_mate"].get("pending") or {}).get("changes") or {}
        self.assertIn("20", changes_r3)
        self.assertIn("新评论", changes_r3["20"])

    def test_no_on_duty_cold_start_delivers_preserved_request_on_takeover(self):
        watch.configure(make_multiproject_cfg(self.root), base_dir=self.root)
        watch.apply_project_context(watch.PROJECTS[1])  # beta, no prior state.json
        state_path = watch.PROJECT_DIR / "state.json"

        duty_comments = [
            {
                "id": 201,
                "created_at": TIME1,
                "updated_at": TIME1,
                "body": f"大副｜Claude 桌面应用｜`{FM_A1}`\n【大副 · 跨项目协作请求】冷启动空岗测试\n",
            }
        ]
        duty_body_box = [make_duty_body(None)]  # heading present, 0 data rows

        def pages(endpoint):
            if endpoint.startswith("repos/example/repo-beta/issues?state=open"):
                return []
            if endpoint.startswith("repos/example/repo-beta/issues/20/comments"):
                return list(duty_comments)
            return []

        get_issue = lambda _n: {"number": 20, "body": duty_body_box[0]}

        # Round 1: cold start with no on-duty -> escalate once, no baseline created
        with (
            patch.object(watch, "github_pages", side_effect=pages),
            patch.object(watch, "github_issue", side_effect=get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            watch.tick(state_path)

        state1 = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertNotIn("baseline", state1.get("first_mate") or {})
        self.assertEqual(len(list(watch.ESCALATE_DIR.glob("*.md"))), 1)

        # Round 2: new on-duty FM_B2 takes over -> cold-start preserved request #201 is delivered, NOT swallowed!
        duty_body_box[0] = make_duty_body(FM_B2, delivery="claude_waiter")
        with (
            patch.object(watch, "github_pages", side_effect=pages),
            patch.object(watch, "github_issue", side_effect=get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            watch.tick(state_path)

        notices = sorted(watch.FIRST_MATE_INBOX.glob("notice-*.txt"))
        self.assertEqual(len(notices), 1, "cold-start preserved request must not be swallowed on takeover")
        self.assertIn("[beta] #20", notices[0].read_text(encoding="utf-8"))
        state2 = json.loads(state_path.read_text(encoding="utf-8"))
        changes2 = (state2["first_mate"].get("pending") or {}).get("changes") or {}
        self.assertIn("20", changes2)
        self.assertIn("新评论", changes2["20"])

    def test_no_on_duty_handover_windows_never_swallow_requests(self):
        """D2: cover (a) cold-start empty-duty with 0 comments then simultaneous request+takeover,
        and (b) 0-backup no-delivery-column handover where GitHub updates before local session.txt is written."""
        # Case (a): cold-start empty-duty with 0 comments -> next round has request #301 + new on-duty FM_B2
        watch.configure(make_multiproject_cfg(self.root / "case-a"), base_dir=self.root / "case-a")
        watch.apply_project_context(watch.PROJECTS[1])
        state_a = watch.PROJECT_DIR / "state.json"
        duty_comments_a: list[dict] = []
        duty_body_a = [make_duty_body(None)]

        def pages_a(endpoint):
            if endpoint.startswith("repos/example/repo-beta/issues/20/comments"):
                return list(duty_comments_a)
            return []

        with (
            patch.object(watch, "github_pages", side_effect=pages_a),
            patch.object(watch, "github_issue", side_effect=lambda _n: {"number": 20, "body": duty_body_a[0]}),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            watch.tick(state_a)
            duty_comments_a.append({
                "id": 301,
                "created_at": TIME1,
                "updated_at": TIME1,
                "body": f"大副｜Claude 桌面应用｜`{FM_A1}`\n【大副 · 跨项目请求】交接窗内到达\n",
            })
            duty_body_a[0] = make_duty_body(FM_B2, delivery="claude_waiter")
            watch.tick(state_a)

        st_a = json.loads(state_a.read_text(encoding="utf-8"))
        changes_a = (st_a["first_mate"].get("pending") or {}).get("changes") or {}
        self.assertIn("20", changes_a, "request arriving in cold-start empty-duty handover window must be delivered")
        self.assertIn("新评论", changes_a["20"])

        # Case (b): 0-backup table WITHOUT delivery column (from_table=False):
        # Round 1 empty duty + request #302 -> Round 2 GitHub sets FM_B2 (session.txt NOT written yet -> skip!=None)
        # -> Round 3 local session.txt written -> preserved request #302 MUST be delivered with structured 新评论!
        watch.configure(make_multiproject_cfg(self.root / "case-b"), base_dir=self.root / "case-b")
        watch.apply_project_context(watch.PROJECTS[1])
        state_b = watch.PROJECT_DIR / "state.json"
        duty_comments_b = [
            {
                "id": 302,
                "created_at": TIME1,
                "updated_at": TIME1,
                "body": f"大副｜Claude 桌面应用｜`{FM_A1}`\n【大副 · 跨项目请求】零备用无投递列交接窗\n",
            }
        ]
        duty_body_b = [make_duty_body("待登记")]

        def pages_b(endpoint):
            if endpoint.startswith("repos/example/repo-beta/issues/20/comments"):
                return list(duty_comments_b)
            return []

        with (
            patch.object(watch, "github_pages", side_effect=pages_b),
            patch.object(watch, "github_issue", side_effect=lambda _n: {"number": 20, "body": duty_body_b[0]}),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            # Round 1: empty duty -> escalates, no baseline
            watch.tick(state_b)
            self.assertNotIn("baseline", json.loads(state_b.read_text(encoding="utf-8")).get("first_mate") or {})
            # Round 2: GitHub updates to FM_B2 (no delivery column!), session.txt still absent -> MUST NOT advance baseline!
            duty_body_b[0] = make_duty_body(FM_B2, delivery=None)
            watch.tick(state_b)
            self.assertNotIn(
                "baseline",
                json.loads(state_b.read_text(encoding="utf-8")).get("first_mate") or {},
                "baseline must stay untouched while waiting for local session.txt registration",
            )
            self.assertEqual(list(watch.FIRST_MATE_INBOX.glob("notice-*.txt")), [])
            # Round 3: local first-mate-wait writes session.txt -> preserved request #302 delivered!
            (watch.FIRST_MATE_INBOX / "session.txt").write_text(FM_B2, encoding="utf-8")
            watch.tick(state_b)

        st_b = json.loads(state_b.read_text(encoding="utf-8"))
        changes_b = (st_b["first_mate"].get("pending") or {}).get("changes") or {}
        self.assertIn("20", changes_b)
        self.assertIn("新评论", changes_b["20"])

    def test_empty_on_duty_representations_trailing_heading_and_blank_first_cell(self):
        """D3: trailing `## 当前在岗大副` at EOF without newline and 3-column `|| Claude | host |` both parse as None."""
        watch.configure(make_multiproject_cfg(self.root), base_dir=self.root)
        watch.apply_project_context(watch.PROJECTS[0])

        trailing_no_nl = "# 值班单\n\n## 当前在岗大副"
        self.assertIsNone(watch._parse_on_duty_session(trailing_no_nl, allow_empty=True))
        snap1 = watch.collect_first_mate(pages=lambda _e: [], get_issue=lambda _n: {"body": trailing_no_nl})
        self.assertIsNone(snap1["on_duty"])

        blank_first_cell = (
            "## 当前在岗大副\n"
            "| 会话 ID | 软件 | 电脑 |\n"
            "|---|---|---|\n"
            "|| Claude | test-host |\n"
        )
        self.assertIsNone(watch._parse_on_duty_session(blank_first_cell, allow_empty=True))
        snap2 = watch.collect_first_mate(pages=lambda _e: [], get_issue=lambda _n: {"body": blank_first_cell})
        self.assertIsNone(snap2["on_duty"])

    def test_no_on_duty_rejects_new_dispatches_and_keeps_tracked_issues(self):
        watch.configure(make_multiproject_cfg(self.root), base_dir=self.root)
        watch.apply_project_context(watch.PROJECTS[0])

        tracked_issue, tracked_comments = make_managed_issue(200, "test-host-antigravity", FM_A1, dispatch_cid=900)
        new_issue, new_comments = make_managed_issue(201, "test-host-antigravity", FM_A1, dispatch_cid=950)

        def pages(endpoint):
            if endpoint.startswith("repos/example/repo-alpha/issues?state=open"):
                return [tracked_issue, new_issue]
            if endpoint.startswith("repos/example/repo-alpha/issues/200/comments"):
                return list(tracked_comments)
            if endpoint.startswith("repos/example/repo-alpha/issues/201/comments"):
                return list(new_comments)
            return []

        # Baseline tracked #200 while FM_A1 was on duty
        before = watch.collect_managers(
            pages=pages,
            now=TIME0,
            get_issue=lambda _n: {"body": make_duty_body(FM_A1)},
        )["antigravity"]
        self.assertIn("200", before["issues"])
        before["issues"].pop("201", None)

        # Now on_duty becomes empty ("-") -> #200 stays tracked, #201 (new) is rejected via M1 ①
        after = watch.collect_managers(
            pages=pages,
            now=TIME1,
            previous={"antigravity": before},
            get_issue=lambda _n: {"body": make_duty_body("-")},
        )["antigravity"]
        self.assertIn("200", after["issues"], "previously tracked issue stays tracked while on_duty is empty")
        self.assertNotIn("201", after["issues"], "new dispatch must be rejected while on_duty is empty")

    def test_missing_heading_or_multiple_rows_still_fail_closed_and_legacy_still_raises(self):
        """D10: exercise _parse_on_duty_session(..., allow_empty=True) and collect_first_mate() in projects mode."""
        watch.configure(make_multiproject_cfg(self.root), base_dir=self.root)
        watch.apply_project_context(watch.PROJECTS[0])
        no_heading = make_duty_body(None, include_heading=False)
        multi_row = make_duty_body(FM_A1, extra_on_duty_rows=[f"| `{FM_A2}` | Antigravity | test-host | 2026-11-30 |"])
        for bad_body in (no_heading, multi_row):
            with self.assertRaises(ValueError):
                watch._parse_on_duty_session(bad_body, allow_empty=True)
            with self.assertRaises(ValueError):
                watch.collect_first_mate(pages=lambda _e: [], get_issue=lambda _n, b=bad_body: {"body": b})

        # Legacy mode: empty on-duty MUST still raise ValueError and NOT revoke agy marker
        watch.configure(make_legacy_cfg(self.root), base_dir=self.root)
        watch.FIRST_MATE_INBOX.mkdir(parents=True, exist_ok=True)
        agy_marker = watch.FIRST_MATE_INBOX / "antigravity-session.txt"
        agy_marker.write_text(FM_A1 + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            watch.on_duty_session(make_duty_body(None))
        with self.assertRaises(ValueError):
            watch.collect_first_mate(pages=lambda _e: [], get_issue=lambda _n: {"body": make_duty_body(None)})
        self.assertTrue(agy_marker.exists(), "legacy mode must not touch antigravity-session.txt")


class RelayPidInboxTest(unittest.TestCase):
    """M3 / X4 / D1: projects mode probes first-mate/relay.pid (never waiter.pid); legacy keeps after order."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_projects_mode_prefers_first_mate_relay_pid_and_ignores_waiter_pid_and_legacy_keeps_order(self):
        watch.configure(make_multiproject_cfg(self.root), base_dir=self.root)
        watch.apply_project_context(watch.PROJECTS[0])
        # Without first-mate/relay.pid (even if Claude's waiter.pid exists) -> falls back to antigravity route waiter.pid
        watch.FIRST_MATE_INBOX.mkdir(parents=True, exist_ok=True)
        (watch.FIRST_MATE_INBOX / "waiter.pid").write_text("99999\n", encoding="utf-8")
        self.assertEqual(watch._relay_pid_target("first_mate"), (watch.ROUTE_INBOXES["antigravity"], "waiter.pid"))
        # With first-mate/relay.pid (written by multi-project sidecar) -> probes FIRST_MATE_INBOX / relay.pid
        (watch.FIRST_MATE_INBOX / "relay.pid").write_text("12345\n", encoding="utf-8")
        self.assertEqual(watch._relay_pid_target("first_mate"), (watch.FIRST_MATE_INBOX, "relay.pid"))

        # Legacy mode: strictly preserves after probe order (dispatcher antigravity waiter.pid), ignoring first-mate/*
        watch.configure(make_legacy_cfg(self.root), base_dir=self.root)
        watch.FIRST_MATE_INBOX.mkdir(parents=True, exist_ok=True)
        (watch.FIRST_MATE_INBOX / "waiter.pid").write_text("99999\n", encoding="utf-8")
        (watch.FIRST_MATE_INBOX / "relay.pid").write_text("12345\n", encoding="utf-8")
        self.assertEqual(watch._relay_pid_target("first_mate"), (watch.ROUTE_INBOXES["antigravity"], "waiter.pid"))

    def test_written_and_waiting_logs_both_probe_first_mate_relay_pid(self):
        """D1: when only first-mate/relay.pid holds a live PID, BOTH WRITTEN and WAITING log waiter=alive."""
        watch.configure(make_multiproject_cfg(self.root), base_dir=self.root)
        watch.apply_project_context(watch.PROJECTS[0])
        state_path = watch.PROJECT_DIR / "state.json"
        watch.FIRST_MATE_INBOX.mkdir(parents=True, exist_ok=True)
        (watch.FIRST_MATE_INBOX / "relay.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
        self.assertFalse((watch.FIRST_MATE_INBOX / "waiter.pid").exists())

        duty_body = make_duty_body(FM_A2, delivery="antigravity_relay")
        duty_comments = [{"id": 100, "created_at": TIME0, "updated_at": TIME0, "body": "初始说明\n"}]

        def pages(endpoint):
            if endpoint.startswith("repos/example/repo-alpha/issues/10/comments"):
                return list(duty_comments)
            return []

        get_issue = lambda _n: {"number": 10, "body": duty_body}

        with (
            patch.object(watch, "github_pages", side_effect=pages),
            patch.object(watch, "github_issue", side_effect=get_issue),
            patch.object(watch, "post_escalations"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "claude_watchdog"),
        ):
            # Round 1: establish baseline
            watch.tick(state_path)
            # Round 2: new duty comment -> WRITTEN must log waiter=alive via relay.pid
            duty_comments.append({"id": 101, "created_at": TIME1, "updated_at": TIME1, "body": "新请求\n"})
            with self.assertLogs(level="INFO") as cm_written:
                watch.tick(state_path)
            self.assertTrue(
                any("WRITTEN [alpha/first_mate]" in msg and "waiter=alive" in msg for msg in cm_written.output),
                f"expected WRITTEN waiter=alive via relay.pid, got: {cm_written.output}",
            )
            # Round 3: notice still untaken -> WAITING must also log waiter=alive via relay.pid
            with self.assertLogs(level="WARNING") as cm_waiting:
                watch.tick(state_path)
            self.assertTrue(
                any("WAITING [alpha/first_mate]" in msg and "waiter=alive" in msg for msg in cm_waiting.output),
                f"expected WAITING waiter=alive via relay.pid, got: {cm_waiting.output}",
            )


class MissedCheckQueryMultiProjectTest(unittest.TestCase):
    """M11 + A13: missed-check-query.sh --project / MACS_PROJECT selection and own-first-mate head2[1] filtering."""

    def setUp(self):
        self.bash = _find_bash()
        if not self.bash:
            self.skipTest("bash not available")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.script = COLLAB_DIR / "missed-check-query.sh"

    def _run_script(self, cfg: dict, args: list[str], fake_gh_body: str, extra_env: dict[str, str] | None = None):
        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        fake_gh = self.root / "fake-gh.sh"
        fake_gh.write_text(fake_gh_body, encoding="utf-8", newline="\n")
        os.chmod(fake_gh, 0o755)
        env = {**os.environ, "MACS_CONFIG": str(cfg_file), "MACS_GH": str(fake_gh)}
        env.pop("MACS_PROJECT", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [self.bash, str(self.script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=20,
        )

    def test_project_selection_env_override_comment_mode_and_errors(self):
        cfg = make_multiproject_cfg(self.root)
        cfg["projects"].append({
            "name": "gamma",
            "enabled": False,
            "repository": "example/repo-gamma",
            "duty_issue": 30,
            "managed_label": "新轨",
        })
        echo_gh = "#!/usr/bin/env bash\nprintf '%s\\n' \"$@\"\n"
        # JSON-returning fake gh for projects-mode single-comment fetch (D7)
        calls_log = self.root / "comment-gh-calls.log"
        duty_alpha_file = self.root / "duty-alpha.json"
        duty_alpha_file.write_text(json.dumps({"body": make_duty_body(FM_A1)}, ensure_ascii=False), encoding="utf-8")
        duty_beta_file = self.root / "duty-beta.json"
        duty_beta_file.write_text(json.dumps({"body": make_duty_body(FM_B1)}, ensure_ascii=False), encoding="utf-8")
        comment_own_file = self.root / "comment-own.json"
        comment_own_file.write_text(
            json.dumps(
                {
                    "id": 98765,
                    "created_at": TIME0,
                    "updated_at": TIME0,
                    "body": (
                        f"大副｜Claude 桌面应用｜`{FM_B1}`\n"
                        "【大副 · #200 派单】\n"
                        '```agent-waker-dispatch\n{"version":"v1","endpoint":"ep","first_mate_session_id":"' + FM_B1 + '"}\n```'
                    ),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        json_comment_gh = (
            "#!/usr/bin/env bash\n"
            f"printf '%s\\n' \"$2\" >> {json.dumps(str(calls_log))}\n"
            "case \"$2\" in\n"
            f"  repos/example/repo-alpha/issues/10) cat {json.dumps(str(duty_alpha_file))} ;;\n"
            f"  repos/example/repo-beta/issues/20) cat {json.dumps(str(duty_beta_file))} ;;\n"
            f"  *) cat {json.dumps(str(comment_own_file))} ;;\n"
            "esac\n"
        )

        # 1) Single-comment mode with --project before and after comment_id (D7: keeps own head2[1] & dispatch)
        for cli in (["--project", "beta", "98765"], ["98765", "--project", "beta"]):
            with self.subTest(cli=cli):
                calls_log.unlink(missing_ok=True)
                res = self._run_script(cfg, cli, json_comment_gh)
                self.assertEqual(res.returncode, 0, res.stderr)
                logged = calls_log.read_text(encoding="utf-8")
                self.assertIn("repos/example/repo-beta/issues/comments/98765", logged)
                self.assertIn("repos/example/repo-beta/issues/20", logged)
                parsed = json.loads(res.stdout.strip())
                self.assertEqual(parsed["head2"][1], "【大副 · #200 派单】")
                self.assertEqual(parsed["dispatch"]["version"], "v1")

        # 2) MACS_PROJECT env selects project; --project overrides MACS_PROJECT;
        # D7: comment authored by FM_B1 queried under alpha (whose roster is FM_A1) strips head2[1] while keeping dispatch!
        calls_log.unlink(missing_ok=True)
        res_env = self._run_script(cfg, ["98765"], json_comment_gh, extra_env={"MACS_PROJECT": "alpha"})
        self.assertEqual(res_env.returncode, 0, res_env.stderr)
        self.assertIn("repos/example/repo-alpha/issues/comments/98765", calls_log.read_text(encoding="utf-8"))
        parsed_foreign = json.loads(res_env.stdout.strip())
        self.assertEqual(
            parsed_foreign["head2"][1],
            "",
            "D7: non-roster first-mate comment fetched via comment_id must clear head2[1]",
        )
        self.assertEqual(parsed_foreign["dispatch"]["version"], "v1", "D7: dispatch metadata stays intact")

        calls_log.unlink(missing_ok=True)
        res_override = self._run_script(
            cfg, ["--project", "beta", "98765"], json_comment_gh, extra_env={"MACS_PROJECT": "alpha"}
        )
        self.assertEqual(res_override.returncode, 0, res_override.stderr)
        self.assertIn("repos/example/repo-beta/issues/comments/98765", calls_log.read_text(encoding="utf-8"))

        # 3) Missing --project with 2 enabled projects fails non-zero
        res_missing = self._run_script(cfg, [], echo_gh)
        self.assertNotEqual(res_missing.returncode, 0)

        # 4) Unknown or disabled project fails non-zero
        for bad in ("unknown", "gamma"):
            with self.subTest(bad_project=bad):
                res_bad = self._run_script(cfg, ["--project", bad], echo_gh)
                self.assertNotEqual(res_bad.returncode, 0)

        # 5) Single enabled project auto-selects without --project
        single_cfg = {**cfg, "projects": [cfg["projects"][0], cfg["projects"][2]]}
        calls_log.unlink(missing_ok=True)
        res_single = self._run_script(single_cfg, ["123"], json_comment_gh)
        self.assertEqual(res_single.returncode, 0, res_single.stderr)
        self.assertIn("repos/example/repo-alpha/issues/comments/123", calls_log.read_text(encoding="utf-8"))

        # 6) D6: ambiguous/invalid configs (duplicate names, placeholder repo, legacy duty issue) rejected BEFORE gh runs
        never_gh_marker = self.root / "gh-should-not-run.flag"
        fail_if_called_gh = f"#!/usr/bin/env bash\necho CALLED > {json.dumps(str(never_gh_marker))}\nexit 0\n"
        bad_configs = [
            (
                "duplicate_name",
                {
                    "data_dir": str(self.root / "d6-dup"),
                    "host_name": "test-host",
                    "projects": [
                        {"name": "alpha", "repository": "example/a1", "duty_issue": 10, "managed_label": "新轨"},
                        {"name": "ALPHA", "repository": "example/a2", "duty_issue": 11, "managed_label": "新轨"},
                    ],
                },
                ["--project", "alpha"],
            ),
            (
                "placeholder_repo",
                {
                    "data_dir": str(self.root / "d6-ph"),
                    "host_name": "test-host",
                    "projects": [
                        {"name": "alpha", "repository": "<owner>/<repo>", "duty_issue": 10, "managed_label": "新轨"},
                    ],
                },
                ["--project", "alpha"],
            ),
            (
                "placeholder_owner_repository",
                {
                    "data_dir": str(self.root / "d6-ph2"),
                    "host_name": "test-host",
                    "projects": [
                        {"name": "alpha", "repository": "owner/repository", "duty_issue": 10, "managed_label": "新轨"},
                    ],
                },
                ["--project", "alpha"],
            ),
            (
                "malformed_three_part_repo",
                {
                    "data_dir": str(self.root / "d6-3part"),
                    "host_name": "test-host",
                    "projects": [
                        {"name": "alpha", "repository": "example/repo/extra", "duty_issue": 10, "managed_label": "新轨"},
                    ],
                },
                ["--project", "alpha"],
            ),
            (
                "non_positive_duty_issue",
                {
                    "data_dir": str(self.root / "d6-duty"),
                    "host_name": "test-host",
                    "projects": [
                        {"name": "alpha", "repository": "example/a1", "duty_issue": 0, "managed_label": "新轨"},
                    ],
                },
                ["--project", "alpha"],
            ),
            (
                "empty_managed_label",
                {
                    "data_dir": str(self.root / "d6-lbl"),
                    "host_name": "test-host",
                    "projects": [
                        {"name": "alpha", "repository": "example/a1", "duty_issue": 10, "managed_label": ""},
                    ],
                },
                ["--project", "alpha"],
            ),
        ]
        for label_case, bad_cfg, bad_args in bad_configs:
            with self.subTest(d6_case=label_case):
                never_gh_marker.unlink(missing_ok=True)
                res_bad_cfg = self._run_script(bad_cfg, bad_args, fail_if_called_gh)
                self.assertNotEqual(res_bad_cfg.returncode, 0, f"D6 {label_case} must exit non-zero")
                self.assertFalse(never_gh_marker.exists(), f"D6 {label_case} must fail before invoking gh")

        # 6b) D6 single-validator guarantee: standalone copy without sibling watch.py MUST fail closed before calling gh
        standalone_dir = self.root / "standalone-query-only"
        standalone_dir.mkdir()
        standalone_script = standalone_dir / "missed-check-query.sh"
        shutil.copy2(self.script, standalone_script)
        standalone_cfg = standalone_dir / "config.json"
        standalone_cfg.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        standalone_gh = standalone_dir / "fake-gh.sh"
        standalone_gh.write_text(fail_if_called_gh, encoding="utf-8", newline="\n")
        os.chmod(standalone_gh, 0o755)
        never_gh_marker.unlink(missing_ok=True)
        res_standalone = subprocess.run(
            [self.bash, str(standalone_script), "--project", "alpha"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "MACS_CONFIG": str(standalone_cfg), "MACS_GH": str(standalone_gh)},
            timeout=20,
        )
        self.assertNotEqual(res_standalone.returncode, 0, "missing sibling watch.py must fail closed")
        self.assertIn("watch.py", res_standalone.stderr)
        self.assertFalse(never_gh_marker.exists(), "missing watch.py must fail before invoking gh")

        # 7) Legacy config: without --project works identically; with --project or MACS_PROJECT fails
        legacy = make_legacy_cfg(self.root)
        res_leg = self._run_script(legacy, [], echo_gh)
        self.assertEqual(res_leg.returncode, 0, res_leg.stderr)
        self.assertIn("owner=example", res_leg.stdout)
        self.assertIn("name=repo-alpha", res_leg.stdout)
        self.assertNotIn("dutyIssue=", res_leg.stdout)

        res_leg_proj = self._run_script(legacy, ["--project", "alpha"], echo_gh)
        self.assertNotEqual(res_leg_proj.returncode, 0)
        res_leg_env = self._run_script(legacy, [], echo_gh, extra_env={"MACS_PROJECT": "alpha"})
        self.assertNotEqual(res_leg_env.returncode, 0)

    def test_projects_mode_filters_foreign_first_mate_head2_in_single_graphql_call(self):
        cfg = make_multiproject_cfg(self.root)
        duty_body = make_duty_body(
            FM_A1,
            backups=[(1, "test-host-claude", FM_A1, "claude_waiter"), (2, "test-host-agy", FM_A2, "antigravity_relay")],
        )
        graphql_response = {
            "data": {
                "repository": {
                    "duty": {"body": duty_body},
                    "issues": {
                        "nodes": [
                            {
                                "number": 200,
                                "title": "Cross-project test issue",
                                "body": '```agent-waker-pointer\n{"comment_id": 900, "state": "进行中"}\n```',
                                "comments": {"totalCount": 3},
                                "first10": {
                                    "nodes": [
                                        {
                                            "id": 900,
                                            "created_at": TIME0,
                                            "updated_at": TIME0,
                                            "body": (
                                                f"大副｜Claude 桌面应用｜`{FM_A1}`\n"
                                                "【大副 · #200 派单】\n"
                                                '```agent-waker-dispatch\n{"version":"v1","endpoint":"ep","first_mate_session_id":"' + FM_A1 + '"}\n```'
                                            ),
                                        }
                                    ]
                                },
                                "last30": {
                                    "nodes": [
                                        {
                                            "id": 900,
                                            "created_at": TIME0,
                                            "updated_at": TIME0,
                                            "body": (
                                                f"大副｜Claude 桌面应用｜`{FM_A1}`\n"
                                                "【大副 · #200 派单】\n"
                                                '```agent-waker-dispatch\n{"version":"v1","endpoint":"ep","first_mate_session_id":"' + FM_A1 + '"}\n```'
                                            ),
                                        },
                                        {
                                            "id": 901,
                                            "created_at": TIME1,
                                            "updated_at": TIME1,
                                            "body": "工程师｜Antigravity｜`eng-1`\n【工程师 · #200 可以评审】\n",
                                        },
                                        {
                                            "id": 902,
                                            "created_at": TIME2,
                                            "updated_at": TIME2,
                                            "body": f"大副｜Claude 桌面应用｜`{FM_B1}`\n【大副 · 跨项目回执】项目 beta 回复\n",
                                        },
                                        {
                                            "id": 903,
                                            "created_at": TIME3,
                                            "updated_at": TIME3,
                                            "body": f"大副｜Antigravity｜`{FM_A2}`\n【大副 · #200 本项目大副回复】\n",
                                        },
                                    ]
                                },
                            }
                        ]
                    },
                }
            }
        }
        resp_file = self.root / "graphql-response.json"
        resp_file.write_text(json.dumps(graphql_response, ensure_ascii=False), encoding="utf-8")
        args_log = self.root / "gh-args.log"
        fake_gh = (
            "#!/usr/bin/env bash\n"
            f"printf '%s\\n' \"$@\" > {json.dumps(str(args_log))}\n"
            f"cat {json.dumps(str(resp_file))}\n"
        )
        res = self._run_script(cfg, ["--project", "alpha"], fake_gh)
        self.assertEqual(res.returncode, 0, res.stderr)
        logged_args = args_log.read_text(encoding="utf-8")
        self.assertIn("owner=example", logged_args)
        self.assertIn("name=repo-alpha", logged_args)
        self.assertIn("dutyIssue=10", logged_args)

        lines = [json.loads(line) for line in res.stdout.strip().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2, f"expected header + 1 issue line, got: {lines}")
        self.assertIn("now_utc", lines[0])
        issue_out = lines[1]
        self.assertEqual(issue_out["number"], 200)
        by_id = {c["id"]: c for c in issue_out["comments"]}
        self.assertEqual(by_id[900]["head2"][1], "【大副 · #200 派单】")
        self.assertTrue(by_id[901]["head2"][0].startswith("工程师｜"))
        self.assertEqual(
            by_id[902]["head2"][1],
            "",
            "foreign first-mate 【大副 comment must NOT populate head2[1] so missed-check timers are unaffected",
        )
        self.assertEqual(by_id[903]["head2"][1], "【大副 · #200 本项目大副回复】")

    def test_gh_path_tilde_expansion_works_in_both_legacy_and_projects_mode(self):
        fake_home = self.root / "fake-home"
        fake_bin = fake_home / "bin"
        fake_bin.mkdir(parents=True)
        duty_file = self.root / "tilde-duty.json"
        duty_file.write_text(json.dumps({"body": make_duty_body(FM_B1)}, ensure_ascii=False), encoding="utf-8")
        comment_file = self.root / "tilde-comment.json"
        comment_file.write_text(
            json.dumps({"id": 42, "created_at": TIME0, "updated_at": TIME0, "body": "ok\nline2\n"}, ensure_ascii=False),
            encoding="utf-8",
        )
        tilde_log = self.root / "tilde-gh.log"
        fake_gh = fake_bin / "gh"
        fake_gh.write_text(
            "#!/usr/bin/env bash\n"
            f"printf 'TILDE_GH:%s:%s\\n' \"$1\" \"$2\" >> {json.dumps(str(tilde_log))}\n"
            "if [[ \"$2\" == */comments/* ]]; then\n"
            f"  cat {json.dumps(str(comment_file))}\n"
            "else\n"
            f"  cat {json.dumps(str(duty_file))}\n"
            "fi\n",
            encoding="utf-8",
            newline="\n",
        )
        os.chmod(fake_gh, 0o755)

        cases = (
            ("legacy", {**make_legacy_cfg(self.root), "gh_path": "~/bin/gh"}, ["42"]),
            ("projects", {**make_multiproject_cfg(self.root), "gh_path": "~/bin/gh"}, ["--project", "beta", "42"]),
        )
        for mode, cfg, args in cases:
            with self.subTest(mode=mode):
                tilde_log.unlink(missing_ok=True)
                cfg_file = self.root / f"config-{mode}-tilde.json"
                cfg_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
                env = {
                    **os.environ,
                    "HOME": str(fake_home),
                    "USERPROFILE": str(fake_home),
                    "MACS_CONFIG": str(cfg_file),
                }
                env.pop("MACS_GH", None)
                env.pop("MACS_PROJECT", None)
                res = subprocess.run(
                    [self.bash, str(self.script), *args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    env=env,
                    timeout=20,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("TILDE_GH:api:", tilde_log.read_text(encoding="utf-8"))


class LegacyDualBaselineRegressionTest(unittest.TestCase):
    """D9 / G3: compare legacy single-project full snapshots against golden fixtures captured from BOTH
    before (pre-S1) and after (post-S1), and cross-check live git commits when present.
    """

    FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "legacy_dual_baseline_snapshots.json"

    def test_legacy_all_areas_match_pre_and_post_s1_baselines(self):
        self.assertTrue(self.FIXTURE_PATH.is_file(), f"missing dual-baseline fixture: {self.FIXTURE_PATH}")
        fixtures = json.loads(self.FIXTURE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(set(fixtures.keys()), {"pre_s1_before", "post_s1_after"})
        self.assertEqual(fixtures["pre_s1_before"]["source_commit"], BASELINE_PRE_S1)
        self.assertEqual(fixtures["post_s1_after"]["source_commit"], BASELINE_POST_S1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cfg = make_legacy_cfg(root)
            duty_body = make_duty_body(
                FM_A1,
                backups=[
                    (1, "test-host-claude", FM_A1, "claude_waiter"),
                    (2, "test-host-agy", FM_A2, "antigravity_relay"),
                    (3, "test-host-codex", "aaaaaaaa-3333-3333-3333-333333333333", "codex_queue"),
                ],
            )
            issue, comments = make_managed_issue(200, "test-host-antigravity", FM_A1)
            comments_all = list(comments) + [
                {
                    "id": 910,
                    "created_at": TIME1,
                    "updated_at": TIME1,
                    "body": f"大副｜Claude 桌面应用｜`{FM_B1}`\n【大副 · 旧格式回复】\n",
                }
            ]

            def pages(endpoint):
                if endpoint.startswith("repos/example/repo-alpha/issues?state=open"):
                    return [issue]
                if endpoint.startswith("repos/example/repo-alpha/issues/200/comments"):
                    return list(comments_all)
                return []

            watch.configure(cfg, base_dir=root)
            watch.FIRST_MATE_INBOX.mkdir(parents=True, exist_ok=True)
            (watch.FIRST_MATE_INBOX / "waiter.pid").write_text("99999\n", encoding="utf-8")
            (watch.FIRST_MATE_INBOX / "relay.pid").write_text("88888\n", encoding="utf-8")
            cur_fm = watch.collect_first_mate(pages=pages, get_issue=lambda _n: {"body": duty_body})
            cur_mgr = watch.collect_managers(pages=pages, now=TIME1)
            cur_relay_inbox = watch._relay_pid_inbox("first_mate")

            # Unconditional full-snapshot comparison against BOTH pre-S1 (before) and post-S1 (after) golden fixtures
            for key in ("pre_s1_before", "post_s1_after"):
                expected = fixtures[key]
                with self.subTest(fixture=key):
                    # Area 1 (M1 ③): full legacy first-mate & manager snapshots match identically
                    self.assertEqual(cur_fm, expected["first_mate_snapshot"])
                    self.assertEqual(cur_mgr, expected["managers_snapshot"])
                    # Area 2 (M1 ④): legacy empty on-duty raises ValueError
                    self.assertTrue(expected["empty_on_duty_raises_value_error"])
                    with self.assertRaises(ValueError):
                        watch.on_duty_session(make_duty_body(None))
                    # Area 3 (M3 / D1): legacy _relay_pid_inbox probe order ignores first-mate/* and returns antigravity route inbox
                    self.assertEqual(cur_relay_inbox, root / expected["relay_pid_inbox_rel"])

            # Optional live cross-check when pre/post-S1 commits exist in git history (not present in history-free MACS repo)
            loaded = [
                (commit, mod)
                for commit in (BASELINE_PRE_S1, BASELINE_POST_S1)
                if (mod := _load_watch_at(root, commit)) is not None
            ]
            for commit, base_mod in loaded:
                with self.subTest(baseline=commit[:8]):
                    base_mod.configure(cfg, base_dir=root)
                    base_fm = base_mod.collect_first_mate(pages=pages, get_issue=lambda _n: {"body": duty_body})
                    base_mgr = base_mod.collect_managers(pages=pages, now=TIME1)
                    self.assertEqual(cur_fm, base_fm)
                    self.assertEqual(cur_mgr, base_mgr)
                    with self.assertRaises(ValueError):
                        base_mod.on_duty_session(make_duty_body(None))
                    if hasattr(base_mod, "_relay_pid_inbox"):
                        self.assertEqual(cur_relay_inbox, base_mod._relay_pid_inbox("first_mate"))
                    else:
                        self.assertEqual(cur_relay_inbox, watch.ROUTE_INBOXES["antigravity"])


if __name__ == "__main__":
    unittest.main()
