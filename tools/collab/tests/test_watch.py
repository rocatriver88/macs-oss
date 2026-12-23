import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import sys

COLLAB_DIR = Path(__file__).resolve().parents[1]
if str(COLLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLLAB_DIR))

import watch  # noqa: E402


def make_config(data_dir: Path, **overrides):
    cfg = {
        "repository": "example/collab-repo",
        "duty_issue": 1339,
        "managed_label": "新轨",
        "data_dir": str(data_dir),
        "host_name": "test-host",
        "first_mate": {"enabled": True},
        "routes": {
            "codex": {
                "endpoint": "test-host-codex",
                "delivery": "codex_queue",
                "session_id": "11111111-1111-1111-1111-111111111111",
            },
            "antigravity": {
                "endpoint": "test-host-antigravity",
                "delivery": "antigravity_relay",
                "session_id": "22222222-2222-2222-2222-222222222222",
            },
            "claude": {
                "endpoint": "test-host-claude",
                "delivery": "claude_waiter",
            },
            "deepseek": {
                "endpoint": "test-host-deepseek",
                "delivery": "file_waiter",
                "software": "DeepSeek",
            },
            "qoder": {
                "endpoint": "test-host-qoder",
                "delivery": "file_waiter",
                "software": "Qoder",
            },
            "qodercn": {
                "endpoint": "test-host-qodercn",
                "delivery": "file_waiter",
                "software": "QoderCN",
            },
        },
    }
    cfg.update(overrides)
    return cfg


def tick_compat(
    path,
    snapshot=None,
    deliver=None,
    resolution=None,
    snapshot_agy=None,
    deliver_agy=None,
    snapshot_claude=None,
    deliver_claude=None,
    snapshot_lead=None,
    deliver_lead=None,
    snapshot_deepseek=None,
    deliver_deepseek=None,
    snapshot_qoder=None,
    deliver_qoder=None,
    snapshot_qodercn=None,
    deliver_qodercn=None,
):
    """Translate baseline per-target tick kwargs into tools/collab/watch.py's config-driven tick API."""
    if resolution is not None:
        if len(resolution) == 2:
            action, bid = resolution
            route, _, outcome = action.rpartition("_")
            target = {"": "codex", "agy": "antigravity", "lead": "first_mate"}.get(route, route)
            resolution = (target, outcome, bid)
        return watch.tick(path, resolution=resolution)
    snaps = {}
    delivs = {}
    for key, sfn, dfn in (
        ("codex", snapshot, deliver),
        ("antigravity", snapshot_agy, deliver_agy),
        ("claude", snapshot_claude, deliver_claude),
        ("deepseek", snapshot_deepseek, deliver_deepseek),
        ("qoder", snapshot_qoder, deliver_qoder),
        ("qodercn", snapshot_qodercn, deliver_qodercn),
    ):
        if sfn is not None:
            snaps[key] = sfn
        if dfn is not None:
            delivs[key] = dfn
    kwargs = {}
    if snaps:
        kwargs["snapshot_routes"] = snaps
    if delivs:
        kwargs["deliver_routes"] = delivs
    if snapshot_lead is not None:
        kwargs["snapshot_first_mate"] = snapshot_lead
    if deliver_lead is not None:
        kwargs["deliver_first_mate_fn"] = deliver_lead
    return watch.tick(path, **kwargs)

TIME = "2026-11-09T07:00:00Z"
watch.configure(make_config(Path(tempfile.gettempdir()) / "collab-test-init"))


def snap(labels=("agent:codex",), body="body", comments=None, protocol=None, updated=TIME, number="1301"):
    return {
        "issues": {number: {
            "labels": list(labels), "body": body, "comments": comments or {}, "updated": updated,
        }},
        "duty_comments": protocol or {},
    }


def msnap(number="1301", triggers=(), lead=None):
    """A #1326 v2 组长 snapshot with the given trigger keys on one Issue."""
    return {"format": watch.MANAGER_FORMAT, "duty_comments": dict(lead or {}), "left": {},
            "issues": {number: {"triggers": {k: [TIME, f"事件 {k}"] for k in triggers}, "others": {}, "info": None}}}


def snap_agy(labels=("agent:antigravity",), body="body", comments=None, updated=TIME, number="1302"):
    return {
        "issues": {number: {
            "labels": list(labels), "body": body, "comments": comments or {}, "updated": updated,
        }},
    }


class WatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        self.path = Path(temp.name) / "state.json"
        self.deliver = Mock(return_value="receipt-test")
        self.deliver_agy = Mock(return_value="delivered")

    def tick(self, value):
        tick_compat(self.path, snapshot=lambda: value, deliver=self.deliver)

    def tick_agy(self, value):
        tick_compat(self.path, snapshot_agy=lambda: value, deliver_agy=self.deliver_agy)

    def test_baseline_and_no_change_do_not_queue(self):
        self.tick(snap(protocol={"1": TIME}))
        self.tick(snap(protocol={"1": TIME}, updated="2026-11-09T07:00:30Z"))
        self.deliver.assert_not_called()

    def test_query_failure_does_not_change_state(self):
        self.tick(snap())
        before = self.path.read_bytes()
        failure = Mock(side_effect=RuntimeError("second GitHub request failed"))
        with self.assertRaisesRegex(RuntimeError, "second GitHub"):
            tick_compat(self.path, snapshot=failure, deliver=self.deliver)
        self.assertEqual(before, self.path.read_bytes())
        self.deliver.assert_not_called()

    def test_unknown_delivery_holds_across_runs(self):
        self.tick(msnap())
        self.deliver.side_effect = RuntimeError("no receipt")
        with self.assertRaisesRegex(RuntimeError, "no receipt"):
            self.tick(msnap(triggers=("a",)))
        held = self.path.read_bytes()
        self.tick(msnap(triggers=("a", "b")))
        self.assertEqual(held, self.path.read_bytes())
        self.deliver.assert_called_once()
        key = json.loads(held)["codex"]["pending"]["id"]
        tick_compat(self.path, resolution=("sent", key))
        self.deliver.side_effect = None
        self.tick(msnap(triggers=("a", "b")))
        self.assertEqual(self.deliver.call_count, 2)

    def test_resolution_only_advances_the_target_baseline_if_sent(self):
        old = {"issues": {}}
        new = snap_agy()
        for action in ("unsent", "sent", "agy_unsent", "agy_sent"):
            with self.subTest(action=action):
                codex = {"baseline": old, "pending": {"id": "codex", "snapshot": new}}
                agy = {"baseline": old, "pending": {"id": "agy", "snapshot": new}}
                watch.save(self.path, {"codex": codex, "antigravity": agy})
                is_agy = action.startswith("agy_")
                tick_compat(self.path, resolution=(action, "agy" if is_agy else "codex"))
                state = json.loads(self.path.read_bytes())
                target = state.pop("antigravity") if is_agy else state.pop("codex")
                other = state["codex"] if is_agy else state["antigravity"]
                self.assertEqual(other, codex if is_agy else agy)
                expected = new if action in ("sent", "agy_sent") else old
                self.assertEqual(target, {"baseline": expected})

    def test_antigravity_baseline_and_no_change_do_not_deliver(self):
        self.tick_agy(snap_agy())
        self.tick_agy(snap_agy())
        self.deliver_agy.assert_not_called()

class ClaudeWatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        self.path = Path(temp.name) / "state.json"
        self.inbox = Path(temp.name) / "claude"
        self.issues = []
        self.comments = {}

    def add_issue(self, number, endpoint=watch.ROUTE_CONFIGS["claude"]["endpoint"], labels=("新轨",), dispatch_id=900):
        body = f"正文\n```agent-waker-pointer\n{{\"version\":\"v1\",\"comment_id\":{dispatch_id}}}\n```"
        self.issues.append({"number": number, "state": "open", "body": body, "updated_at": TIME,
                            "labels": [{"name": n} for n in labels]})
        dispatch = json.dumps({"version": "v1", "endpoint": endpoint, "first_mate_session_id": "lead"})
        self.comments[str(number)] = [{"id": dispatch_id, "created_at": TIME, "updated_at": TIME,
                                       "body": f"派单\n```agent-waker-dispatch\n{dispatch}\n```"}]

    def comment(self, number, body, when=TIME):
        items = self.comments.setdefault(str(number), [])
        items.append({"id": 1000 + len(items), "created_at": when, "updated_at": when, "body": body})

    def binding(self, number, status="进行中", when=TIME):
        data = json.dumps({"endpoint": watch.ROUTE_CONFIGS["claude"]["endpoint"], "session_id": "local_engineer",
                           "confirmed_version": "v1", "status": status})
        self.comment(number, f"工程师｜Claude｜`local_engineer`\n```agent-waker-binding\n{data}\n```", when)

    def pages(self, url):
        if url.endswith("/issues?state=open&per_page=100"):
            return list(self.issues)
        match = re.search(r"/issues/(\d+)/comments\?per_page=100$", url)
        if match:
            return list(self.comments.get(match[1], []))
        raise AssertionError(url)

    def collect(self, now="2026-11-09T07:00:00Z", ci=None):
        state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        previous = {"claude": (state.get("claude") or {}).get("baseline") or {}}
        return watch.collect_managers(pages=self.pages, now=now, previous=previous, ci=ci)["claude"]

    def tick(self, now="2026-11-09T07:00:00Z"):
        current = self.collect(now)
        with patch.object(watch, "utc_now", return_value=now):
            tick_compat(self.path, snapshot_claude=lambda: current)
        return current

    def notices(self):
        return sorted(self.inbox.glob("notice-*.txt"))

    def waiter_takes_all(self):
        texts = []
        for notice in self.notices():
            target = self.inbox / "delivered" / notice.name
            notice.replace(target)
            texts.append(target.read_text(encoding="utf-8"))
        return texts

    def test_routes_only_current_dispatch_to_this_endpoint(self):
        self.add_issue(1304)
        self.add_issue(1305, endpoint="other-host-claude")
        self.add_issue(1306, labels=())
        self.assertEqual(list(self.collect()["issues"]), ["1304"])

    def test_new_unbound_dispatch_writes_notice_with_intake_instruction(self):
        self.tick()
        self.add_issue(1304)
        self.tick()
        [notice] = self.notices()
        text = notice.read_text(encoding="utf-8")
        self.assertIn("#1304", text)
        self.assertIn("新单 #1304", text)
        self.assertIn("按 rule/roles/dispatcher.md 处理", text)
        for stale in ("立即运行", "start_session", "接单`"):
            self.assertNotIn(stale, text)

    def test_new_dispatch_already_bound_does_not_notify(self):  # #1326 v2: none of the eight kinds
        self.tick()
        self.add_issue(1304)
        self.binding(1304)
        self.tick()
        self.assertEqual(self.notices(), [])

    def test_waiter_receipt_finishes_batch_and_later_changes_deliver_again(self):
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "人类留言")
        self.tick()
        self.assertEqual(len(self.notices()), 1)
        self.comment(1304, "人类留言二")
        self.tick()  # notice not yet taken: waits, no second notice
        self.assertEqual(len(self.notices()), 1)
        [first] = self.waiter_takes_all()
        self.assertIn("#1304", first)
        self.assertNotIn("新单", first)  # issue was already known at baseline
        self.tick()  # receipt seen -> finished, then the held-back comment is delivered
        state = json.loads(self.path.read_text(encoding="utf-8"))["claude"]
        self.assertTrue(state["last_delivery"]["receipt"].startswith("waiter:notice-"))
        self.assertEqual(len(self.notices()), 1)

    def test_lead_own_comments_do_not_wake(self):
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "组长｜Claude｜`local_lead`\n立即运行已执行")
        self.tick()
        self.assertEqual(self.notices(), [])

    def test_1339_addressed_comments_route_by_second_line(self):
        self.tick()
        self.comment(1339, "大副｜Claude｜`lead`\n【大副 · 致 test-host-claude 组长：测试】")
        self.comment(1339, "大副｜Claude｜`lead`\n【大副 · 致 test-host-codex】")
        self.comment(1339, "大副｜Claude｜`lead`\n【大副 · 致 test-host-claude-other】")
        self.tick()
        [notice] = self.notices()
        self.assertIn("#1339  2026-11-09 15:00:00 大副点名（评论 1000）", notice.read_text(encoding="utf-8"))
        self.waiter_takes_all()
        self.tick()
        self.assertEqual(self.notices(), [])

    def test_stall_reminds_once_after_thirty_minutes(self):
        self.add_issue(1304)
        self.binding(1304, when="2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:29:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T07:30:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("会话 local_engineer 进行中已 30 分钟无动静", text)
        self.tick("2026-11-09T07:31:00Z")
        self.tick("2026-11-09T08:30:00Z")
        self.assertEqual(self.notices(), [])

    def test_stall_ignores_delivered_binding(self):
        self.add_issue(1304)
        self.binding(1304, status="已交付")
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T09:00:00Z")
        self.assertEqual(self.notices(), [])

    # #1334: 组长 recorded an engineer session / start card, but no binding of this endpoint appears.
    def session_record(self, number, when, what="已建工程师会话"):
        self.comment(number, f"组长｜Claude｜`local_lead`\n【组长 · #{number} {what}】\n\n{what}。", when)

    def test_unbound_reminder_once_after_thirty_minutes_of_session_record(self):
        self.add_issue(1304)
        self.session_record(1304, "2026-11-09T07:05:00Z")
        self.tick("2026-11-09T07:05:00Z")
        self.tick("2026-11-09T07:34:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T07:35:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("#1304", text)
        self.assertIn("未绑定提醒｜已建工程师会话 30 分钟仍没有绑定", text)
        self.assertIn("按 #1339 与 rule/roles/dispatcher.md 写【唤醒异常】，不要重复建会话", text)
        self.tick("2026-11-09T07:40:00Z")
        self.tick("2026-11-09T09:00:00Z")
        self.assertEqual(self.notices(), [])

    def test_unbound_reminder_counts_start_card_record(self):
        self.add_issue(1304)
        self.session_record(1304, "2026-11-09T07:00:00Z", "已留启动卡片")
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:45:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("未绑定提醒｜已留启动卡片 45 分钟仍没有绑定", text)

    def test_unbound_reminder_not_sent_once_bound_or_without_record(self):
        self.add_issue(1304)
        self.add_issue(1305, dispatch_id=901)
        self.session_record(1304, "2026-11-09T07:00:00Z")
        self.binding(1304, status="等大副", when="2026-11-09T07:20:00Z")
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T09:00:00Z")
        self.assertEqual(self.notices(), [])

    def test_unbound_reminder_again_after_new_session_record(self):  # #1334 A5: card, then session, still unbound
        self.add_issue(1304)
        self.session_record(1304, "2026-11-09T07:00:00Z", "已留启动卡片")
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:30:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("未绑定提醒｜已留启动卡片 30 分钟仍没有绑定", text)
        self.session_record(1304, "2026-11-09T07:40:00Z")
        self.tick("2026-11-09T07:40:00Z")
        self.tick("2026-11-09T08:09:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T08:10:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("未绑定提醒｜已建工程师会话 30 分钟仍没有绑定", text)
        self.tick("2026-11-09T09:30:00Z")
        self.assertEqual(self.notices(), [])

    def test_unbound_reminder_ignores_wake_exception_comment(self):  # its 【唤醒异常】 is the answer, not a new record
        self.add_issue(1304)
        self.session_record(1304, "2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:30:00Z")
        self.waiter_takes_all()
        self.comment(1304, "组长｜Claude｜`local_lead`\n【组长 · #1304 唤醒异常】\n"
                           "【唤醒异常】已建工程师会话 30 分钟仍没有绑定", "2026-11-09T07:35:00Z")
        self.tick("2026-11-09T07:35:00Z")
        self.tick("2026-11-09T08:30:00Z")
        self.assertEqual(self.notices(), [])

    def test_unbound_reminder_restarts_on_new_dispatch_version(self):
        self.add_issue(1304)
        self.session_record(1304, "2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:30:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("未绑定提醒｜已建工程师会话 30 分钟", text)
        dispatch = json.dumps({"version": "v2", "endpoint": watch.ROUTE_CONFIGS["claude"]["endpoint"], "first_mate_session_id": "lead"})
        self.comments["1304"].append({"id": 901, "created_at": "2026-11-09T07:40:00Z",
                                      "updated_at": "2026-11-09T07:40:00Z",
                                      "body": f"派单\n```agent-waker-dispatch\n{dispatch}\n```"})
        self.issues[0]["body"] = "正文\n```agent-waker-pointer\n{\"version\":\"v2\",\"comment_id\":901}\n```"
        self.tick("2026-11-09T07:40:00Z")
        [text] = self.waiter_takes_all()  # 新单 for v2, no reminder yet
        self.assertNotIn("未绑定提醒", text)
        self.tick("2026-11-09T08:09:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T08:10:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("未绑定提醒｜已建工程师会话 30 分钟仍没有绑定", text)


    def test_reassignment_away_is_reported(self):
        self.add_issue(1304)
        self.tick()
        self.issues[0]["labels"] = []  # still open, no longer managed here
        self.tick()
        [notice] = self.notices()
        self.assertIn("不再派给本执行端", notice.read_text(encoding="utf-8"))

    def test_missing_notice_and_receipt_holds_until_resolved(self):
        self.tick()
        self.add_issue(1304)
        self.tick()
        [notice] = self.notices()
        notice.unlink()
        self.tick()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        batch = state["claude"]["pending"]["id"]
        self.assertNotIn("awaiting_waiter", state["claude"]["pending"])
        self.comment(1304, "新留言")
        self.tick()
        self.assertEqual(self.notices(), [])
        tick_compat(self.path, resolution=("claude_unsent", batch))
        self.tick()
        self.assertEqual(len(self.notices()), 1)

    def test_claude_failure_does_not_block_codex_and_agy(self):
        deliver, deliver_agy = Mock(return_value="r"), Mock(return_value="d")
        tick_compat(self.path, snapshot=lambda: msnap(), snapshot_agy=lambda: msnap("1302"),
                   deliver=deliver, deliver_agy=deliver_agy)
        self.add_issue(1304)
        tick_compat(self.path, snapshot_claude=lambda: self.collect())
        self.comment(1304, "新留言")
        broken = Mock(side_effect=OSError("disk full"))
        with self.assertRaisesRegex(OSError, "disk full"):
            tick_compat(self.path, snapshot=lambda: msnap(triggers=("x",)),
                       snapshot_agy=lambda: msnap("1302", triggers=("x",)),
                       snapshot_claude=lambda: self.collect(),
                       deliver=deliver, deliver_agy=deliver_agy, deliver_claude=broken)
        deliver.assert_called_once()
        deliver_agy.assert_called_once()

    def test_waiter_alive_checks_without_signalling(self):
        self.inbox.mkdir()
        (self.inbox / "waiter.pid").write_text(str(watch.os.getpid()), encoding="utf-8")
        self.assertTrue(watch.claude_waiter_alive(self.inbox))
        (self.inbox / "waiter.pid").write_text("not-a-pid", encoding="utf-8")
        self.assertFalse(watch.claude_waiter_alive(self.inbox))


    def test_waiter_receipt_records_when_the_notice_was_written(self):
        self.add_issue(1304)
        self.tick(now="2026-11-09T07:00:00Z")
        self.comment(1304, "人类留言")
        self.tick(now="2026-11-09T07:02:00Z")
        self.waiter_takes_all()
        self.tick(now="2026-11-09T07:04:00Z")
        state = json.loads(self.path.read_text(encoding="utf-8"))["claude"]
        self.assertEqual(state["last_delivery"]["written_at"], "2026-11-09T07:02:00Z")

LEAD = "local_lead-on-duty"


def duty_body(session=LEAD):
    return ("## 当前在岗大副\n| 会话 ID | 软件 | 电脑 |\n|---|---|---|\n"
            f"| `{session}` | Claude | PC |\n\n## 执行端名册\n| 编号 |\n|---|\n| `x` |\n")


class LeadWatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        watch.configure(make_config(root))
        self.path = root / "state.json"
        self.inbox = root / "first-mate"
        self.duty = duty_body()
        self.issues = []
        self.comments = {}
        self.next_id = 2000

    def register(self, session=LEAD):
        self.inbox.mkdir(parents=True, exist_ok=True)
        (self.inbox / "session.txt").write_text(session, encoding="utf-8")

    def test_codex_lead_queues_to_registered_on_duty_session(self):
        self.register()
        (self.inbox / "codex-session.txt").write_text(LEAD, encoding="utf-8")
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "人类留言")
        desktop = Path(r"C:\Program Files\WindowsApps\OpenAI.Codex\app\resources\codex.exe")
        result = Mock(returncode=0, stdout=b"Queued message 01234567-89ab-cdef-0123-456789abcdef for thread test\n", stderr=b"")
        with (patch.object(watch, "resolve_desktop_codex", return_value=desktop),
              patch.object(watch, "run_command", return_value=result) as run):
            self.tick()
        args = run.call_args.args[0]
        self.assertEqual(args[:5], [desktop, "queue", "--resume", "--thread", LEAD])
        self.assertEqual(args[5], "--message")
        self.assertNotIn("--remote", args)
        self.assertEqual(self.notices(), [])
        self.assertEqual(self.lead_state()["last_delivery"]["receipt"], "01234567-89ab-cdef-0123-456789abcdef")

    def test_stale_codex_marker_uses_notice_delivery(self):
        self.register()
        (self.inbox / "codex-session.txt").write_text("local_old-lead", encoding="utf-8")
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "人类留言")
        with patch.object(watch, "run_command") as run:
            self.tick()
        run.assert_not_called()
        self.assertEqual(len(self.notices()), 1)

    def test_codex_queue_failure_holds_lead_batch(self):
        self.register()
        (self.inbox / "codex-session.txt").write_text(LEAD, encoding="utf-8")
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "人类留言")
        desktop = Path(r"C:\Program Files\WindowsApps\OpenAI.Codex\app\resources\codex.exe")
        result = Mock(returncode=1, stdout=b"", stderr=b"queue unavailable")
        with (patch.object(watch, "resolve_desktop_codex", return_value=desktop),
              patch.object(watch, "run_command", return_value=result)):
            with self.assertRaisesRegex(RuntimeError, "queue exit 1"):
                self.tick()
        self.assertIn("pending", self.lead_state())
        self.assertNotIn("last_delivery", self.lead_state())
        self.assertEqual(self.notices(), [])

    def test_registration_change_during_delivery_does_not_queue_other_session(self):
        self.register()
        (self.inbox / "codex-session.txt").write_text("local_new-lead", encoding="utf-8")
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "人类留言")
        with patch.object(watch, "first_mate_registered", side_effect=[LEAD, "local_new-lead"]), \
                patch.object(watch, "run_command") as run:
            with self.assertRaisesRegex(RuntimeError, "registration changed"):
                self.tick()
        run.assert_not_called()
        self.assertIn("pending", self.lead_state())

    def test_codex_marker_read_error_is_not_treated_as_missing(self):
        self.register()
        marker = self.inbox / "codex-session.txt"
        marker.write_text(LEAD, encoding="utf-8")
        original = Path.read_text

        def read(path, *args, **kwargs):
            if path == marker:
                raise PermissionError("marker denied")
            return original(path, *args, **kwargs)

        with patch.object(Path, "read_text", read), self.assertRaisesRegex(PermissionError, "marker denied"):
            watch.deliver_first_mate("message", LEAD)

    def test_registration_read_error_preserves_lead_baseline(self):
        self.register()
        self.add_issue(1304)
        self.tick()
        baseline = self.lead_state()["baseline"]
        self.comment(1304, "人类留言")
        session = self.inbox / "session.txt"
        original = Path.read_text

        def read(path, *args, **kwargs):
            if path == session:
                raise PermissionError("registration denied")
            return original(path, *args, **kwargs)

        with patch.object(Path, "read_text", read), self.assertRaisesRegex(PermissionError, "registration denied"):
            self.tick()
        self.assertEqual(self.lead_state()["baseline"], baseline)
        self.assertNotIn("pending", self.lead_state())

    def add_issue(self, number, labels=("新轨",), endpoint=watch.ROUTE_CONFIGS["claude"]["endpoint"], dispatch_id=900):
        body = f"正文\n```agent-waker-pointer\n{{\"version\":\"v1\",\"comment_id\":{dispatch_id}}}\n```"
        self.issues.append({"number": number, "state": "open", "body": body, "updated_at": TIME,
                            "labels": [{"name": n} for n in labels]})
        dispatch = json.dumps({"version": "v1", "endpoint": endpoint, "first_mate_session_id": LEAD})
        self.comments[str(number)] = [{"id": dispatch_id, "created_at": TIME, "updated_at": TIME,
                                       "body": f"大副｜Claude｜`{LEAD}`\n派单\n```agent-waker-dispatch\n{dispatch}\n```"}]

    def comment(self, number, body, when=TIME):
        self.next_id += 1
        item = {"id": self.next_id, "created_at": when, "updated_at": when, "body": body}
        self.comments.setdefault(str(number), []).append(item)
        return item

    def binding_body(self, status="进行中", endpoint=watch.ROUTE_CONFIGS["claude"]["endpoint"], **extra):
        data = json.dumps({"endpoint": endpoint, "session_id": "local_engineer",
                           "confirmed_version": "v1", "status": status, **extra})
        return f"工程师｜Claude｜`local_engineer`\n```agent-waker-binding\n{data}\n```"

    def pages(self, url):
        if url.endswith("/issues?state=open&per_page=100"):
            return list(self.issues)
        match = re.search(r"/issues/(\d+)/comments\?per_page=100$", url)
        if match:
            return list(self.comments.get(match[1], []))
        raise AssertionError(url)

    def get_issue(self, number):
        self.assertEqual(str(number), watch.DUTY_ISSUE)
        return {"number": 1339, "state": "open", "body": self.duty, "labels": []}

    def collect(self):
        return watch.collect_first_mate(pages=self.pages, get_issue=self.get_issue)

    def tick(self, now="2026-11-09T07:00:00Z"):
        with patch.object(watch, "utc_now", return_value=now):
            tick_compat(self.path, snapshot_lead=self.collect)

    def notices(self):
        return sorted(self.inbox.glob("notice-*.txt"))

    def take(self):
        texts = []
        for notice in self.notices():
            target = self.inbox / "delivered" / notice.name
            notice.replace(target)
            texts.append(target.read_text(encoding="utf-8"))
        return texts

    def lead_state(self):
        return json.loads(self.path.read_text(encoding="utf-8")).get("first_mate", {})

    # A1
    def test_on_duty_session_read_from_1339_table(self):
        self.assertEqual(watch.on_duty_session(duty_body("local_abc")), "local_abc")
        for broken in ("", "## 当前在岗大副\n| 会话 ID |\n|---|\n",
                       "## 当前在岗大副\n| 会话 ID |\n|---|\n| `a` |\n| `b` |\n"):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                watch.on_duty_session(broken)

    def test_delivers_only_when_registration_matches_on_duty(self):
        self.add_issue(1304)
        self.tick()
        for registered in (None, "local_someone-else"):
            with self.subTest(registered=registered):
                if registered:
                    self.register(registered)
                self.comment(1304, f"工程师｜Claude｜`local_engineer`\n进度 {registered}")
                with self.assertLogs(level="INFO") as logs:
                    self.tick()
                self.assertEqual(self.notices(), [])
                self.assertNotIn("pending", self.lead_state())
                skip = [line for line in logs.output if "SKIP [first_mate]" in line]
                self.assertEqual(len(skip), 1)
                self.assertIn(f"on_duty={LEAD}", skip[0])
        self.register()
        self.tick()
        self.assertEqual(self.notices(), [], "skipped changes must not pile up")
        self.comment(1304, self.binding_body("已交付"))  # #1330: an engineer's plain report no longer wakes
        self.tick()
        self.assertEqual(len(self.notices()), 1)

    def test_shift_change_needs_no_code_change_and_old_lead_comments_not_replayed(self):
        self.register()
        self.add_issue(1304)
        self.comment(1304, "人类留言")
        self.tick()
        self.duty = duty_body("local_new-lead")
        self.register("local_new-lead")
        self.tick()
        [handover] = self.take()  # #1357 R7: shift change sends one on-duty notice, still does not replay old comments
        self.assertIn("你已在岗，先读 #1339 最新的交接记录再处理", handover)
        self.assertNotIn("#1304", handover)
        self.tick()
        self.assertEqual(self.notices(), [])
        self.comment(1304, f"大副｜Claude｜`{LEAD}`\n【大副 · 旧班补充】")
        self.comment(1304, "大副｜Claude｜`local_new-lead`\n【大副 · 本人】")
        self.tick()
        self.assertEqual(self.notices(), [])  # #1330: a role-line comment on a managed Issue does not wake
        self.comment(1339, f"大副｜Claude｜`{LEAD}`\n【大副 · 交班】")
        self.tick()
        [text] = self.take()
        self.assertEqual(text.count("\n#1339  "), 1)
        self.assertNotIn("#1304", text)
        self.assertIn("#1339  2026-11-09 15:00:00 新评论\n", text)

    # A2
    def test_first_run_only_baselines_history(self):
        self.register()
        self.add_issue(1304)
        self.comment(1304, "历史评论")
        self.comment(1339, "历史评论")
        self.tick()
        self.assertEqual(self.notices(), [])
        self.assertIn("baseline", self.lead_state())

    def test_new_and_edited_comments_from_others_wake_one_line_per_issue(self):
        self.register()
        self.add_issue(1304)
        edited = self.comment(1304, self.binding_body())
        self.tick()
        self.comment(1304, "工程师｜Claude｜`local_engineer`\n进度", "2026-11-09T07:05:00Z")
        edited["updated_at"] = "2026-11-09T07:06:00Z"
        edited["body"] = self.binding_body("等大副")
        self.comment(1339, "组长｜Claude｜`local_x`\n【组长 · 接入】", "2026-11-09T07:07:00Z")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:05:00 新评论 / 2026-11-09 15:06:00 评论修改\n", text)  # #1335: 进度 wakes
        self.assertIn("#1339  2026-11-09 15:07:00 新评论", text)
        self.assertEqual(text.count("#1304"), 1)

    def test_own_comments_and_claims_do_not_wake_but_claim_turned_binding_does(self):
        self.register()
        self.add_issue(1304)
        self.tick()
        self.comment(1304, f"大副｜Claude｜`{LEAD}`\n【大副 · 补充】")
        self.comment(1339, f"大副｜Claude｜`{LEAD}`\n【大副 · 致 test-host-claude】")
        claim = self.comment(1304, "认领｜test-host-claude｜local_engineer")
        self.tick()
        self.assertEqual(self.notices(), [])
        own = self.comments["1304"][1]
        own["updated_at"], own["body"] = "2026-11-09T07:03:00Z", own["body"] + "（改）"
        self.tick()
        self.assertEqual(self.notices(), [])
        claim["updated_at"], claim["body"] = "2026-11-09T07:04:00Z", self.binding_body("等大副")  # #1330
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:04:00 评论修改", text)

    def test_untracked_and_closed_issues(self):
        self.register()
        self.add_issue(1304)
        self.add_issue(1305, labels=("agent:codex",))
        self.tick()
        self.comment(1305, "人类留言")
        self.tick()
        self.assertEqual(self.notices(), [])
        self.issues = [i for i in self.issues if i["number"] != 1304]
        self.comment(1304, "关单后评论")
        self.tick()
        self.assertEqual(self.notices(), [])
        self.assertNotIn("1304", self.lead_state()["baseline"]["issues"])

    def test_stall_reminds_once_for_running_binding_of_current_dispatch(self):
        self.register()
        self.add_issue(1304)
        self.comment(1304, self.binding_body(), "2026-11-09T07:00:00Z")
        self.add_issue(1305, endpoint="test-host-codex", dispatch_id=901)
        self.comment(1305, self.binding_body(), "2026-11-09T07:00:00Z")  # binding of a former endpoint
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:29:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T07:30:00Z")
        [text] = self.take()
        self.assertIn("#1304", text)
        self.assertNotIn("#1305", text)
        self.assertIn("会话 local_engineer 进行中已 30 分钟无动静", text)
        self.tick("2026-11-09T07:31:00Z")
        self.tick("2026-11-09T08:30:00Z")
        self.assertEqual(self.notices(), [])

    def waiting_issue(self, number=1304, due="2026-11-09T16:00:00+08:00", **kwargs):
        self.add_issue(number, **kwargs)
        return self.comment(number, self.binding_body("等到点", next_wake_at=due))

    # Windows Codex: use immutable GitHub timestamps, a temporary state file and a fake lead queue.
    codex_endpoint = "test-host-codex"
    codex_due = "2026-11-09T10:00:00+08:00"

    def codex_order(self, number, due=None, endpoint=codex_endpoint):
        self.add_issue(number, endpoint=endpoint)
        source = self.comments[str(number)][0]
        source.update(created_at="2026-11-09T01:00:00Z", updated_at="2026-11-09T01:00:00Z")
        if due:
            return self.comment(number, self.binding_body("等到点", endpoint, next_wake_at=due),
                                "2026-11-09T01:01:00Z")
        return source

    def codex_tick(self, at, platform="win32", **kwargs):
        with (patch.object(watch.sys, "platform", platform),
              patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z")):
            tick_compat(self.path, snapshot_lead=self.collect, deliver_lead=self.queue, **kwargs)

    def codex_checks(self):
        return [(int(re.search(r"#(\d+) ", line)[1]), recipient, line)
                for (message, recipient), _ in self.queue.call_args_list
                for line in message.splitlines() if "未见响应，请核查" in line]

    def register_codex(self, session=LEAD):
        self.register(session)
        (self.inbox / "codex-session.txt").write_text(session, encoding="utf-8")

    def codex_start(self):
        self.register_codex()
        self.queue = Mock(return_value="queued")
        return watch.ROUTE_CONFIGS["codex"]["session_id"]

    def one_codex_check(self):
        checks = self.codex_checks()
        self.assertEqual(len(checks), 1, checks)
        return checks[0]

    def test_codex_check_v2_first_eligible(self):
        self.register()
        self.queue = Mock(return_value="queued")
        self.codex_order(1304)
        self.codex_order(1305, self.codex_due)
        self.codex_tick("01:50:00")
        self.register_codex()
        self.codex_tick("02:20:00")
        self.assertEqual(self.one_codex_check()[0], 1305)
        (self.inbox / "codex-session.txt").unlink()
        self.codex_tick("02:30:00")
        self.register_codex()
        self.codex_tick("02:35:00")
        self.codex_tick("02:39:59")
        self.assertEqual(self.one_codex_check()[0], 1305)
        self.codex_tick("02:40:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1305, 1304])
        self.assertIn("10:20:00", self.codex_checks()[-1][2])

    def test_codex_check_v2_actual_routes(self):
        self.codex_start()
        self.codex_order(1304)
        self.codex_order(1305, self.codex_due)
        route = watch.ROUTE_CONFIGS["codex"]
        queue, file = "codex_queue", "claude_waiter"
        for i, (dispatcher, marker, column, backup, expected) in enumerate((
            (queue, LEAD, None, None, queue), (queue, "former", None, None, file),
            (file, LEAD, None, None, queue), (file, "former", None, None, file),
            (queue, LEAD, file, None, file), (queue, "former", queue, None, queue),
            (queue, LEAD, queue, "antigravity_relay", file), (queue, "former", file, queue, queue),
        )):
            def collect():
                snap = self.collect()
                if backup:
                    snap["backups"] = [{"endpoint": "test-backup", "session_id": LEAD, "delivery": backup}]
                return snap

            with (self.subTest(i=i), patch.object(watch.sys, "platform", "win32"),
                  patch.object(watch, "PROJECT_NAME", "alpha"), patch.object(watch, "enqueue_thread", self.queue),
                  patch.object(watch, "ROUTE_CONFIGS", {"codex": dict(route, delivery=dispatcher)})):
                self.path = self.inbox.parent / f"case-{i}.json"
                self.take()
                self.queue.reset_mock()
                self.duty = ("## 当前在岗大副\n| 会话 ID | 软件 | 投递方式 |\n|---|---|---|\n"
                             f"| {LEAD} | Codex | {column or '-'} |\n")
                (self.inbox / "codex-session.txt").write_text(marker, encoding="utf-8")
                both = dispatcher == expected == queue
                for at in ("02:00:00", "02:20:00", "02:59:59", "03:00:00"):
                    with patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z"):
                        watch.tick(self.path, snapshot_first_mate=collect)
                    if at == "02:59:59":
                        self.assertEqual(self.notices(), [])
                        self.assertEqual(self.queue.call_count, int(both))
                files = self.take()
                self.assertEqual(len(files), int(expected == file))
                self.assertEqual(self.queue.call_count, int(expected == queue))
                self.assertEqual(len(self.codex_checks()), 2 if both else 0)
                self.assertEqual((str(files) + str(self.queue.call_args_list)).count("仍在等到点"), int(not both))

    def test_codex_check_v2_route_switch(self):
        self.codex_start()
        binding = self.codex_order(1304, self.codex_due)
        original = binding["body"]
        marker = self.inbox / "codex-session.txt"
        for start_queue, handover in ((True, False), (True, True), (False, False), (False, True)):
            with (self.subTest(queue=start_queue, handover=handover),
                  patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue)):
                self.path = self.inbox.parent / f"{start_queue}-{handover}.json"
                self.take()
                self.queue.reset_mock()
                self.duty = duty_body()
                self.register_codex()
                if not start_queue:
                    marker.unlink()
                self.issues[0]["body"] = self.issues[0]["body"].replace("901", "900").replace("v2", "v1")
                self.comments["1304"] = self.comments["1304"][:2]
                binding["body"] = original
                self.tick("2026-11-09T01:59:00Z")
                self.tick("2026-11-09T02:20:00Z")
                self.assertEqual(len(self.codex_checks()), int(start_queue))
                if not start_queue:
                    self.tick("2026-11-09T03:00:00Z")
                files = self.take()
                self.assertEqual(str(files).count("仍在等到点"), int(not start_queue))
                if handover:
                    self.codex_handover(1304)
                    binding["body"] = original.replace("v1", "v2")
                else:
                    self.register_codex()
                if start_queue:
                    marker.unlink()
                for at in ("03:01:00", "03:02:00", "04:00:00"):
                    self.tick(f"2026-11-09T{at}Z")
                    files += self.take()
                self.assertEqual(len(self.codex_checks()), int(start_queue))
                self.assertEqual((str(files) + str(self.queue.call_args_list)).count("仍在等到点"), int(not start_queue))

    def test_codex_check_v2_file_baseline(self):
        self.register()
        self.codex_order(1304, self.codex_due)
        self.codex_order(1305)
        with patch.object(watch.sys, "platform", "win32"):
            self.tick("2026-11-09T02:00:00Z")
            self.comment(1305, "留言", "2026-11-09T02:59:00Z")
            self.tick("2026-11-09T03:00:00Z")
            notice, = self.notices()
            self.assertIn("仍在等到点", notice.read_text(encoding="utf-8"))
            self.assertNotIn("未见响应，请核查", notice.read_text(encoding="utf-8"))
            self.assertEqual(set(self.lead_state()["pending"]["changes"]), {"1304", "1305"})
            self.comment(1305, "下一条", "2026-11-09T03:01:00Z")
            self.tick("2026-11-09T03:02:00Z")
            self.assertEqual(self.notices(), [notice])
            self.take()
            self.tick("2026-11-09T03:03:00Z")
            self.assertEqual(self.lead_state()["pending"]["issues"], ["1305"])
            self.duty = duty_body("local_next")
            self.register("local_next")
            self.tick("2026-11-09T03:04:00Z")
            pending = self.lead_state()["pending"]
            self.assertEqual(pending["recipient"], "local_next")
            self.assertEqual(set(pending["issues"]), {"1305", watch.DUTY_ISSUE})
            notice, = self.notices()
            failed = self.inbox / "failed" / notice.name
            failed.parent.mkdir(exist_ok=True)
            notice.replace(failed)
            self.tick("2026-11-09T03:05:00Z")
            self.assertNotIn("pending", self.lead_state())
            self.assertTrue(self.lead_state()["last_delivery"]["receipt"].startswith("failed:"))
            self.comment(1305, "恢复后的留言", "2026-11-09T03:06:00Z")
            self.tick("2026-11-09T03:07:00Z")
            self.assertEqual(self.lead_state()["pending"]["issues"], ["1305"])

    def test_codex_check_v2_old_ownership(self):
        self.codex_start()
        binding = self.codex_order(1304, self.codex_due)
        self.codex_order(1305)
        group = Mock(return_value="queued")

        def poll(at, platform="win32"):
            self.codex_tick(at, platform=platform, snapshot=self.codex_managers, deliver=group)

        poll("01:50:00", "darwin")
        self.register_codex("local_next")
        self.duty = duty_body("local_next")
        poll("01:55:00", "darwin")
        poll("01:59:00", "darwin")
        self.assertEqual(self.lead_state()["baseline"]["on_duty"], "local_next")
        group.reset_mock()
        for at in ("02:20:00", "02:21:00", "02:41:00"):
            poll(at)
        group.assert_not_called()
        self.assertEqual(self.codex_checks(), [])
        self.comment(1339, "大副｜Codex｜`local_next`\n【大副 · 致 test-host-codex】", "2026-11-09T02:41:10Z")
        poll("02:41:20")
        group.assert_called_once()
        self.assertIn("大副点名", group.call_args.args[0])
        self.assertNotIn("#1304 ", group.call_args.args[0])
        self.assertNotIn("#1305 ", group.call_args.args[0])
        self.codex_handover(1304)
        poll("02:42:00")
        self.assertEqual(self.codex_checks(), [])
        self.assertIn("#1304 ", group.call_args.args[0])
        self.assertNotIn("#1305 ", group.call_args.args[0])
        binding["body"] = binding["body"].replace("v1", "v2")
        poll("02:43:00")
        self.assertEqual(self.one_codex_check()[:2], (1304, "local_next"))

    def test_codex_check_v2_compat_change(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue):
            self.tick("2026-11-09T01:59:00Z")
            with patch.object(watch, "first_mate_codex", side_effect=[True, False]):
                self.tick("2026-11-09T02:20:00Z")
            self.assertEqual(self.notices(), [])
            self.queue.assert_not_called()
            self.assertNotIn("pending", self.lead_state())
            self.assertNotIn("codex_notified", self.lead_state()["baseline"])
            self.tick("2026-11-09T02:21:00Z")
            self.assertEqual(self.one_codex_check()[0], 1304)

    def test_codex_check_v2_unreadable_marker(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        group = Mock(return_value="queued")
        self.codex_tick("01:59:00", snapshot=self.codex_managers, deliver=group)
        with patch.object(watch, "first_mate_codex", side_effect=PermissionError("locked")):
            self.codex_tick("02:20:00", snapshot=self.codex_managers, deliver=group)
        self.assertIn("到点（next_wake_at）", group.call_args.args[0])
        self.assertFalse(self.codex_checks())
        self.codex_tick("02:21:00", snapshot=self.codex_managers, deliver=group)
        self.assertEqual(self.one_codex_check()[0], 1304)

    def test_codex_check_v2_paused_after_queue(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        self.codex_tick("02:00:00")
        self.codex_tick("02:20:00")
        self.assertEqual(self.one_codex_check()[0], 1304)
        issue = self.issues[0]
        issue["body"] = issue["body"].replace("{", '{"state":"等负责人",')
        self.codex_tick("02:21:00")
        self.codex_tick("02:22:00")
        self.assertEqual(self.one_codex_check()[0], 1304)
        self.assertNotIn("codex_check", self.lead_state()["baseline"]["issues"]["1304"])

    def test_codex_check_111_f1_confirmed_handover(self):
        self.codex_start()
        bindings = {}
        for n, status in enumerate(("进行中", "等到点", "等到点", "等大副", "等负责人", "已交付"), 1300):
            b = bindings[n] = self.codex_order(n, self.codex_due)
            if status != "等到点":
                b["body"] = self.binding_body(status, self.codex_endpoint)
        pointer = self.issues[1]["body"]
        paused = pointer.replace("{", '{"state":"等负责人",')
        group = Mock(return_value="queued")

        def poll(at):
            self.codex_tick(at, snapshot=self.codex_managers, deliver=group)

        for project in (None, "alpha"):
            with self.subTest(project=project):
                self.path = self.inbox.parent / f"handover-{project}.json"
                self.queue.reset_mock()
                self.duty = duty_body()
                self.register()
                (self.inbox / "codex-session.txt").unlink()
                self.issues[1]["body"] = paused
                original = [b["body"] for b in bindings.values()]
                poll("01:50:00")
                self.register_codex("local_next")
                self.duty = duty_body("local_next")
                group.reset_mock()
                with patch.object(watch, "PROJECT_NAME", project):
                    poll("01:55:00")
                    tracked = json.loads(self.path.read_bytes())["codex"]["baseline"]["issues"]
                    self.issues[1]["body"] = pointer
                    for b in bindings.values():
                        b["body"] = self.binding_body("等到点", self.codex_endpoint, next_wake_at=self.codex_due)
                    poll("02:20:00")
                    poll("02:21:00")
                for (n, b), body in zip(bindings.items(), original):
                    b["body"] = body
                    with self.subTest(number=n):
                        self.assertIn(str(n), tracked)
                        self.assertEqual(str(group.call_args_list).count(f"#{n}  2026-11-09 10:00:00 到点"), 1)
                        self.assertEqual([(i, r) for i, r, _ in self.codex_checks() if i == n], [(n, "local_next")])

    def test_codex_check_111_f1_dispatch_mismatch(self):
        self.register()
        self.queue = Mock(return_value="queued")
        group = Mock(return_value="queued")
        for n in (1304, 1305, 1306):
            self.codex_order(n, self.codex_due)
        self.codex_tick("01:50:00", snapshot=self.codex_managers, deliver=group)
        self.duty = duty_body("local_next")
        self.register_codex("local_next")
        # Same v1, time and worker but a different dispatch, or no longer confirmed.
        self.issues[0]["body"] = self.issues[0]["body"].replace("900", "901")
        self.comments["1304"][0]["id"] = 901
        b = self.comments["1305"][1]
        b["body"] = b["body"].replace("v1", "v2")
        for at in ("01:55:00", "02:20:00", "02:21:00"):
            self.codex_tick(at, snapshot=self.codex_managers, deliver=group)
        self.assertEqual(self.one_codex_check()[0], 1306)
        for n in (1304, 1305):
            self.assertNotIn(f"#{n} ", str(group.call_args_list))

    def test_codex_check_111_f2_late_first_due_poll(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        self.codex_tick("01:59:00")
        self.assertFalse(self.queue.called)
        for at in ("03:05:00", "03:06:00"):
            self.codex_tick(at)
            n, recipient, text = self.one_codex_check()
            self.assertEqual((n, recipient), (1304, LEAD))
            self.assertIn("65 分钟", text)
            self.assertNotIn("仍在等到点", str(self.queue.call_args_list))

    def test_codex_check_112_f1_action_scope(self):
        leader = self.codex_start()
        manager = f"组长｜Codex｜`{leader}`"
        worker = "工程师｜Codex｜`local_engineer`"
        positive = "已接手今天 10:00 约定的复核"
        cases = (
            (worker, positive, "尚未处理上游的数据缺口，下一步查原记录。", 0),
            (worker, "复核", "尚未处理其他单。\n" + positive, 0),
            (manager, "今天 10:00 到点已转发", "未处理上游的异常。", 0),
            (worker, "复核", "未接手今天 10:00 约定的复核。", 1),
            (worker, "复核", "已接手今天 09:00 约定的复核。", 1),
            (worker, "补记上一轮", positive, 1),
            (worker, "进展", "尚未处理上游的数据缺口。", 1),
        )
        for n, (header, title, body, _) in enumerate(cases, 1300):
            self.codex_order(n, self.codex_due)
            role = header.split("｜")[0]
            self.comment(n, f"{header}\n【{role} · #{n} {title}】\n{body}", "2026-11-09T02:11:00Z")
        self.codex_tick("02:12:00")
        self.codex_tick("02:20:00")
        numbers = [n for n, _, _ in self.codex_checks()]
        for n, (*_, expected) in enumerate(cases, 1300):
            with self.subTest(number=n):
                self.assertEqual(numbers.count(n), expected)

    def test_codex_check_112_f2_ordinary_route_change(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue):
            self.tick("2026-11-09T01:59:00Z")
            self.comment(1304, "普通留言", "2026-11-09T02:01:00Z")
            with patch.object(watch, "first_mate_codex", side_effect=[True, False, False]):
                self.tick("2026-11-09T02:02:00Z")
            self.queue.assert_not_called()
            self.assertTrue(self.lead_state()["pending"]["awaiting_waiter"])
            text, = self.take()
            self.assertIn("#1304  2026-11-09 10:01:00 新评论", text)
            self.assertNotIn("未见响应，请核查", text)
            self.comment(1304, "与核查同批", "2026-11-09T02:19:00Z")
            with patch.object(watch, "first_mate_codex", side_effect=[True, False, False]):
                self.tick("2026-11-09T02:20:00Z")
            text, = self.take()
            self.assertIn("#1304  2026-11-09 10:19:00 新评论", text)
            self.assertNotIn("未见响应，请核查", text)
            self.queue.assert_not_called()
            self.tick("2026-11-09T02:21:00Z")
            self.assertEqual(self.one_codex_check()[0], 1304)

    def test_codex_check_112_f3_original_route_dedup(self):
        self.register()
        self.codex_order(1304, self.codex_due)
        queue = Mock(return_value="queued")
        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", queue):
            self.tick("2026-11-09T01:59:00Z")
            self.tick("2026-11-09T03:00:00Z")
            text, = self.take()
            self.assertIn("仍在等到点", text)
            self.tick("2026-11-09T03:01:00Z")
            self.register_codex()
            self.issues[0]["body"] = self.issues[0]["body"].replace("900", "901").replace("v1", "v2")
            source = self.comments["1304"][0]["body"]
            self.comment(1304, source.replace(self.codex_endpoint, "test-host-claude").replace("v1", "v2"),
                         "2026-11-09T03:02:00Z")["id"] = 901
            self.comment(1304, self.binding_body("等到点", next_wake_at=self.codex_due, confirmed_version="v2")
                         .replace("local_engineer", "worker_b"), "2026-11-09T03:02:30Z")
            self.tick("2026-11-09T03:03:00Z")
            self.tick("2026-11-09T04:03:00Z")
            self.assertNotIn("仍在等到点", str(queue.call_args_list))
            self.assertNotIn("未见响应，请核查", str(queue.call_args_list))

    def test_codex_check_112_f3_confirmed_before_switch(self):
        for intermediate in (False, True):
            with (self.subTest(intermediate=intermediate), patch.object(watch.sys, "platform", "win32"),
                  patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                self.queue = queue
                self.path = self.inbox.parent / f"switch-{intermediate}.json"
                self.issues.clear()
                self.register()
                (self.inbox / "codex-session.txt").unlink(missing_ok=True)
                old = self.codex_order(1304, self.codex_due)
                self.codex_order(1305, self.codex_due)
                self.tick("2026-11-09T01:59:00Z")
                self.tick("2026-11-09T03:00:00Z")
                self.assertEqual(str(self.take()).count("仍在等到点"), 2)
                self.comment(1304, "覆盖上批回执", "2026-11-09T03:01:00Z")
                self.tick("2026-11-09T03:01:00Z")
                self.take()
                self.tick("2026-11-09T03:01:30Z")
                self.assertNotIn("仍在等到点", str(self.lead_state()["last_delivery"]))
                self.comment(1304, old["body"].replace("local_engineer", "worker_b"), "2026-11-09T03:02:00Z")
                if intermediate:
                    self.comment(1304, "另一个普通批次", "2026-11-09T03:02:01Z")
                    self.tick("2026-11-09T03:02:10Z")
                    self.assertEqual(len(self.take()), 1)
                    self.tick("2026-11-09T03:02:20Z")
                self.register_codex()
                self.tick("2026-11-09T03:03:00Z")
                self.tick("2026-11-09T03:04:00Z")
                self.assertIn("worker_b", self.one_codex_check()[2])

    def test_codex_check_112_f4_manager_binding_history(self):
        self.register()
        for n in (1304, 1305, 1306, 1307):
            self.codex_order(n)
        group = Mock(return_value="queued")
        self.queue = Mock(return_value="queued")

        def poll(at):
            with patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z"):
                tick_compat(self.path, snapshot=self.codex_managers, deliver=group, snapshot_lead=self.collect)

        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue):
            poll("01:50:00")
            self.comment(1305, "文件在途", "2026-11-09T01:51:00Z")
            poll("01:51:00")
            for n in (1304, 1306):
                self.comment(n, self.binding_body(endpoint=self.codex_endpoint), "2026-11-09T01:52:00Z")
            self.comment(1307, self.binding_body(), "2026-11-09T01:52:00Z")
            poll("01:52:00")
            state = json.loads(self.path.read_bytes())
            self.assertIn("binding_comment", state["codex"]["baseline"]["issues"]["1304"])
            self.assertNotIn("bound", state["first_mate"]["baseline"]["issues"]["1304"])
            for n in (1304, 1306, 1307):
                self.comments[str(n)].pop()
            self.comments["1306"][0]["id"] = 901
            self.issues[2]["body"] = self.issues[2]["body"].replace("900", "901")
            self.assertEqual(len(self.take()), 1)
            self.register_codex()
            for at in ("02:00:00", "02:20:00", "02:21:00"):
                poll(at)
            self.assertEqual([n for n, _, _ in self.codex_checks()], [1305, 1306, 1307])

    def test_codex_check_113_f1_action_context(self):
        leader = self.codex_start()
        gm = f"组长｜Codex｜`{leader}`"
        worker = "工程师｜Codex｜`local_engineer`"
        due = "2026-11-09T09:00:00+08:00"
        action = "已接手今天 9:00 约定的复核"
        cases = (
            (None, gm, "上一轮处理记录", "已建工程师会话。", 1),
            (None, gm, "历史回执", "已留启动卡片。", 1),
            (None, gm, "上次处理记录", "首派已处理。", 1),
            (None, gm, "已建工程师会话", "", 0),
            (None, gm, "首派回执", "已留启动卡片。", 0),
            (None, gm, "本次与上轮对照", "本次已建工程师会话。", 0),
            (None, gm, "上一轮记录（非本次）", "已建工程师会话。", 1),
            (due, worker, "到点复核", action, 0),
            (due, worker, "今天 9:00 到点复核", action.replace("9:00", "09:00"), 0),
            (due, worker, "本次接手与上一轮结果", action + "。上轮尚未处理数据缺口。", 0),
            (due, worker, "本次接手与上一轮结果", "已接手今天 09:00 约定的复核。补记上轮结果。", 0),
            (due, gm, "上次进展及本轮回执", "今天 9:00 到点已转发。", 0),
            (due, gm, "上一轮处理记录", "今天 9:00 到点已转发。", 1),
            (due, worker, "上轮记录", action.replace("9:00", "09:00"), 1),
            (due, worker, "本次与上轮结果", "未接手今天 9:00 约定的复核。", 1),
            (due, worker, "本次与上轮结果", "上轮已接手今天 9:00 约定的复核。", 1),
            (due, worker, "进展", action.replace("9:00", "9:01"), 1),
            (due, worker, "进展", action.replace("9:00", "19:00"), 1),
            (due, worker, "进展", "明天再确认。", 1),
        )
        for n, (when, *_) in enumerate(cases, 1300):
            self.codex_order(n, when)
        self.codex_tick("01:05:00")
        for n, (_, sender, title, body, _) in enumerate(cases, 1300):
            self.comment(n, f"{sender}\r\n【{sender.split('｜')[0]} · #{n} {title}】\r\n{body}",
                         "2026-11-09T01:06:00Z")
        self.codex_tick("01:25:00")
        self.codex_tick("01:26:00")
        numbers = [n for n, _, _ in self.codex_checks()]
        for n, (_, _, title, body, expected) in enumerate(cases, 1300):
            with self.subTest(number=n, title=title, body=body):
                self.assertEqual(numbers.count(n), expected)

    def test_codex_check_113_f2_missing_latest_binding(self):
        self.register()
        self.queue = Mock(return_value="queued")
        self.codex_order(1300)  # never bound
        for n in (1301, 1302, 1303, 1304):
            self.codex_order(n, self.codex_due)
        self.codex_order(1305)
        self.codex_order(1306)
        self.codex_order(1307)
        group = Mock(return_value="queued")

        def poll(at):
            with patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z"):
                tick_compat(self.path, snapshot=self.codex_managers, deliver=group, snapshot_lead=self.collect)

        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue):
            poll("01:50:00")
            self.comment(1300, "文件在途", "2026-11-09T01:51:00Z")
            poll("01:51:00")
            new = self.binding_body("等到点", self.codex_endpoint, next_wake_at=self.codex_due)
            new = new.replace("local_engineer", "worker_b")
            for n in (1301, 1302, 1304, 1305, 1306, 1307):
                self.comment(n, new, "2026-11-09T01:52:00Z")
            poll("01:52:00")
            state = json.loads(self.path.read_bytes())
            mgr = state["codex"]["baseline"]["issues"]
            lead = state["first_mate"]["baseline"]["issues"]
            self.assertNotEqual(lead["1301"]["binding_comment"], mgr["1301"]["binding_comment"])
            # Legacy single-project snapshots contain the observed binding ID but no dispatch ID.
            for n in ("1304", "1305", "1306"):
                mgr[n].pop("bound_dispatch", None)
                mgr[n].pop("latest_binding", None)
            mgr["1306"]["info"]["version"] = "v2"
            watch.save(self.path, state)
            for n in (1301, 1304, 1305, 1306, 1307):
                self.comments[str(n)].pop()
            self.comments["1307"][0]["id"] = 901
            self.issues[7]["body"] = self.issues[7]["body"].replace("900", "901")
            self.assertEqual(len(self.take()), 1)
            self.register_codex()
            for at in ("02:00:00", "02:20:00", "02:21:00"):
                poll(at)
            checks = {n: line for n, _, line in self.codex_checks()}
            for n in (1301, 1304, 1305):
                with self.subTest(deleted=n):
                    self.assertNotIn(n, checks)
            self.assertIn("worker_b", checks[1302])
            self.assertIn("local_engineer", checks[1303])
            for n in (1300, 1306, 1307):
                self.assertIn("首派", checks[n])
            self.queue.reset_mock()
            self.comment(1301, new.replace("worker_b", "worker_c"), "2026-11-09T02:22:00Z")
            poll("02:23:00")
            self.assertIn("worker_c", self.one_codex_check()[2])

    def test_codex_check_113_f2_group_progress_while_held(self):
        self.register()
        self.queue = Mock(return_value="queued")
        group = Mock(return_value="queued")
        for n in (1301, 1302):
            self.codex_order(n, self.codex_due)
        self.codex_order(1303)

        def poll(at):
            with patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z"):
                tick_compat(self.path, snapshot=self.codex_managers, deliver=group, snapshot_lead=self.collect)

        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue):
            poll("01:50:00")
            self.comment(1303, "文件在途", "2026-11-09T01:51:00Z")
            poll("01:51:00")
            newer = self.binding_body("等到点", self.codex_endpoint, next_wake_at=self.codex_due)
            for n in (1301, 1302):
                self.comment(n, newer.replace("local_engineer", "worker_b"), "2026-11-09T01:52:00Z")
            poll("01:52:00")
            for n in (1301, 1302):
                self.comments[str(n)].pop()
            poll("01:53:00")  # the manager now sees A again, still before the switch
            old = self.comments["1302"][1]
            old.update(body=old["body"].replace("local_engineer", "worker_c"), updated_at="2026-11-09T01:54:00Z")
            self.comment(1302, "较晚的普通留言不改变绑定排序", "2026-11-09T01:55:00Z")
            poll("01:55:00")
            self.take()
            self.register_codex()
            for at in ("02:00:00", "02:20:00", "02:21:00"):
                poll(at)
            checks = {n: line for n, _, line in self.codex_checks()}
            self.assertNotIn(1301, checks)
            self.assertIn("worker_c", checks[1302])
            self.assertIn("首派", checks[1303])

    def test_codex_check_113_f3_routes_before_switch(self):
        route = watch.ROUTE_CONFIGS["codex"]
        for i, (dispatcher, lead, intermediate) in enumerate((
            ("claude_waiter", False, True), ("claude_waiter", False, False),
            ("codex_queue", False, True), ("codex_queue", False, False),
            ("claude_waiter", True, True), ("claude_waiter", True, False),
        )):
            with (self.subTest(dispatcher=dispatcher, lead=lead, intermediate=intermediate),
                  patch.object(watch.sys, "platform", "win32"),
                  patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                self.queue = queue
                self.path = self.inbox.parent / f"input-{i}.json"
                self.issues.clear()
                self.register_codex()
                if not lead:
                    (self.inbox / "codex-session.txt").unlink()
                old = self.codex_order(1304, self.codex_due)
                self.codex_order(1305, self.codex_due)
                with patch.object(watch, "ROUTE_CONFIGS", {"codex": dict(route, delivery=dispatcher)}):
                    self.tick("2026-11-09T01:59:00Z")
                    self.tick("2026-11-09T03:00:00Z")
                    self.assertEqual((str(self.take()) + str(queue.call_args_list)).count("仍在等到点"), 2)
                    self.tick("2026-11-09T03:01:00Z")
                    self.comment(1304, old["body"].replace("local_engineer", "worker_b"), "2026-11-09T03:02:00Z")
                    if intermediate:
                        self.comment(1305, "普通留言", "2026-11-09T03:02:30Z")
                        self.tick("2026-11-09T03:03:00Z")
                        self.take()
                        self.tick("2026-11-09T03:04:00Z")
                        self.assertNotIn("仍在等到点", str(self.lead_state()["last_delivery"]))
                self.register_codex()
                for at in ("03:05:00", "03:06:00", "04:05:00"):
                    self.tick(f"2026-11-09T{at}Z")
                n, _, text = self.one_codex_check()
                self.assertEqual(n, 1304)
                self.assertIn("worker_b", text)

    def test_codex_check_116_f1_action_clauses(self):
        leader = self.codex_start()
        worker = "工程师｜Codex｜`local_engineer`"
        group = f"组长｜Codex｜`{leader}`"
        take = "已接手今天 10:00 约定的复核"
        forward = "今天 10:00 到点已转发"
        mixed = "本次 10:00 到点复核及上一轮 09:00 结果"
        cases = (
            (worker, "复核", take + "。正在核对原记录。", 0),
            (worker, "复核", take + "，正在核对原记录。", 0),
            (group, "回执", forward + "。原会话正在检查。", 0),
            (group, "回执", forward + "，原会话正在检查。", 0),
            (worker, mixed, take + "。", 0),
            (group, "上一轮 09:00 结果与本次 10:00 转发", forward + ", 还在等后续结果。", 0),
            (worker, mixed, take.replace("10:00", "09:00"), 1),
            (worker, "复核", "尚未接手今天 10:00 约定的复核，正在核对。", 1),
            (worker, "复核", take + "，对吗？", 1),
            (worker, "举例", take + "，正在核对原记录。", 1),
            (worker.replace("local_engineer", "other"), "复核", take + "，正在核对原记录。", 1),
            (worker, "本次 09:00 与上一轮 10:00", take, 1),
            (worker, "复核", "上一轮记录，" + take, 1),
            (worker, "复核", take + "，指的是昨天那次。", 1),
            (worker, "复核", take + "，尚未处理上游的数据缺口。", 0),
            (group, "回执", "并未转发今天 10:00 到点通知，仍在等待。", 1),
            (worker, "复核", take + "，实际还没接手。", 1),
            (worker, "复核", take + "，并未处理上游的数据缺口。", 0),
            (group, "回执", forward + "，原工程师尚未接手。", 0),
            (group, "回执", forward + "，实际没有转发。", 1),
        )
        for n, (sender, title, body, _) in enumerate(cases, 1300):
            self.codex_order(n, self.codex_due)
            self.comment(n, f"{sender}\n【{sender.split('｜')[0]} · #{n} {title}】\n{body}",
                         "2026-11-09T02:11:00Z")
        self.codex_tick("02:12:00")
        self.codex_tick("02:20:00")
        self.codex_tick("02:21:00")
        counts = [n for n, _, _ in self.codex_checks()]
        for n, (_, title, body, expected) in enumerate(cases, 1300):
            with self.subTest(title=title, body=body):
                self.assertEqual(counts.count(n), expected)

    def test_codex_check_116_f2_lost_binding_block(self):
        self.register()
        self.queue = Mock(return_value="queued")
        group = Mock(return_value="queued")

        def poll(at, platform="win32"):
            with (patch.object(watch.sys, "platform", platform),
                  patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z")):
                tick_compat(self.path, snapshot=self.codex_managers, deliver=group, snapshot_lead=self.collect)

        with patch.object(watch, "enqueue_thread", self.queue):
            for platform in ("darwin", "win32"):  # original schema without latest_binding, then current
                self.path = self.inbox.parent / f"lost-{platform}.json"
                self.issues.clear()
                self.queue.reset_mock()
                (self.inbox / "codex-session.txt").unlink(missing_ok=True)
                for n in range(1300, 1306):
                    self.codex_order(n, self.codex_due if n < 1305 else None)
                poll("01:50:00", platform)
                self.comment(1304, "普通文件在途", "2026-11-09T01:51:00Z")
                poll("01:51:00", platform)
                body = self.binding_body("等到点", self.codex_endpoint, next_wake_at=self.codex_due)
                body = body.replace("local_engineer", "worker_b")
                bindings = {n: self.comment(n, body, "2026-11-09T01:52:00Z") for n in (1300, 1301, 1302, 1303, 1305)}
                poll("01:52:00", platform)
                mgr = json.loads(self.path.read_bytes())["codex"]["baseline"]["issues"]["1300"]
                self.assertEqual("latest_binding" in mgr, platform == "win32")
                self.assertEqual(mgr["binding_comment"], str(bindings[1300]["id"]))
                for n in (1300, 1305):
                    bindings[n].update(body="工程师｜Codex｜`worker_b`\n删掉绑定块", updated_at="2026-11-09T01:53:00Z")
                bindings[1301].update(body=body.replace(self.codex_endpoint, "test-host-claude"),
                                      updated_at="2026-11-09T01:53:00Z")
                self.comments["1302"].pop()
                self.take()
                self.register_codex()
                for at in ("02:00:00", "02:20:00", "02:21:00"):
                    poll(at)
                checks = self.codex_checks()
                with self.subTest(platform=platform, step="withdrawn"):
                    self.assertEqual([(n, "worker_b" in text) for n, _, text in checks], [(1303, True), (1304, False)])
                self.queue.reset_mock()
                for n in (1300, 1301, 1305):
                    bindings[n].update(body=body, updated_at="2026-11-09T02:22:00Z")
                self.comment(1302, body, "2026-11-09T02:22:00Z")
                poll("02:23:00")
                poll("02:24:00")
                self.assertEqual([n for n, _, _ in self.codex_checks()], [1300, 1301, 1302, 1305])
                self.assertTrue(all("worker_b" in line for _, _, line in self.codex_checks()))

    def test_codex_check_116_f3_switch_before_delivery(self):
        for case in ("ordinary", "pure", "mixed", "late", "unchanged"):
            with (self.subTest(case=case), patch.object(watch.sys, "platform", "win32"),
                  patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                self.path = self.inbox.parent / f"{case}.json"
                self.issues.clear()
                self.register_codex()
                self.queue = queue
                self.codex_order(1304, self.codex_due if case != "ordinary" else self.codex_due.replace("10:", "11:"))
                self.tick("2026-11-09T01:59:00Z")
                if case != "pure":
                    self.comment(1304, "第一条普通留言", "2026-11-09T02:19:50Z")
                write = watch.write_first_mate_on_duty

                def change(*args):
                    if case not in ("late", "unchanged"):
                        (self.inbox / "codex-session.txt").unlink()
                    return write(*args)

                compose = watch.batch_message_first_mate

                def message(*args):
                    text = compose(*args)
                    if case == "late":
                        (self.inbox / "codex-session.txt").unlink(missing_ok=True)
                    return text

                with (patch.object(watch, "write_first_mate_on_duty", side_effect=change),
                      patch.object(watch, "batch_message_first_mate", side_effect=message)):
                    self.tick("2026-11-09T02:20:00Z")
                if case == "unchanged":
                    self.assertEqual(self.one_codex_check()[0], 1304)
                    self.assertEqual(self.notices(), [])
                else:
                    self.queue.assert_not_called()
                    self.assertNotIn("codex_notified", self.lead_state().get("pending", {}).get("snapshot", {}))
                    if case == "pure":
                        self.assertNotIn("pending", self.lead_state())
                        self.assertEqual(self.notices(), [])
                    else:
                        pending = self.lead_state()["pending"]
                        self.assertTrue(pending["awaiting_waiter"])
                        self.assertEqual(pending["recipient"], LEAD)
                        text, = self.take()
                        self.assertIn("#1304  2026-11-09 10:19:50 新评论", text)
                        self.assertNotIn("未见响应，请核查", text)
                self.comment(1304, "第二条普通留言", "2026-11-09T02:21:00Z")
                self.tick("2026-11-09T02:21:00Z")
                if case == "unchanged":
                    self.assertEqual(self.queue.call_count, 2)
                    self.assertIn("10:21:00 新评论", self.queue.call_args.args[0])
                else:
                    self.queue.assert_not_called()
                    self.assertEqual(self.lead_state()["pending"]["recipient"], LEAD)
                    text, = self.take()
                    self.assertIn("#1304  2026-11-09 10:21:00 新评论", text)
                    self.assertNotIn("未见响应，请核查", text)
                    self.assertNotIn("codex_notified", self.lead_state()["baseline"])
                self.register_codex()
                self.tick("2026-11-09T02:22:00Z")
                self.tick("2026-11-09T02:23:00Z")
                self.assertEqual(len(self.codex_checks()), int(case != "ordinary"))

    def test_codex_check_116_f3_unknown_attempt_is_held(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue):
            self.tick("2026-11-09T01:59:00Z")
            self.comment(1304, "普通批次", "2026-11-09T02:19:50Z")
            self.queue.side_effect = RuntimeError("unknown queue result")
            with self.assertRaisesRegex(RuntimeError, "unknown queue result"):
                self.tick("2026-11-09T02:20:00Z")
            held = self.lead_state()["pending"]["id"]
            (self.inbox / "codex-session.txt").unlink()
            self.comment(1304, "后续普通留言", "2026-11-09T02:21:00Z")
            self.tick("2026-11-09T02:21:00Z")
            self.assertEqual(self.lead_state()["pending"]["id"], held)
            self.assertEqual(self.notices(), [])
            self.queue.assert_called_once()

    def test_codex_check_118_f1_receipt_context(self):
        leader = self.codex_start()
        group = f"组长｜Codex｜`{leader}`"
        worker = "工程师｜Codex｜`local_engineer`"
        title = "今天 10:00 到点复核"
        take = "已接手今天 10:00 约定的复核。"
        sent = "今天 10:00 到点已转发给 `local_engineer`。"
        cases = (
            (group, title, sent + "上一轮曾转发给 `worker_a`。", 0),
            (group, title, "上一轮曾转发给 `worker_a`。" + sent, 0),
            (group, title, sent.replace("local_engineer", "worker_a") + "上次转发给 local_engineer。", 1),
            (group, title, sent + "收件会话：`worker_a`", 1),
            (worker, title, "已接手本次复核，正在核对。", 0),
            (worker, "今天 09:00 到点复核", "已接手本次复核。", 1),
            (worker, "今天到点复核", "已接手本次复核。", 1),
            (worker, "今天 10:00 和 11:00 到点复核", "已接手本次复核。", 1),
            (worker, title, take + "更正，今天 10:00 这次尚未接手，刚收到的是 09:00 原通知。", 1),
            (worker, title, take + "更正，上轮 09:00 尚未接手。", 0),
            (worker, title, take + "更正，今天 09:00 那次尚未接手。", 0),
            (worker, title, take + "更正，本次没有接手。", 1),
            (worker, title, take.rstrip("。") + "，更正上一轮 09:00 还没接手。", 0),
            (group, title, sent + "更正，今天 10:00 尚未转发。", 1),
            (group, title, sent + "更正，上一轮没有转发给 worker_a。", 0),
            (worker, title, "已接手本次复核？", 1),
            (worker.replace("local_engineer", "other"), title, "已接手本次复核。", 1),
        )
        for n, (sender, heading, body, _) in enumerate(cases, 1300):
            self.codex_order(n, self.codex_due)
            self.comment(n, f"{sender}\n【{sender.split('｜')[0]} · #{n} {heading}】\n{body}",
                         "2026-11-09T02:05:00Z")
        for at in ("02:06:00", "02:20:00", "02:21:00"):
            self.codex_tick(at)
        counts = [n for n, _, _ in self.codex_checks()]
        for n, (_, heading, body, expected) in enumerate(cases, 1300):
            with self.subTest(heading=heading, body=body):
                self.assertEqual(counts.count(n), expected)

    def test_codex_check_118_f2_failed_duty_read(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        group = Mock(return_value="queued")
        cfg = make_config(self.path.parent)
        watch.configure(dict(cfg, routes={"codex": cfg["routes"]["codex"]}))

        def poll(at, platform="win32", fail=False):
            with (patch.object(watch.sys, "platform", platform),
                  patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z"),
                  patch.object(watch, "github_pages", side_effect=self.pages),
                  patch.object(watch, "github_issue", side_effect=OSError("duty read") if fail else self.get_issue),
                  patch.object(watch, "deliver_route", group), patch.object(watch, "pr_ci_results", return_value={}),
                  patch.object(watch, "post_escalations"), patch.object(watch, "run_command") as command):
                watch.tick(self.path, deliver_first_mate_fn=self.queue)
                command.assert_not_called()

        poll("01:50:00", "darwin")
        self.duty = duty_body("local_next")
        self.register_codex("local_next")
        poll("01:55:00", "darwin")
        seed = json.loads(self.path.read_bytes())
        self.assertNotIn("dispatch_comment", seed["codex"]["baseline"]["issues"]["1304"])
        self.assertEqual(seed["first_mate"]["baseline"]["on_duty"], "local_next")
        source = self.codex_order(1305)
        source["body"] = source["body"].replace(LEAD, "local_next")
        self.comment(1339, "大副｜Codex｜`local_next`\n【大副 · 致 test-host-codex】", "2026-11-09T02:19:00Z")
        for proven in (False, True):
            for fail in (False, True):
                with self.subTest(proven=proven, fail=fail):
                    if proven:
                        seed["codex"]["baseline"]["issues"]["1304"].update(
                            dispatch_comment="900", dispatch_first_mate=LEAD)
                    watch.save(self.path, seed)
                    group.reset_mock()
                    self.queue.reset_mock()
                    if fail:
                        with self.assertRaisesRegex(OSError, "duty read"):
                            poll("02:20:00", fail=True)
                        self.assertFalse(self.queue.called)
                    else:
                        poll("02:20:00")
                    self.assertEqual(str(group.call_args_list).count("#1304 "), int(proven))
                    self.assertEqual(str(group.call_args_list).count("#1305 "), 1)
                    self.assertEqual(str(group.call_args_list).count("大副点名"), 1)
                    poll("02:21:00")
                    self.assertEqual(str(group.call_args_list).count("#1304 "), int(proven))
                    self.assertEqual(str(group.call_args_list).count("#1305 "), 1)
                    self.assertEqual(str(group.call_args_list).count("大副点名"), 1)
                    self.assertEqual([n for n, _, _ in self.codex_checks()], [1304] if proven else [])
        watch.save(self.path, seed)
        group.reset_mock()
        before = self.path.read_bytes()
        with patch.object(watch, "PROJECT_NAME", "alpha"), self.assertRaisesRegex(OSError, "duty read"):
            poll("02:20:00", fail=True)
        self.assertEqual(before, self.path.read_bytes())
        group.assert_not_called()

    def test_codex_check_118_f3_suppressed_due_switch(self):
        for i, (answered, mixed) in enumerate(((True, False), (True, True), (False, False), (False, True))):
            with (self.subTest(answered=answered, mixed=mixed), patch.object(watch.sys, "platform", "win32"),
                  patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                self.path = self.inbox.parent / f"suppressed-{i}.json"
                self.issues.clear()
                self.register_codex()
                self.codex_order(1304, self.codex_due)
                self.codex_order(1305, "2026-11-09T13:00:00+08:00")
                if answered:
                    self.comment(1304, "工程师｜Codex｜`local_engineer`\n已接手今天 10:00 约定的复核",
                                 "2026-11-09T02:00:04Z")
                self.tick("2026-11-09T02:01:00Z")
                if mixed:
                    self.comment(1305, "普通留言", "2026-11-09T03:00:00Z")
                write = watch.write_first_mate_on_duty

                def change(*args):
                    (self.inbox / "codex-session.txt").unlink()
                    return write(*args)

                with patch.object(watch, "write_first_mate_on_duty", side_effect=change):
                    self.tick("2026-11-09T03:00:04Z")
                files = self.take()
                self.assertEqual(len(files), 1)
                self.assertIn("#1304  2026-11-09 11:00:04 卡住提醒｜会话 local_engineer 仍在等到点", files[0])
                self.assertEqual(files[0].count("#1305  2026-11-09 11:00:00 新评论"), int(mixed))
                self.assertNotIn("未见响应，请核查", files[0])
                self.assertEqual(self.lead_state()["pending"]["recipient"], LEAD)
                self.tick("2026-11-09T03:01:00Z")
                self.assertEqual(self.notices(), [])
                queue.assert_not_called()

    def test_codex_check_118_f4_file_round_trip(self):
        for i, (visit, change, handover) in enumerate(((True, True, False), (True, True, True),
                                                      (True, False, False), (False, True, False))):
            with (self.subTest(visit=visit, change=change, handover=handover),
                  patch.object(watch.sys, "platform", "win32"),
                  patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                self.path = self.inbox.parent / f"back-{i}.json"
                self.issues.clear()
                self.register()
                self.queue = queue
                self.duty = duty_body()
                marker = self.inbox / "codex-session.txt"
                marker.unlink(missing_ok=True)
                original = self.codex_order(1304, self.codex_due)
                self.tick("2026-11-09T01:59:00Z")
                self.tick("2026-11-09T03:00:00Z")
                files = self.take()
                self.assertEqual(str(files).count("仍在等到点"), 1)
                self.tick("2026-11-09T03:01:00Z")
                if visit:
                    self.register_codex()
                    self.tick("2026-11-09T03:02:00Z")
                    marker.unlink()
                body = original["body"]
                if handover:
                    self.codex_handover(1304)
                    marker.unlink()
                    body = body.replace("v1", "v2")
                if change:
                    body = body.replace("local_engineer", "worker_b")
                self.comment(1304, body, "2026-11-09T03:03:00Z")
                self.tick("2026-11-09T03:03:00Z")
                ordinary, = self.take()
                self.assertIn("#1304  2026-11-09 11:03:00 新评论", ordinary)
                self.tick("2026-11-09T03:04:00Z")
                self.tick("2026-11-09T04:03:00Z")
                files += self.take()
                self.assertEqual(str(files).count("仍在等到点"), 1)
                self.assertFalse(self.codex_checks())
                self.register_codex("local_next" if handover else LEAD)
                self.tick("2026-11-09T04:04:00Z")
                self.tick("2026-11-09T04:05:00Z")
                self.assertEqual(len(self.codex_checks()), int(change))
                if change:
                    self.assertIn("worker_b", self.one_codex_check()[2])

    def test_codex_check_119_f1_duty_history(self):
        cfg = make_config(self.path.parent)
        watch.configure(dict(cfg, routes={"codex": cfg["routes"]["codex"]}))
        self.queue = Mock(return_value="queued")
        group = Mock(return_value="queued")

        def poll(at, platform="win32", fail=False):
            with (patch.object(watch.sys, "platform", platform),
                  patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z"),
                  patch.object(watch, "github_pages", side_effect=self.pages),
                  patch.object(watch, "github_issue", side_effect=OSError("duty read") if fail else self.get_issue),
                  patch.object(watch, "deliver_route", group), patch.object(watch, "enqueue_thread", self.queue),
                  patch.object(watch, "pr_ci_results", return_value={}), patch.object(watch, "post_escalations"),
                  patch.object(watch, "run_command", side_effect=AssertionError("external command"))):
                watch.tick(self.path)

        for phase in ("none", "pending", "confirmed"):
            self.path = self.inbox.parent / f"duty-{phase}.json"
            self.issues.clear()
            self.comments.clear()
            self.codex_order(1304, self.codex_due)
            self.duty = duty_body()
            self.register()
            (self.inbox / "codex-session.txt").unlink(missing_ok=True)
            with patch.object(watch, "FIRST_MATE_ENABLED", phase != "none"):
                poll("01:50:00", "darwin")
                self.duty = duty_body("local_next")
                self.register("local_next")
                poll("01:55:00", "darwin")
                if phase != "none":
                    self.assertEqual(len(self.take()), 1)
                    if phase == "confirmed":
                        poll("01:56:00", "darwin")
            state = json.loads(self.path.read_bytes())
            self.assertNotIn("dispatch_comment", state["codex"]["baseline"]["issues"]["1304"])
            self.assertEqual("pending" in self.lead_state(), phase == "pending")
            self.register_codex("local_next")
            source = self.codex_order(1305)
            source.update(body=source["body"].replace(LEAD, "local_next"),
                          created_at="2026-11-09T02:18:00Z", updated_at="2026-11-09T02:18:00Z")
            self.comment(1339, "大副｜Codex｜`local_next`\n【大副 · 致 test-host-codex】", "2026-11-09T02:19:00Z")
            for fail in (False, True):
                with self.subTest(phase=phase, fail=fail):
                    watch.save(self.path, state)
                    group.reset_mock()
                    self.queue.reset_mock()
                    if fail:
                        with self.assertRaisesRegex(OSError, "duty read"):
                            poll("02:20:00", fail=True)
                        self.assertFalse(self.codex_checks())
                        if phase != "pending":
                            self.assertNotIn("#1304 ", str(group.call_args_list))
                        self.assertIn("1304", json.loads(self.path.read_bytes())["codex"]["baseline"]["issues"])
                    else:
                        poll("02:20:00")
                    self.assertEqual(str(group.call_args_list).count("#1305 "), 1)
                    self.assertEqual(str(group.call_args_list).count("大副点名"), 1)
                    poll("02:21:00")
                    poll("02:22:00")
                    expected = int(phase == "pending")
                    self.assertEqual(str(group.call_args_list).count("#1304 "), expected)
                    self.assertEqual(str(group.call_args_list).count("#1305 "), 1)
                    self.assertEqual(str(group.call_args_list).count("大副点名"), 1)
                    self.assertEqual(len(self.codex_checks()), expected)
                    if expected:
                        self.assertEqual(self.one_codex_check()[:2], (1304, "local_next"))

    def test_codex_check_119_f2_final_route(self):
        for start, end in ((False, True), (False, False), (True, False), (True, True)):
            for answered, mixed in ((True, False), (True, True), (False, False), (False, True)):
                case = (start, end, answered, mixed)
                with (self.subTest(case=case), patch.object(watch.sys, "platform", "win32"),
                      patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                    self.path = self.inbox.parent / f"route-{case}.json"
                    self.issues.clear()
                    self.queue = queue
                    self.register_codex()
                    marker = self.inbox / "codex-session.txt"
                    if not start:
                        marker.unlink()
                    self.codex_order(1304, self.codex_due)
                    self.codex_order(1305, self.codex_due.replace("10:", "13:"))
                    if answered:
                        self.comment(1304, "工程师｜Codex｜`local_engineer`\n已接手今天 10:00 约定的复核",
                                     "2026-11-09T02:00:04Z")
                    self.tick("2026-11-09T02:01:00Z")
                    if mixed:
                        self.comment(1305, "普通留言", "2026-11-09T03:00:00Z")
                    write = watch.write_first_mate_on_duty

                    def change(*args):
                        if end:
                            self.register_codex()
                        else:
                            marker.unlink(missing_ok=True)
                        return write(*args)

                    with patch.object(watch, "write_first_mate_on_duty", side_effect=change):
                        self.tick("2026-11-09T03:00:04Z")
                    files = self.take()
                    self.assertEqual(len(files), int(not end))
                    self.assertEqual(queue.call_count, int(end and (not answered or mixed)))
                    if queue.called:
                        self.assertEqual(queue.call_args.args[1], LEAD)
                    if files:
                        self.assertEqual(self.lead_state()["pending"]["recipient"], LEAD)
                    output = str(files) + str(queue.call_args_list)
                    self.assertEqual(output.count("仍在等到点"), int(not end))
                    self.assertEqual(output.count("未见响应，请核查"), int(end and not answered))
                    self.assertEqual(output.count("#1305  2026-11-09 11:00:00 新评论"), int(mixed))
                    self.tick("2026-11-09T03:01:00Z")
                    self.assertEqual(self.notices(), [])
                    self.assertEqual(str(files) + str(queue.call_args_list), output)
                    baseline = self.lead_state()["baseline"]
                    self.assertEqual("1304" in baseline.get("wake_notified", {}), not end)
                    self.assertEqual(len(baseline.get("codex_notified", [])), int(end and not answered))

    def test_codex_check_119_f3_120_f2_recipient_scope(self):
        leader = self.codex_start()
        sent = "今天 10:00 到点已转发"
        field = "收件会话：worker_a"
        cases = (
            (sent + "给 local_engineer。补记上一轮 09:00 的转发记录。", field, 0),
            (sent + "给 local_engineer。补记本次 10:00 的转发记录。", field, 1),
            (sent, field, 1), (sent + "给 local_engineer", field, 1),
            ("已转发今天 10:00 到点通知", field, 1),
            (sent, "目标会话：local_engineer", 0),
            (sent, "上一轮转发给 local_engineer", 1),
            ("上一轮 09:00 的记录。" + field, sent + "给 local_engineer", 0),
        )
        expected = []
        stamp = "2026-11-09T02:05:00Z"
        for i, sep in enumerate(("，", "。", "\n")):
            for j, (first, second, wanted) in enumerate(cases):
                n = 1400 + i * 10 + j
                b = self.codex_order(n, self.codex_due)
                if j in (5, 6):
                    b.update(created_at=stamp, updated_at=stamp)
                self.comment(n, f"组长｜Codex｜`{leader}`\n【组长 · #{n} 今天 10:00 到点复核】\n{first}{sep}{second}。", stamp)
                expected.append((n, wanted))
        for at in ("02:06:00", "02:20:00", "02:21:00"):
            self.codex_tick(at)
        numbers = [n for n, _, _ in self.codex_checks()]
        for n, count in expected:
            with self.subTest(number=n):
                self.assertEqual(numbers.count(n), count)

    def test_codex_check_119_f4_120_f1_corrections(self):
        leader = self.codex_start()
        gm = f"组长｜Codex｜`{leader}`"
        worker = "工程师｜Codex｜`local_engineer`"
        sent = "今天 10:00 到点已转发给 local_engineer。"
        take = "已接手今天 10:00 约定的复核。"
        cases = (
            (worker, take, "刚收到的是 09:00 原通知，今天 10:00 这次尚未接手", 1),
            (worker, take, "上一轮已收到，今天 10:00 这次尚未接手", 1),
            (gm, sent, "刚才是上一轮记录，今天 10:00 尚未转发给 local_engineer", 1),
            (worker, take, "上轮 09:00 尚未接手，今天 10:00 这次也尚未接手", 1),
            (worker, take, "尚未接手今天 09:00 约定的复核", 0),
            (worker, take, "尚未接手上一轮复核", 0),
            (gm, sent, "未转发上一轮 09:00 到点通知", 0),
            (gm, sent, "今天 10:00 这次尚未转发，上一条回复把两条通知看混了", 1),
            (worker, take, "今天 10:00 这次尚未接手，刚收到的是 09:00 原通知", 1),
            (gm, sent, "未转发今天 10:00 到点通知", 1),
            (gm, sent, "今天 10:00 尚未转发给 worker_a", 0),
            (gm, sent, "09:00 这次尚未转发", 0),
        )
        for mode in ("same", "separate", "observed"):
            self.issues.clear()
            self.path = self.inbox.parent / f"correct-{mode}.json"
            self.queue.reset_mock()
            for n, (author, positive, _, _) in enumerate(cases, 1400):
                self.codex_order(n, self.codex_due)
                self.comment(n, f"{author}\n【{author.split('｜')[0]} · #{n} 今天 10:00 到点复核】\n{positive}",
                             "2026-11-09T02:05:00Z")
            if mode == "observed":
                self.codex_tick("02:06:00")
            for n, (author, _, negative, _) in enumerate(cases, 1400):
                separator = {"same": "，", "separate": "。", "observed": "\n"}[mode]
                correction = ("更正，" + negative + "。").replace("，", separator)
                if mode == "same":
                    self.comments[str(n)][-1]["body"] += correction
                else:
                    self.comment(n, f"{author}\n【{author.split('｜')[0]} · #{n} 今天 10:00 到点复核】\n{correction}",
                                 "2026-11-09T02:07:00Z")
            for at in ("02:08:00", "02:20:00", "02:21:00"):
                self.codex_tick(at)
            numbers = [n for n, _, _ in self.codex_checks()]
            for n, (*_, count) in enumerate(cases, 1400):
                with self.subTest(mode=mode, number=n):
                    self.assertEqual(numbers.count(n), count)

    def test_codex_check_119_f4_independent_responses(self):
        leader = self.codex_start()
        gm = f"组长｜Codex｜`{leader}`"
        worker = "工程师｜Codex｜`local_engineer`"
        sent = "今天 10:00 到点已转发给 local_engineer"
        take = "已接手今天 10:00 约定的复核"
        for n in range(1300, 1310):
            self.codex_order(n, self.codex_due)
            self.comment(n, gm + "\n" + sent, "2026-11-09T02:05:00Z")
            if n in (1300, 1306):
                self.comment(n, worker + "\n" + take, "2026-11-09T02:05:30Z")
        self.codex_tick("02:06:00")
        for n in range(1300, 1310):
            header = gm if n != 1303 else "组长｜Codex｜`other`"
            correction = self.comment(n, header + "\n更正：今天 10:00 这次尚未转发。", "2026-11-09T02:07:00Z")
            if n == 1304:
                correction.update(updated_at="2026-11-09T02:07:30Z")
            if n == 1307:
                correction["body"] = header + "\n更正：尚未转发。"
            if n == 1308:
                correction["body"] = header + "\n更正：今天 10:00 未转发给 worker_a。"
            if n == 1309:
                correction["body"] = header + "\n更正：今天 10:00 还没转发？"
        self.codex_tick("02:08:00")
        self.comment(1301, gm + "\n" + sent, "2026-11-09T02:09:00Z")
        self.comment(1302, worker + "\n" + take, "2026-11-09T02:09:00Z")
        self.comment(1306, worker + "\n更正：尚未接手今天 10:00 约定的复核。", "2026-11-09T02:09:00Z")
        for at in ("02:10:00", "02:20:00", "02:21:00"):
            self.codex_tick(at)
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1305, 1306])

    def test_codex_check_122_f1_after_intent(self):
        real_save = watch.save
        marker = self.inbox / "codex-session.txt"
        for start in (False, True):
            for switch in ("stable", "route", "recipient", "session.txt", "codex-session.txt"):
                for answered in (False, True):
                    tag = (start, switch, answered)
                    with (self.subTest(tag=tag), patch.object(watch.sys, "platform", "win32"),
                          patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                        self.path = self.inbox.parent / f"intent-{tag}.json"
                        self.take()
                        self.issues.clear()
                        self.register_codex()
                        if not start:
                            marker.unlink()
                        self.codex_order(1304, self.codex_due)
                        self.codex_order(1305, self.codex_due.replace("10:", "13:"))
                        if answered:
                            self.comment(1304, "工程师｜Codex｜`local_engineer`\n已接手今天 10:00 约定的复核",
                                         "2026-11-09T02:00:04Z")
                        self.tick("2026-11-09T02:01:00Z")
                        self.comment(1305, "独立留言", "2026-11-09T03:00:00Z")
                        switched = False
                        original_read = Path.read_text

                        def after_save(path, state):
                            nonlocal switched
                            real_save(path, state)
                            if not switched and state["first_mate"].get("pending"):
                                switched = True
                                if switch == "recipient":
                                    self.register_codex("local_next")
                                elif switch == "route":
                                    if start:
                                        marker.unlink()
                                    else:
                                        self.register_codex()

                        def read(path, *args, **kw):
                            if switched and path == self.inbox / switch:
                                raise PermissionError("marker locked")
                            return original_read(path, *args, **kw)

                        with patch.object(watch, "save", after_save), patch.object(Path, "read_text", read):
                            if switch in ("recipient", "session.txt", "codex-session.txt"):
                                with self.assertRaises((RuntimeError, PermissionError)):
                                    self.tick("2026-11-09T03:00:04Z")
                                queue.assert_not_called()
                                self.assertEqual(self.notices(), [])
                                self.assertNotIn("pending", self.lead_state())
                                self.assertNotIn("last_delivery", self.lead_state())
                                self.assertNotIn("codex_notified", self.lead_state()["baseline"])
                                continue
                            self.tick("2026-11-09T03:00:04Z")
                        self.assertTrue(switched)
                        final_queue = start if switch == "stable" else not start
                        files = self.take()
                        self.assertEqual(queue.call_count, int(final_queue))
                        self.assertEqual(len(files), int(not final_queue))
                        if final_queue:
                            self.assertEqual(queue.call_args.args[1], LEAD)
                        else:
                            self.assertEqual(self.lead_state()["pending"]["recipient"], LEAD)
                            self.assertTrue(self.lead_state()["pending"]["awaiting_waiter"])
                        output = str(files) + str(queue.call_args_list)
                        self.assertEqual(output.count("#1305  2026-11-09 11:00:00 新评论"), 1)
                        self.assertEqual(output.count("仍在等到点"), int(not final_queue))
                        self.assertEqual(output.count("未见响应，请核查"), int(final_queue and not answered))
                        self.tick("2026-11-09T03:01:00Z")
                        self.assertEqual(self.notices(), [])
                        self.assertEqual(queue.call_count, int(final_queue))
                        baseline = self.lead_state()["baseline"]
                        self.assertEqual("1304" in baseline.get("wake_notified", {}), not final_queue)
                        self.assertEqual(len(baseline.get("codex_notified", [])), int(final_queue and not answered))

    def test_codex_check_122_f1_after_intent_suppressed(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        real_save = watch.save

        def switch(path, state):
            real_save(path, state)
            if state["first_mate"].get("pending"):
                (self.inbox / "codex-session.txt").unlink(missing_ok=True)

        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue):
            self.tick("2026-11-09T01:59:00Z")
            with patch.object(watch, "save", switch):
                self.tick("2026-11-09T02:20:00Z")
            self.queue.assert_not_called()
            self.assertEqual(self.notices(), [])
            self.assertNotIn("pending", self.lead_state())
            self.assertNotIn("last_delivery", self.lead_state())
            self.register_codex()
            self.tick("2026-11-09T02:21:00Z")
            self.tick("2026-11-09T02:22:00Z")
            self.assertEqual(self.one_codex_check()[0], 1304)

    def test_codex_check_122_f1_unstable_registration(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        real_save = watch.save
        marker = self.inbox / "codex-session.txt"
        attempts = []

        def alternate(path, state):
            real_save(path, state)
            pending = state["first_mate"].get("pending")
            if pending:
                attempts.append(pending["id"])
                if marker.exists():
                    marker.unlink()
                else:
                    self.register_codex()

        with patch.object(watch.sys, "platform", "win32"), patch.object(watch, "enqueue_thread", self.queue):
            self.tick("2026-11-09T01:59:00Z")
            self.comment(1304, "普通留言", "2026-11-09T02:19:00Z")
            with patch.object(watch, "save", alternate), self.assertRaisesRegex(RuntimeError, "route changed"):
                self.tick("2026-11-09T02:20:00Z")
            self.assertEqual(len(attempts), 2)
            self.assertEqual(len(set(attempts)), 1)
            self.queue.assert_not_called()
            self.assertEqual(self.notices(), [])
            self.assertNotIn("pending", self.lead_state())
            self.assertNotIn("last_delivery", self.lead_state())
            self.tick("2026-11-09T02:21:00Z")
            self.tick("2026-11-09T02:22:00Z")
            self.queue.assert_called_once()
            events = self.lead_state()["last_delivery"]["changes"]["1304"]
            self.assertEqual(events["新评论"], "2026-11-09T02:19:00Z")
            self.assertEqual(self.queue.call_args.args[0].count("2026-11-09 10:19:00 新评论"), 1)
            self.assertEqual(self.one_codex_check()[0], 1304)

    def test_codex_check_122_f2_saved_start(self):
        class Interrupted(BaseException):
            pass

        real_save = watch.save
        for phase in ("cold", "existing", "pending", "legacy", "different"):
            with (self.subTest(phase=phase), patch.object(watch.sys, "platform", "win32"),
                  patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                self.path = self.inbox.parent / f"crash-{phase}.json"
                self.queue = queue
                self.register_codex()
                self.issues.clear()
                if phase != "cold":
                    self.tick("2026-11-09T01:59:00Z")
                self.codex_order(1304)
                if phase == "pending":
                    self.comment(1304, "普通留言", "2026-11-09T02:00:00Z")

                def crash(path, state):
                    real_save(path, state)
                    fm = state["first_mate"]
                    saved = fm.get("pending", {}).get("snapshot") or fm.get("baseline", {})
                    check = saved.get("issues", {}).get("1304", {}).get("codex_check")
                    if check:
                        self.assertEqual(check["start"], "2026-11-09T02:00:00Z")
                        raise Interrupted()

                with patch.object(watch, "save", crash), self.assertRaises(Interrupted):
                    self.tick("2026-11-09T02:00:00Z")
                queue.assert_not_called()
                if phase == "pending":
                    held = self.lead_state()["pending"]["id"]
                    tick_compat(self.path, resolution=("lead_unsent", held))
                if phase in ("legacy", "different"):
                    state = json.loads(self.path.read_bytes())
                    state["first_mate"].pop("codex_observed", None)
                    real_save(self.path, state)
                if phase == "different":
                    self.comments["1304"][0]["id"] = 901
                    self.issues[0]["body"] = self.issues[0]["body"].replace("900", "901")
                self.tick("2026-11-09T02:05:00Z")
                self.tick("2026-11-09T02:19:59Z")
                self.assertFalse(self.codex_checks())
                self.tick("2026-11-09T02:20:00Z")
                self.assertEqual(len(self.codex_checks()), int(phase != "different"))
                self.tick("2026-11-09T02:25:00Z")
                self.assertIn("10:05:00" if phase == "different" else "10:00:00", self.one_codex_check()[2])

    def test_codex_check_122_f3_121_f1_correction_anchor(self):
        leader = self.codex_start()
        gm = f"组长｜Codex｜`{leader}`"
        worker = "工程师｜Codex｜`local_engineer`"
        stamp = "2026-11-09T02:05:00Z"
        sent = "今天 10:00 到点已转发给 local_engineer"
        deny = "尚未转发给 local_engineer"
        intro = "更正：今天 10:00 这次到点通知"
        cases = [
            ("到点回执更正", intro + sep + deny, 1) for sep in ("，", "。", "\n", "")
        ] + [
            ("今天 10:00 到点回执更正", "更正：" + deny, 1),
            ("到点回执更正", intro.replace("10:00", "09:00") + "，" + deny, 0),
            ("到点回执更正", "更正：今天，" + deny, 0),
            ("到点回执更正", intro + "。上一轮 09:00，" + deny, 0),
            ("到点回执更正", intro + "，" + deny.replace("local_engineer", "other"), 0),
            ("到点回执更正", intro + "，" + deny + "？", 0),
            ("到点回执更正", intro + "，尚未转发", 0),
            ("到点回执更正", intro + "，尚未转发，收件会话：local_engineer", 1),
            ("到点回执更正", intro + "，" + deny, 0),  # independent worker
            ("今天 10:00 到点回执更正", deny, 1),
            ("到点回执更正", "今天 10:00 这次到点通知。\n" + deny, 1),
            ("到点回执更正", "今天 10:00 这次到点通知。\n" + deny + "？", 0),
            ("到点回执更正", "今天 09:00 这次到点通知。\n" + deny, 0),
        ] + [
            ("到点回执", "今天 10:00 这次到点通知" + sep + "更正：" + deny, 1)
            for sep in ("，", "。", "\n")
        ]
        for seconds in (0, 1):
            for mid in (False, True):
                self.path = self.inbox.parent / f"correction-{seconds}-{mid}.json"
                self.queue.reset_mock()
                self.issues.clear()
                for n, _ in enumerate(cases, 1400):
                    b = self.codex_order(n, self.codex_due)
                    b.update(created_at=stamp, updated_at=stamp)
                    self.comment(n, gm + "\n" + sent, stamp)
                self.comment(1412, worker + "\n已接手今天 10:00 约定的复核", stamp)
                if mid:
                    self.codex_tick("02:05:00")
                for n, (title, body, _) in enumerate(cases, 1400):
                    self.comment(n, f"{gm}\n【组长 · #{n} {title}】\n{body}", f"2026-11-09T02:05:0{seconds}Z")
                for at in ("02:06:00", "02:20:00", "02:21:00"):
                    self.codex_tick(at)
                counts = [n for n, _, _ in self.codex_checks()]
                for n, (_, _, count) in enumerate(cases, 1400):
                    with self.subTest(number=n, seconds=seconds, mid=mid):
                        self.assertEqual(counts.count(n), seconds if n == 1410 else count)

    def test_codex_check_122_f4_121_f2_registration_read(self):
        cfg = make_config(self.path.parent)
        watch.configure(dict(cfg, routes={"codex": cfg["routes"]["codex"]}))
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        group = Mock(return_value="queued")
        with (patch.object(watch, "github_pages", side_effect=self.pages),
              patch.object(watch, "pr_ci_results", return_value={}), patch.object(watch, "post_escalations"),
              patch.object(watch, "deliver_route", group), patch.object(watch, "enqueue_thread", self.queue),
              patch.object(watch, "run_command", side_effect=AssertionError("external command")),
              patch.object(watch, "utc_now") as now):
            with patch.object(watch.sys, "platform", "darwin"), patch.object(watch, "github_issue", side_effect=self.get_issue):
                now.return_value = "2026-11-09T01:50:00Z"
                watch.tick(self.path)
                self.duty = duty_body("local_next")
                self.register_codex("local_next")
                now.return_value = "2026-11-09T01:55:00Z"
                watch.tick(self.path)
            seed = self.path.read_bytes()
            self.comment(1339, "大副｜Codex｜`local_next`\n【大副 · 致 test-host-codex】", "2026-11-09T02:19:00Z")
            for marker in ("session.txt", "codex-session.txt", None):
                with self.subTest(marker=marker), patch.object(watch.sys, "platform", "win32"):
                    self.path.write_bytes(seed)
                    group.reset_mock()
                    self.queue.reset_mock()
                    original = Path.read_text

                    def read(path, *args, **kw):
                        if marker and path == self.inbox / marker:
                            raise PermissionError("locked")
                        return original(path, *args, **kw)

                    now.return_value = "2026-11-09T02:20:00Z"
                    with (patch.object(Path, "read_text", read), patch.object(watch, "github_issue", side_effect=OSError("duty read")),
                          self.assertRaisesRegex(OSError, "duty read")):
                        watch.tick(self.path)
                    group.assert_called_once()
                    self.assertIn("大副点名", group.call_args.args[1])
                    self.assertNotIn("#1304 ", group.call_args.args[1])
                    self.queue.assert_not_called()
                    with patch.object(watch, "github_issue", side_effect=self.get_issue):
                        now.return_value = "2026-11-09T02:21:00Z"
                        watch.tick(self.path)
                    group.assert_called_once()
                    self.assertFalse(self.codex_checks())

    def test_codex_check_123_f1_first_eligible_snapshot(self):
        class Interrupted(BaseException):
            pass

        real_save = watch.save
        for phase in ("cold", "existing", "vacant"):
            for queued in (False, True):
                for crash in (False, True):
                    tag = (phase, queued, crash)
                    with (self.subTest(tag=tag), patch.object(watch.sys, "platform", "win32"),
                          patch.object(watch, "PROJECT_NAME", "alpha"),
                          patch.object(watch, "enqueue_thread", Mock(return_value="queued")) as queue):
                        self.path = self.inbox.parent / f"seed-{tag}.json"
                        self.queue = queue
                        self.issues.clear()
                        self.register()
                        (self.inbox / "codex-session.txt").unlink(missing_ok=True)
                        if phase != "cold":
                            self.duty = duty_body("" if phase == "vacant" else LEAD)
                            self.tick("2026-11-09T01:59:00Z")
                            self.assertEqual(bool(self.lead_state().get("no_on_duty_pending")), phase == "vacant")
                        self.duty = duty_body()
                        if queued:
                            self.register_codex()
                        self.codex_order(1304)
                        first = []

                        def save(path, state):
                            real_save(path, state)
                            items = state["first_mate"].get("baseline", {}).get("issues", {})
                            if "1304" in items and not first:
                                item = self.lead_state()["baseline"]["issues"]["1304"]
                                first.append(item.get("codex_check", {}).get("start"))
                                if crash:
                                    raise Interrupted()

                        with patch.object(watch, "save", save):
                            if crash:
                                with self.assertRaises(Interrupted):
                                    self.tick("2026-11-09T02:00:00Z")
                            else:
                                self.tick("2026-11-09T02:00:00Z")
                        self.register_codex()
                        self.tick("2026-11-09T02:05:00Z")
                        self.tick("2026-11-09T02:19:59Z")
                        self.assertFalse(self.codex_checks())
                        self.tick("2026-11-09T02:20:00Z")
                        at_twenty = len(self.codex_checks())
                        self.tick("2026-11-09T02:25:00Z")
                        self.assertEqual((first, at_twenty), (["2026-11-09T02:00:00Z" if queued else None], int(queued)))
                        self.assertIn("10:00:00" if queued else "10:05:00", self.one_codex_check()[2])

    def test_codex_check_123_f2_exception_recipient(self):
        leader = self.codex_start()
        targets = [
            ("收件会话：worker_a\n原通知已取到，未能唤醒 worker_a", 1),
            ("收件会话：local_engineer\n原通知已取到，未能唤醒 local_engineer", 0),
            ("原通知已取到，未能唤醒原工程师", 0),
            ("收件会话：local_engineer\n目标会话：worker_a", 1),
            ("收件会话：local_engineer\n上一轮收件会话：worker_a", 0),
            ("原通知已取到，未能唤醒 `worker_a`", 1),
            ("原通知已取到，未能唤醒 local_engineer", 0),
        ]
        forward = 1300 + len(targets)
        for n in range(1300, forward + 1):
            self.codex_order(n, self.codex_due)
        self.codex_tick("02:00:00")
        for n, (body, _) in enumerate(targets, 1300):
            self.comment(n, f"组长｜Codex｜`{leader}`\n【组长 · #{n} 今天 10:00 到点唤醒异常】\n{body}",
                         "2026-11-09T02:05:00Z")
        self.comment(forward, f"组长｜Codex｜`{leader}`\n今天 10:00 到点已转发给 worker_a", "2026-11-09T02:05:00Z")
        self.codex_tick("02:06:00")
        self.queue.assert_called_once()
        for n, _ in enumerate(targets, 1300):
            self.assertEqual(self.queue.call_args.args[0].count(f"#{n}  2026-11-09 10:05:00 新评论"), 1)
        self.codex_tick("02:20:00")
        self.codex_tick("02:21:00")
        checks = [n for n, _, _ in self.codex_checks()]
        for n, (_, count) in enumerate(targets, 1300):
            with self.subTest(issue=n):
                self.assertEqual(checks.count(n), count)
        self.assertEqual(checks.count(forward), 1)

    def test_codex_check_123_f3_receipt_evidence(self):
        self.codex_start()
        title = "今天 10:00 到点复核"
        take = "已接手本次复核。"
        task = "今天 10:00 约定的复核"
        cases = [
            (title, take, 0),
            ("今天 10:00 +08:00 到点复核", take, 0),
            ("今天 09:00 +08:00 到点复核", take, 1),
            ("今天 10:00 +09:00 到点复核", take, 1),
            ("今天 10:00 -08:00 到点复核", take, 1),
            ("复核", "已接手今天 10:00:00+08:00 约定的复核", 0),
            ("复核", "已接手今天 10:00 +07:00 约定的复核", 1),
            (title, "已经接手本次复核。", 0),
            (title, take + "\n备注：留存了报告示例。", 0),
            (title, "备注：留存了报告示例。\n" + take, 0),
            (title, "示例：\n" + take, 1),
            (title, "以下为示例。\n" + take, 1),
            (title, take + "\n以上仅为示例。", 1),
            ("举例", "已接手" + task, 1),
            (title, "已接手本次复核，仅为示例。", 1),
            (title, "已经接手本次复核？", 1),
            ("复核", "今天 09:00 约定的复核已经接手。", 1),
        ]
        for verb in ("已接手", "已经接手"):
            cases.extend((("复核", verb + task + "，正在核对结果。", 0),
                          ("复核", task + verb + "，正在核对结果。", 0)))
        for n, (heading, text, _) in enumerate(cases, 1400):
            self.codex_order(n, self.codex_due)
            self.comment(n, f"工程师｜Codex｜`local_engineer`\n【工程师 · #{n} {heading}】\n{text}",
                         "2026-11-09T02:05:00Z")
        for at in ("02:06:00", "02:20:00", "02:21:00"):
            self.codex_tick(at)
        numbers = [n for n, _, _ in self.codex_checks()]
        for n, (heading, text, count) in enumerate(cases, 1400):
            with self.subTest(title=heading, body=text):
                self.assertEqual(numbers.count(n), count)

    def test_codex_check_123_f4_legacy_endpoint(self):
        self.register()
        old_route = "test-host-claude"
        # Same endpoint/same worker, same endpoint/new worker, then both across endpoints.
        endpoints = [self.codex_endpoint, self.codex_endpoint, old_route, old_route, self.codex_endpoint, old_route]
        for n, endpoint in enumerate(endpoints, 1300):
            self.codex_order(n, self.codex_due, endpoint)
        with patch.object(watch.sys, "platform", "darwin"):
            self.tick("2026-11-09T01:59:00Z")
            self.tick("2026-11-09T03:00:00Z")
            self.assertEqual(self.take()[0].count("仍在等到点"), len(endpoints))
            # The old marker for #1304 was confirmed on Codex before an intervening reassignment.
            self.issues[4]["body"] = self.issues[4]["body"].replace("900", "901").replace("v1", "v2")
            source = self.comments["1304"][0]["body"]
            self.comment(1304, source.replace(self.codex_endpoint, old_route).replace("v1", "v2"),
                         "2026-11-09T03:00:10Z")["id"] = 901
            self.comment(1304, self.binding_body("等到点", old_route, next_wake_at=self.codex_due, confirmed_version="v2"),
                         "2026-11-09T03:00:30Z")
            self.comment(1300, "普通留言", "2026-11-09T03:01:00Z")
            self.tick("2026-11-09T03:01:00Z")
            self.assertIn("新评论", self.take()[0])
            self.tick("2026-11-09T03:01:30Z")
        state = json.loads(self.path.read_bytes())
        fm = state["first_mate"]
        self.assertNotIn("仍在等到点", str(fm["last_delivery"]))
        self.assertEqual(len(fm["baseline"]["wake_notified"]), len(endpoints))
        self.assertFalse(fm["baseline"].get("wake_receipts"))
        self.assertEqual(len(fm["baseline"]["issues"]["1304"]["bound"]), 2)
        del fm["baseline"]["issues"]["1305"]["endpoint"]  # cannot prove the old endpoint
        watch.save(self.path, state)

        self.codex_start()
        for n, issue in enumerate(self.issues, 1300):
            previous, source_id, version = ("v2", "901", "v3") if n == 1304 else ("v1", "900", "v2")
            issue["body"] = issue["body"].replace(source_id, "902").replace(previous, version)
            source = self.comments[str(n)][0]["body"]
            self.comment(n, source.replace(old_route, self.codex_endpoint).replace("v1", version),
                         "2026-11-09T03:02:00Z")["id"] = 902
            body = self.binding_body("等到点", self.codex_endpoint, next_wake_at=self.codex_due, confirmed_version=version)
            self.comment(n, body.replace("local_engineer", "worker_b") if n % 2 else body, "2026-11-09T03:02:30Z")
        for at in ("03:03:00", "03:04:00", "04:03:00"):
            self.codex_tick(at)
            with self.subTest(at=at):
                self.assertCountEqual([n for n, _, _ in self.codex_checks()], [1301, 1302, 1303])

    def test_codex_check_first_dispatch_observed_at(self):
        self.codex_start()
        source = self.codex_order(1304)
        pointer = self.issues[0].pop("body")
        self.codex_tick("02:00:00")
        self.issues[0]["body"] = pointer
        self.codex_tick("02:28:00")
        source.update(body=source["body"] + "\n补一句", updated_at="2026-11-09T02:35:00Z")
        self.codex_tick("02:35:00")
        self.codex_tick("02:47:59")
        self.assertEqual(self.codex_checks(), [])
        self.codex_tick("02:48:00")
        self.codex_tick("03:48:00")
        number, recipient, line = self.one_codex_check()
        self.assertEqual((number, recipient), (1304, LEAD))
        for field in ("example/collab-repo", "v1", self.codex_endpoint, "首派", "10:28:00 +08:00", "20 分钟"):
            self.assertIn(field, line)

    def test_codex_check_first_complete_and_late_poll(self):
        self.codex_start()
        self.codex_order(1304)
        self.codex_tick("02:28:00")
        self.assertFalse(self.queue.called)
        self.codex_tick("02:51:00")
        self.codex_tick("03:00:00")
        check = self.one_codex_check()
        self.assertIn("23 分钟", check[2])

    def test_codex_check_first_dispatch_response_scope(self):
        leader = self.codex_start()
        for number in range(1300, 1312):
            self.codex_order(number)
        edited = self.comment(1307, "原留言", "2026-11-09T01:59:00Z")
        self.codex_tick("02:00:00")
        for number, action in enumerate(("已建工程师会话", "已留启动卡片", "唤醒异常", "首派已处理"), 1300):
            self.comment(number, f"组长｜Codex｜`{leader}`\n【组长 · #{number} {action}】", "2026-11-09T02:01:00Z")
        self.comment(1304, self.binding_body("进行中", self.codex_endpoint), "2026-11-09T02:02:00Z")
        self.comment(1305, f"组长｜Codex｜`{leader}x`\n【组长 · #1305 已建工程师会话】\n{self.codex_endpoint}", "2026-11-09T02:02:00Z")
        self.comment(1306, self.binding_body(), "2026-11-09T02:02:00Z")
        edited.update(body=f"组长｜Codex｜`{leader}`\n【组长 · #1307 已建工程师会话】",
                      updated_at="2026-11-09T02:03:00Z")
        for number, action in enumerate(("上一轮已处理", "尚未建工程师会话", "记录", "v2 已建工程师会话"), 1308):
            self.comment(number, f"组长｜Codex｜`{leader}`\n【组长 · #{number} {action}】", "2026-11-09T02:03:00Z")
        self.codex_tick("02:20:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], list(range(1305, 1312)))
        self.assertIn("#1302 ", self.queue.call_args.args[0])  # original exception notification

    def test_codex_check_due_uses_agreed_time(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        self.codex_tick("02:04:00")
        self.comment(1304, "工程师｜Codex｜`local_engineer`\n补记上一轮结果", "2026-11-09T02:15:00Z")
        self.codex_tick("02:19:59")
        self.assertEqual(self.codex_checks(), [])
        self.codex_tick("02:20:00")
        self.codex_tick("03:00:00")
        self.codex_tick("03:16:00")
        _, recipient, line = self.one_codex_check()
        self.assertEqual(recipient, LEAD)
        for field in ("到点", "local_engineer", "10:00:00 +08:00", "20 分钟"):
            self.assertIn(field, line)
        self.assertNotIn("仍在等到点", str(self.queue.call_args_list))

    def test_codex_check_due_response_and_reschedule(self):
        leader = self.codex_start()
        bindings = {n: self.codex_order(n, self.codex_due) for n in range(1300, 1312)}
        self.codex_tick("02:00:00")
        for n, text in {
            1300: f"组长｜Codex｜`{leader}`\n【组长 · #1300 10:00 到点已转发】",
            1301: "工程师｜Codex｜`local_engineer`\n已接手今天 10:00 约定的复核",
            1305: "工程师｜Codex｜`local_engineer`\n已接手今天 09:00 约定的复核",
            1306: "评审者｜Codex｜`other`\n已接手今天 10:00 约定的复核",
            1307: "工程师｜Codex｜`local_engineer`\n未接手今天 10:00 约定的复核",
            1308: f"组长｜Codex｜`{leader}`\n【组长 · #1308 首派已处理】",
            1309: "评审者｜Codex｜`local_engineer`\n已接手 2026-11-09 10:00 到点复核",
            1310: "工程师｜Codex｜`local_engineer`\n处理中",
        }.items():
            self.comment(n, text, "2026-11-09T02:11:00Z")
        bindings[1302]["body"] = self.binding_body("进行中", self.codex_endpoint)
        bindings[1303]["body"] = self.binding_body("等大副", self.codex_endpoint)
        bindings[1304]["body"] = bindings[1304]["body"].replace("10:00:00", "10:30:00")
        self.codex_tick("02:20:00")
        self.codex_tick("02:49:59")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1305, 1306, 1307, 1308, 1310, 1311])
        self.codex_tick("02:50:00")
        self.assertEqual(self.codex_checks()[-1][0], 1304)
        self.assertIn("10:30:00", self.codex_checks()[-1][2])

    def codex_handover(self, number):
        self.register_codex("local_next")
        self.duty = duty_body("local_next")
        issue = next(i for i in self.issues if i["number"] == number)
        issue["body"] = issue["body"].replace("900", "901").replace("v1", "v2")
        source = self.comments[str(number)][0]["body"]
        self.comment(number, source.replace(LEAD, "local_next").replace("v1", "v2"),
                     "2026-11-09T02:25:00Z")["id"] = 901

    def test_codex_check_event_identity_across_handover(self):
        self.codex_start()
        binding = self.codex_order(1304, self.codex_due)
        self.codex_tick("02:00:00")
        self.codex_tick("02:20:00")
        self.codex_handover(1304)
        binding["body"] = binding["body"].replace("v1", "v2").replace(self.codex_due, "2026-11-09T02:00:00Z")
        self.codex_tick("02:25:00")
        self.codex_tick("03:30:00")
        self.assertEqual([(n, r) for n, r, _ in self.codex_checks()], [(1304, LEAD)])
        binding["body"] = binding["body"].replace("local_engineer", "local_other")
        self.codex_tick("03:31:00")
        self.assertEqual(self.codex_checks()[-1][1], "local_next")
        self.assertIn("local_other", self.codex_checks()[-1][2])
        binding["body"] = binding["body"].replace("local_other", "local_engineer")
        self.codex_tick("03:32:00")
        self.assertEqual(len(self.codex_checks()), 2)

    def test_codex_check_legacy_due_record(self):
        self.codex_start()
        for n in range(1300, 1305):
            self.codex_order(n, self.codex_due)
        # Seed the original receipt, not just the last observed session and time marker.
        changes = {1301: ("local_engineer", "previous"), 1303: ("10:00:00", "12:00:00"),
                   1304: (self.codex_endpoint, "test-host-claude")}
        for n, (current, old) in changes.items():
            for c in self.comments[str(n)]:
                c["body"] = c["body"].replace(current, old)
        self.codex_tick("01:59:59", platform="darwin")
        self.codex_tick("03:00:00", platform="darwin")
        state = json.loads(self.path.read_bytes())
        del state["first_mate"]["last_delivery"]["changes"]["1302"]
        del state["first_mate"]["baseline"]["issues"]["1302"]["wake"]
        watch.save(self.path, state)
        for n, (current, old) in changes.items():
            for c in self.comments[str(n)]:
                c["body"] = c["body"].replace(old, current)
        self.queue.reset_mock()
        self.codex_tick("03:10:00")
        self.codex_tick("03:11:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1301, 1303, 1304])
        self.assertNotIn("仍在等到点", str(self.queue.call_args_list))

    def test_codex_check_conflicting_records(self):
        self.codex_start()
        source = self.codex_order(1300)
        source["body"] += "\n" + source["body"].replace("v1", "v2")
        self.codex_order(1301)
        self.issues[1]["body"] += "\n" + self.issues[1]["body"].replace("900", "901")
        binding = self.codex_order(1302, self.codex_due)
        binding["body"] = binding["body"].replace("local_engineer", "someone_else", 1)
        self.codex_order(1303, self.codex_due)
        self.comment(1303, "工程师｜Codex｜`local_engineer`\n```agent-waker-binding\n{bad}\n```",
                     "2026-11-09T01:59:00Z")
        self.codex_order(1304)
        self.comment(1304, "工程师｜Codex｜`local_engineer`\n```agent-waker-binding\n{bad}\n```",
                     "2026-11-09T01:59:00Z")
        self.codex_tick("02:00:00")
        self.codex_tick("03:00:00")
        self.assertEqual(self.codex_checks(), [])

    def test_codex_check_records_not_keywords(self):
        leader = self.codex_start()
        self.codex_order(1300)
        self.codex_order(1301, self.codex_due)
        self.codex_order(1302, self.codex_due)
        self.codex_order(1303)
        self.codex_tick("02:00:00")
        self.comment(1300, "这里讨论 agent-waker-binding 的用法", "2026-11-09T02:01:00Z")
        self.comment(1301, "工程师｜Codex｜`local_engineer`\n【工程师 · #1301 v1 已接手今天 10:00 约定的复核】",
                     "2026-11-09T02:02:00Z")
        self.comment(1302, f"组长｜Codex｜`{leader}`\n【组长 · #1302 到点回执】\n10:00 到点已转发",
                     "2026-11-09T02:02:00Z")
        self.comment(1303, f"组长｜Codex｜`{leader}`\n【组长 · #1303 已建工程师会话】\n执行端：other",
                     "2026-11-09T02:03:00Z")
        self.codex_tick("02:20:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1300, 1303])

    def test_codex_check_binding_seen_while_held_cannot_revert_to_first_dispatch(self):
        self.codex_start()
        self.codex_order(1300)
        self.codex_tick("02:00:00")
        self.queue.side_effect = OSError("unknown")
        self.comment(1300, self.binding_body("进行中", self.codex_endpoint), "2026-11-09T02:01:00Z")
        with self.assertRaises(OSError):
            self.codex_tick("02:01:00")
        self.comments["1300"].pop()
        self.queue.side_effect = None
        tick_compat(self.path, resolution=("lead_unsent", self.lead_state()["pending"]["id"]))
        self.codex_tick("02:21:00")
        self.assertEqual(self.codex_checks(), [])

    def test_codex_check_due_actions_and_edits(self):
        leader = self.codex_start()
        for n in range(1300, 1308):
            self.codex_order(n, self.codex_due)
        self.codex_tick("02:00:00")
        for n, action in enumerate(("已建工程师会话", "已留启动卡片", "唤醒异常", "已处理"), 1300):
            self.comment(n, f"组长｜Codex｜`{leader}`\n【组长 · #{n} v1 10:00 到点{action}】",
                         "2026-11-09T02:01:00Z")
        ack = "评审者｜Codex｜`local_engineer`\n【评审者 · #1304 v1 到点复核】\n已接手今天 10:00 约定的复核"
        response = self.comment(1304, ack, "2026-11-09T02:02:00Z")
        self.comment(1305, ack.replace("1304", "1305"), "2026-11-09T01:59:00Z")
        self.comment(1306, ack.replace("1304", "1306"), "2026-11-09T02:02:00Z")["updated_at"] = "2026-11-09T02:03:00Z"
        self.comment(1307, ack.replace("1304", "1307").replace("今天", "2026-11-08 "), "2026-11-09T02:02:00Z")
        self.codex_tick("02:10:00")
        response.update(body="已归档", updated_at="2026-11-09T02:11:00Z")
        self.codex_tick("02:20:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1305, 1306, 1307])

    def test_codex_check_pause_and_version_recovery(self):
        self.codex_start()
        for n in range(1300, 1305):
            self.codex_order(n)
        binding = self.codex_order(1305, self.codex_due)
        self.codex_tick("02:00:00")
        pointer = self.issues[0]["body"]
        self.issues[0]["body"] = pointer.replace("{", '{"state":"等负责人",')
        self.issues[1]["body"] = "撤销"
        self.issues[2]["state"] = "closed"
        self.issues[3]["labels"] = []
        source = self.comments["1304"][0]
        source["body"] = source["body"].replace(self.codex_endpoint, "test-host-claude")
        with patch.object(self, "pages", side_effect=RuntimeError("read")), self.assertRaises(RuntimeError):
            self.codex_tick("02:20:00")
        self.codex_handover(1305)
        self.codex_tick("02:25:00")
        self.assertEqual(self.codex_checks(), [])
        binding["body"] = binding["body"].replace("v1", "v2")
        self.codex_tick("02:27:00")
        number, recipient, line = self.one_codex_check()
        self.assertEqual((number, recipient), (1305, "local_next"))
        self.assertIn("27 分钟", line)
        self.assertIn("v2", line)
        self.issues[0]["body"] = pointer
        self.codex_tick("02:28:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1305, 1300])

    def test_codex_check_delayed_first_dispatch_and_held_batch(self):
        leader = self.codex_start()
        self.codex_tick("01:58:00")
        self.codex_order(1300)
        self.comment(1300, f"组长｜Codex｜`{leader}`\n【组长 · #1300 已建工程师会话】",
                     "2026-11-09T01:58:30Z")
        self.queue.side_effect = OSError("hold")
        self.comment(1300, "普通留言", "2026-11-09T01:59:00Z")
        with self.assertRaises(OSError):
            self.codex_tick("01:59:00")
        self.codex_order(1301)
        self.codex_tick("02:00:00")
        self.queue.side_effect = None
        tick_compat(self.path, resolution=("lead_sent", self.lead_state()["pending"]["id"]))
        self.codex_tick("02:20:00")
        self.assertEqual(self.one_codex_check()[0], 1301)
        self.assertIn("20 分钟", self.one_codex_check()[2])

    def test_codex_check_uncertain_event_inputs(self):
        self.codex_start()
        bindings = [self.codex_order(n, self.codex_due) for n in range(1300, 1310)]
        self.codex_tick("01:59:59")
        self.issues[0]["body"] = "bad pointer"
        self.issues[1]["body"] = self.issues[1]["body"].replace("v1", "v2")
        self.comments["1302"][0]["body"] = self.comments["1302"][0]["body"].replace(LEAD, "foreign")
        bindings[3]["body"] = "损坏"
        self.comments["1304"].remove(bindings[4])
        bindings[5]["body"] = self.binding_body("unknown", self.codex_endpoint)
        bindings[6]["body"] = bindings[6]["body"].replace("local_engineer", "bad id")
        bindings[7]["body"] = bindings[7]["body"].replace("+08:00", "")
        bindings[8]["body"] = bindings[8]["body"].replace("v1", "v2")
        self.issues[9]["body"] = self.issues[9]["body"].replace("900", "999")
        self.codex_tick("02:20:00")
        self.codex_tick("04:00:00")
        self.assertEqual(self.codex_checks(), [])
        self.assertIn("绑定损坏", str(self.queue.call_args_list))
        self.assertNotIn("仍在等到点", str(self.queue.call_args_list))

    def test_codex_check_recheck_after_interruption(self):
        leader = self.codex_start()
        for n in range(1300, 1303):
            self.codex_order(n, self.codex_due)
        with patch.object(watch, "PROJECT_NAME", "alpha"):
            self.codex_tick("02:24:00")
            self.duty = duty_body("待登记")
            self.codex_tick("02:25:00")
            self.duty = duty_body()
            self.register("local_wrong")
            self.codex_tick("02:26:00")
            self.assertFalse(self.queue.called)
            self.register()
            self.comment(1300, f"组长｜Codex｜`{leader}`\n【组长 · #1300 10:00 到点已转发】",
                         "2026-11-09T02:26:30Z")
            self.queue.side_effect = OSError("unknown")
            with self.assertRaises(OSError):
                self.codex_tick("02:27:00")
            self.queue.side_effect = None
            self.codex_tick("02:28:00")
            self.assertEqual(self.queue.call_count, 1)
            held = self.lead_state()["pending"]["id"]
            self.comment(1301, "工程师｜Codex｜`local_engineer`\n已接手今天 10:00 约定的复核",
                         "2026-11-09T02:29:00Z")
            tick_compat(self.path, resolution=("lead_unsent", held))
            self.queue.reset_mock()
            self.codex_tick("02:30:00")
            self.codex_tick("02:31:00")
            self.assertEqual([n for n, _, _ in self.codex_checks()], [1302])

    def test_codex_check_same_host_route_scope(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        self.codex_order(1305, self.codex_due, "test-host-claude")
        routes = watch.ROUTE_CONFIGS
        for name, platform, configs in (
            ("alpha", "win32", {"custom": routes["codex"]}),
            ("beta", "win32", routes),
            ("mac", "darwin", routes),
            ("no-route", "win32", {}),
        ):
            with (self.subTest(name=name), patch.object(watch, "PROJECT_NAME", name),
                  patch.object(watch, "ESCALATE_REPO", f"example/{name}"),
                  patch.object(watch, "REPO", f"repos/example/{name}"),
                  patch.object(watch, "ROUTE_CONFIGS", configs)):
                self.path = self.inbox.parent / f"{name}.json"
                self.queue.reset_mock()
                self.codex_tick("02:00:00", platform)
                self.codex_tick("02:20:00", platform)
                self.codex_tick("03:00:00", platform)
                covered = name in ("alpha", "beta")
                self.assertEqual(len(self.codex_checks()), int(covered))
                if covered:
                    self.assertIn(f"example/{name}", self.codex_checks()[0][2])
                self.assertEqual(str(self.queue.call_args_list).count("仍在等到点"), 1 if covered else 2)

    def test_codex_check_original_delivery_and_split_hosts(self):
        route = make_config(self.path.parent)["routes"]["codex"]
        self.codex_start()
        for name, enabled, routes in (("both", True, {"target": route}),
                                      ("dispatcher", False, {"target": route}), ("lead", True, {})):
            with self.subTest(name=name):
                root = self.path.parent / name
                watch.configure(make_config(root, first_mate={"enabled": enabled}, routes=routes))
                self.issues.clear()
                self.comments.clear()
                self.queue.reset_mock()
                path = root / "state.json"
                with (patch.object(watch.sys, "platform", "win32"),
                      patch.object(watch, "github_pages", side_effect=self.pages),
                      patch.object(watch, "github_issue", side_effect=self.get_issue),
                      patch.object(watch, "pr_ci_results", return_value={}),
                      patch.object(watch, "first_mate_registered", return_value=LEAD),
                      patch.object(watch, "first_mate_codex", return_value=True),
                      patch.object(watch, "post_escalations"), patch.object(watch, "run_command") as command,
                      patch.object(watch, "deliver_route", return_value="queued") as dispatch,
                      patch.object(watch, "utc_now") as now):
                    now.return_value = "2026-11-09T01:59:00Z"
                    watch.tick(path, deliver_first_mate_fn=self.queue)
                    self.codex_order(1304)
                    self.codex_order(1305, self.codex_due)
                    for at in ("02:00:00", "02:20:00", "03:00:00"):
                        now.return_value = f"2026-11-09T{at}Z"
                        watch.tick(path, deliver_first_mate_fn=self.queue)
                    command.assert_not_called()
                    if routes:
                        dispatch.assert_called_once()
                        self.assertIn("新单", dispatch.call_args.args[1])
                        self.assertIn("到点（next_wake_at）", dispatch.call_args.args[1])
                    else:
                        dispatch.assert_not_called()
                    self.assertEqual(len(self.codex_checks()), 2 if name == "both" else 0)
                    self.assertEqual(str(self.queue.call_args_list).count("仍在等到点"), int(name == "lead"))
                    if not enabled:
                        self.queue.assert_not_called()

    def test_codex_check_review_101_1_102_f1_action_statements(self):
        leader = self.codex_start()
        manager = f"组长｜Codex｜`{leader}`"
        worker = "工程师｜Codex｜`local_engineer`"
        cases = [
            (manager, "回执", "已转发今天 10:00 到点通知", False),
            (manager, "唤醒异常", "今天 10:00 到点：已取到原通知，未能唤醒原工程师", False),
            (worker, "本轮回复", "今天 10:00 的复核已接手", False),
            (worker, "复核", "本轮回复。\n已接手今天 10:00 约定的复核。", False),
            (manager, "回执", "今天 10:00 到点已转发", False),
            (manager, "回执", "10:00 到点已转发的是昨天的约定，今天这次还没处理", True),
            (worker, "复核", "已接手今天 10:00 约定的复核是上轮的示例，本次仍在等通知。", True),
            (worker, "复核", "已接手今天 10:00 约定的复核？", True),
            (manager, "回执", "已转发今天 09:00 到点通知", True),
            (worker, "复核", "示例：\n```\n已接手今天 10:00 约定的复核\n```", True),
            (manager, "首派已处理？", "尚未处理", True),
        ]
        for n, (_, title, _, _) in enumerate(cases, 1300):
            self.codex_order(n, None if "首派" in title else self.codex_due)
        self.codex_tick("02:00:00")
        for n, (header, title, text, _) in enumerate(cases, 1300):
            role = header.split("｜")[0]
            self.comment(n, f"{header}\n【{role} · #{n} {title}】\n{text}", "2026-11-09T02:02:00Z")
        self.codex_tick("02:20:00")
        self.codex_tick("03:01:00")
        self.assertIn("#1301 ", self.queue.call_args_list[0].args[0])  # original exception signal
        numbers = [n for n, _, _ in self.codex_checks()]
        for n, (_, title, text, expected) in enumerate(cases, 1300):
            with self.subTest(case=(title, text)):
                self.assertEqual(numbers.count(n), int(expected))

    def test_codex_check_review_101_2_102_f1_receipt_session(self):
        leader = self.codex_start()
        bindings = [self.codex_order(n, self.codex_due) for n in range(1300, 1304)]
        self.codex_tick("02:00:00")
        for n, suffix in enumerate(("】\n收件会话：`local_engineer`", "给 local_engineer】",
                                    "】", "给 local_engineer】"), 1300):
            self.comment(n, f"组长｜Codex｜`{leader}`\n【组长 · #{n} 10:00 到点已转发{suffix}",
                         "2026-11-09T02:02:00Z")
        self.codex_tick("02:03:00")
        for binding in bindings[:3]:
            binding.update(body=binding["body"].replace("local_engineer", "worker_b"),
                           updated_at="2026-11-09T02:04:00Z")
        self.codex_tick("02:20:00")
        self.codex_tick("02:21:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1300, 1301, 1302])
        self.assertTrue(all("worker_b" in line for _, _, line in self.codex_checks()))

    def test_codex_check_review_101_3_102_f4_binding_history(self):
        self.codex_start()
        for n in (1300, 1301, 1302):
            self.codex_order(n, self.codex_due)
        self.comment(1300, '工程师｜Claude｜`old`\n执行端：test-host-claude\n'
                           '```agent-waker-binding\n{"endpoint":"test-host-claude", broken}\n```',
                     "2026-11-09T00:55:00Z")
        self.comment(1301, '工程师｜Codex｜`unknown`\n```agent-waker-binding\n{broken}\n```',
                     "2026-11-09T01:03:00Z")
        latest = self.comment(1302, self.binding_body("进行中", self.codex_endpoint).replace("local_engineer", "b"),
                              "2026-11-09T01:04:00Z")
        self.codex_tick("02:00:00")
        self.comments["1302"].remove(latest)
        self.codex_tick("02:20:00")
        self.codex_tick("03:01:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1300])
        latest.update(body=self.binding_body("等到点", self.codex_endpoint, next_wake_at=self.codex_due)
                      .replace("local_engineer", "b"), updated_at="2026-11-09T03:02:00Z")
        self.comments["1302"].append(latest)
        self.codex_tick("03:02:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1300, 1302])

    def test_codex_check_review_101_4_legacy_handover(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        self.codex_tick("01:59:00", platform="darwin", deliver=Mock(return_value="queued"),
                        snapshot=lambda: watch.collect_managers(pages=self.pages, now="2026-11-09T01:59:00Z")["codex"])
        old = json.loads(self.path.read_bytes())["codex"]["baseline"]["issues"]["1304"]
        self.assertNotIn("dispatch_comment", old)
        self.duty = duty_body("local_next")
        self.register_codex("local_next")
        self.codex_order(1305, self.codex_due)  # no tracked dispatch for this issue
        self.codex_tick("02:20:00")
        self.codex_tick("03:00:00")
        self.assertEqual([(n, r) for n, r, _ in self.codex_checks()], [(1304, "local_next")])

    def test_codex_check_review_102_f2_upgrade_while_paused(self):
        self.codex_start()
        binding = self.codex_order(1304, self.codex_due)
        self.codex_order(1305, self.codex_due)
        self.codex_tick("01:59:00", platform="darwin")
        self.codex_tick("03:00:00", platform="darwin")
        self.assertEqual(str(self.queue.call_args_list).count("仍在等到点"), 2)
        pointer = self.issues[0]["body"]
        for issue in self.issues:
            issue["body"] = pointer.replace("{", '{"state":"等负责人",')
        self.codex_tick("03:01:00")
        for issue in self.issues:
            issue["body"] = pointer
        binding["body"] = binding["body"].replace("local_engineer", "worker_b")
        self.codex_tick("03:02:00")
        self.codex_tick("03:03:00")
        self.assertEqual(self.one_codex_check()[0], 1304)
        self.assertIn("worker_b", self.one_codex_check()[2])

    def test_codex_check_review_101_5_102_f3_route_toggle(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        self.codex_tick("02:00:00")
        self.codex_tick("02:20:00")
        self.assertEqual(self.one_codex_check()[0], 1304)
        with patch.object(watch, "ROUTE_CONFIGS", {}):
            self.codex_order(1305, self.codex_due)
            self.codex_tick("02:59:59")
            self.assertNotIn("仍在等到点", str(self.queue.call_args_list))
            self.codex_tick("03:00:00")
            self.assertIn("#1305 ", self.queue.call_args.args[0])
            self.assertEqual(str(self.queue.call_args_list).count("仍在等到点"), 1)
        self.codex_tick("03:01:00")
        self.assertEqual(self.one_codex_check()[0], 1304)

    def test_codex_check_review_102_skipped_registration(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        self.codex_tick("02:00:00")
        self.register("wrong")
        self.codex_tick("02:20:00")
        self.queue.assert_not_called()
        self.register()
        self.codex_tick("02:21:00")
        self.codex_tick("02:22:00")
        self.assertEqual(self.one_codex_check()[0], 1304)

    def test_codex_check_review_101_4_legacy_foreign_dispatch(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        source = self.comments["1304"][0]
        source["body"] = source["body"].replace(LEAD, "foreign")
        group = Mock(return_value="queued")
        for at in ("01:59:00", "02:20:00", "02:21:00"):
            self.codex_tick(at, deliver=group, snapshot=self.codex_managers)
        group.assert_not_called()
        self.assertEqual(self.codex_checks(), [])

    def test_codex_check_review_102_f4_deleted_binding_across_renewal(self):
        self.codex_start()
        old = self.codex_order(1304, self.codex_due)
        current = self.comment(1304, self.binding_body("进行中", self.codex_endpoint).replace("local_engineer", "b"),
                               "2026-11-09T01:05:00Z")
        self.codex_handover(1304)
        for binding in (old, current):
            binding["body"] = binding["body"].replace("v1", "v2")
        self.codex_tick("02:25:00")
        self.comments["1304"].remove(current)
        self.codex_tick("02:26:00")
        self.codex_tick("02:27:00")
        self.assertEqual(self.codex_checks(), [])

    def test_codex_check_handover_receipt_belongs_to_original_wait(self):
        leader = self.codex_start()
        cases = ("edit", "new", "edit-delayed", "new-delayed", "same", "explicit", "worker", "forward")
        bindings = {case: self.codex_order(n, self.codex_due) for n, case in enumerate(cases, 1300)}
        for n, case in enumerate(cases, 1300):
            target = "给 local_engineer" if case == "explicit" else ""
            self.comment(n, f"组长｜Codex｜`{leader}`\n【组长 · #{n} 10:00 到点已转发{target}】",
                         "2026-11-09T02:05:00Z")
        self.codex_tick("02:06:00")
        self.codex_tick("02:20:00")
        self.assertEqual(self.codex_checks(), [])

        for n, case in enumerate(cases, 1300):
            if case.endswith("-delayed"):
                self.codex_handover(n)
        self.codex_tick("02:25:01")
        self.codex_tick("02:25:10")
        for n, case in enumerate(cases, 1300):
            if not case.endswith("-delayed"):
                self.codex_handover(n)
            binding = bindings[case]
            body = binding["body"].replace("v1", "v2")
            if case != "same":
                body = body.replace("local_engineer", "worker_b")
            if case.startswith("new"):
                self.comment(n, body, "2026-11-09T02:25:15Z")
            else:
                binding.update(body=body, updated_at="2026-11-09T02:25:15Z")
            if case == "worker":
                self.comment(n, "工程师｜Codex｜`worker_b`\n已接手今天 10:00 约定的复核", "2026-11-09T02:25:30Z")
            if case == "forward":
                self.comment(n, f"组长｜Codex｜`{leader}`\n【组长 · #{n} 10:00 到点已转发】",
                             "2026-11-09T02:25:30Z")
        self.codex_tick("02:26:00")
        self.codex_tick("03:27:00")
        for n, case in enumerate(cases, 1300):
            with self.subTest(case=case):
                recipients = [(recipient, "worker_b" in line) for issue, recipient, line in self.codex_checks()
                              if issue == n]
                should_alert = case not in ("same", "worker", "forward")
                self.assertEqual(recipients, [("local_next", True)] if should_alert else [])
                self.assertEqual(watch._codex_event(str(n), self.codex_endpoint,
                                                    {"session": "worker_b", "due": "2026-11-09T02:00:00Z"})
                                 in self.lead_state()["codex_answered"], case in ("worker", "forward"))

    def test_codex_check_103_f1_same_second_receipt(self):
        leader = self.codex_start()
        bindings = [self.codex_order(n, self.codex_due) for n in (1300, 1301, 1302)]
        self.codex_tick("02:00:00")
        same = "2026-11-09T02:02:00Z"
        for n in (1300, 1301, 1302):
            self.comment(n, f"组长｜Codex｜`{leader}`\n【组长 · #{n} 10:00 到点已转发】", same)
        self.codex_tick("02:02:00")
        for binding in bindings:
            binding.update(body=binding["body"].replace("local_engineer", "worker_b"), updated_at=same)
        self.comment(1301, f"组长｜Codex｜`{leader}`\n10:00 到点已转发给 worker_b", same)
        self.comment(1302, "工程师｜Codex｜`worker_b`\n已接手今天 10:00 约定的复核", same)
        self.codex_tick("02:20:00")
        self.assertEqual(self.one_codex_check()[0], 1300)

    def test_codex_check_103_f2_104_f4_exception_diagnostics(self):
        leader = self.codex_start()
        cases = [
            "【唤醒异常】本轮没有 create_thread。",
            "【组长 · #1301 v1 唤醒异常】\n本轮没有 create_thread，首派未处理。",
            "【组长 · #1302 v1 10:00 到点唤醒异常｜原会话无响应】",
            "【组长 · #1303 唤醒异常】\n今天 10:00 到点：已取到原通知，未能唤醒原工程师。未转发。",
            "【组长 · #1304 10:00 到点唤醒异常】\n已取件，转发工具报错，原工程师尚未接手。",
            "【组长 · #1305 09:00 到点唤醒异常｜原会话无响应】",
            "【组长 · #1306 10:00 到点唤醒异常？】",
            "【组长 · #1307 唤醒异常】\n昨天 10:00 到点：已取到原通知，未能唤醒原工程师。",
        ]
        for n in range(1300, 1300 + len(cases)):
            self.codex_order(n, None if n < 1302 else self.codex_due)
        self.codex_tick("02:00:00")
        for n, body in enumerate(cases, 1300):
            self.comment(n, f"组长｜Codex｜`{leader}`\n{body}", "2026-11-09T02:03:00Z")
        self.codex_tick("02:04:00")
        for n in range(1300, 1305):
            self.assertIn(f"#{n} ", self.queue.call_args.args[0])
        self.codex_tick("02:20:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1305, 1306, 1307])

    def test_codex_check_103_f3_104_paused_binding_deleted(self):
        self.codex_start()
        self.codex_order(1300, self.codex_due)
        self.codex_order(1301)
        self.codex_tick("02:00:00")
        pointer = self.issues[0]["body"]
        for issue in self.issues:
            issue["body"] = pointer.replace("{", '{"state":"等负责人",')
        for n in (1300, 1301):
            self.comment(n, self.binding_body("等到点", self.codex_endpoint,
                                               next_wake_at="2026-11-09T02:30:00Z"), "2026-11-09T02:14:00Z")
        self.codex_tick("02:15:00")
        for n in (1300, 1301):
            self.comments[str(n)].pop()
        for issue in self.issues:
            issue["body"] = pointer
        self.codex_tick("02:20:00")
        self.codex_tick("03:00:00")
        self.assertEqual(self.codex_checks(), [])

    def test_codex_check_103_f3_pause_while_held(self):
        self.codex_start()
        self.codex_order(1300)
        self.codex_order(1301, self.codex_due)
        self.codex_tick("02:00:00")
        self.comment(1300, "留言", "2026-11-09T02:01:00Z")
        self.queue.side_effect = OSError("hold")
        with self.assertRaises(OSError):
            self.codex_tick("02:02:00")
        self.queue.side_effect = None
        pointer = self.issues[0]["body"]
        for issue in self.issues:
            issue["body"] = pointer.replace("{", '{"state":"等负责人",')
            self.comment(issue["number"], self.binding_body("进行中", self.codex_endpoint),
                         "2026-11-09T02:14:00Z")
        self.codex_tick("02:15:00")
        for issue in self.issues:
            self.comments[str(issue["number"])].pop()
            issue["body"] = pointer
        tick_compat(self.path, resolution=("lead_sent", self.lead_state()["pending"]["id"]))
        self.codex_tick("02:20:00")
        self.codex_tick("03:00:00")
        self.assertEqual(self.codex_checks(), [])

    def test_codex_check_104_f1_delivery_identity_before_snapshot_change(self):
        self.codex_start()
        binding = self.codex_order(1304, self.codex_due)
        self.codex_tick("01:59:00", platform="darwin")
        self.codex_tick("03:00:00", platform="darwin")
        original = binding["body"]
        binding.update(body=original.replace("local_engineer", "worker_b"), updated_at="2026-11-09T03:01:00Z")
        self.codex_tick("03:01:00", platform="darwin")
        self.assertIn("local_engineer", str(self.lead_state()["last_delivery"]["changes"]))
        self.assertEqual(self.lead_state()["baseline"]["issues"]["1304"]["wake"]["session"], "worker_b")
        self.codex_tick("03:21:00")
        binding.update(body=original, updated_at="2026-11-09T03:22:00Z")
        self.codex_tick("03:22:00")
        self.assertIn("worker_b", self.one_codex_check()[2])

    def test_codex_check_104_f1_unknown_legacy_delivery(self):
        self.codex_start()
        binding = self.codex_order(1304, self.codex_due)
        self.codex_tick("01:59:00", platform="darwin")
        self.codex_tick("03:00:00", platform="darwin")
        self.comment(1304, "其他投递覆盖了上一条回执", "2026-11-09T03:01:00Z")
        self.codex_tick("03:01:00", platform="darwin")
        binding["body"] = binding["body"].replace("local_engineer", "worker_b")
        self.codex_tick("03:21:00")
        self.assertFalse(self.codex_checks())
        self.assertNotIn("codex_notified", self.lead_state()["baseline"])

    def codex_managers(self):
        previous = json.loads(self.path.read_bytes())["codex"]["baseline"] if self.path.exists() else {}
        return watch.collect_managers(pages=self.pages, get_issue=self.get_issue,
                                      previous={"codex": previous})["codex"]

    def test_codex_check_104_f2_migrated_single_project_ownership(self):
        self.codex_start()
        self.codex_order(1304, self.codex_due)
        self.codex_order(1305, self.codex_due)
        source = self.comments["1305"][0]
        source["body"] = source["body"].replace(LEAD, "foreign")
        self.codex_tick("01:59:00", platform="darwin", deliver=Mock(return_value="queued"),
                        snapshot=lambda: watch.collect_managers(pages=self.pages)["codex"])
        self.register_codex("local_next")
        self.duty = duty_body("local_next")
        with patch.object(watch, "PROJECT_NAME", "alpha"):
            for at in ("02:21:00", "02:22:00"):
                self.codex_tick(at, snapshot=self.codex_managers, deliver=Mock(return_value="queued"))
        self.assertEqual([(n, r) for n, r, _ in self.codex_checks()], [(1304, "local_next")])

    def test_codex_check_exact_dispatch_after_prior_handover(self):
        self.codex_start()
        for n in range(1300, 1305):
            self.codex_order(n, None if n == 1301 else self.codex_due)
        with patch.object(watch, "PROJECT_NAME", "alpha"):
            self.codex_tick("01:59:00", platform="darwin", snapshot=self.codex_managers, deliver=Mock(return_value="queued"))
            self.duty = duty_body("local_next")
            self.register_codex("local_next")
            self.codex_tick("02:06:00", platform="darwin", snapshot=self.codex_managers, deliver=Mock(return_value="queued"))
            state = json.loads(self.path.read_bytes())
            self.assertEqual(state["first_mate"]["baseline"]["on_duty"], "local_next")
            for item in state["codex"]["baseline"]["issues"].values():
                self.assertEqual((item["dispatch_comment"], item["dispatch_first_mate"]), ("900", LEAD))

            self.comments["1302"][0]["body"] = self.comments["1302"][0]["body"].replace(LEAD, "foreign")
            self.comments["1303"][0]["body"] = self.comments["1303"][0]["body"].replace(LEAD, "foreign", 1)
            self.comments["1304"][0]["id"] = 901
            self.issues[4]["body"] = self.issues[4]["body"].replace("900", "901")
            self.codex_order(1305, self.codex_due)  # new dispatch from the former lead
            self.codex_tick("02:21:00")
            self.codex_tick("02:40:59")
            self.assertEqual([(n, r) for n, r, _ in self.codex_checks()], [(1300, "local_next")])
            self.codex_tick("02:41:00")
            self.codex_tick("03:25:00")
            self.assertEqual([(n, r) for n, r, _ in self.codex_checks()], [(1300, "local_next"), (1301, "local_next")])

    def test_codex_check_105_106_previous_waiting_session(self):
        for phase in ("paused", "legacy", "unconfirmed", "active"):
            with self.subTest(phase=phase):
                self.path = self.inbox.parent / f"{phase}.json"
                self.issues.clear()
                self.duty = duty_body()
                leader = self.codex_start()
                binding = self.codex_order(1304, self.codex_due)
                pointer = self.issues[0]["body"]
                self.comment(1304, f"组长｜Codex｜`{leader}`\n10:00 到点已转发", "2026-11-09T02:02:00Z")
                if phase == "paused":
                    self.issues[0]["body"] = pointer.replace("{", '{"state":"等负责人",')
                if phase == "unconfirmed":
                    binding["body"] = binding["body"].replace("v1", "v0")
                self.codex_tick("02:03:00", platform="darwin" if phase == "legacy" else "win32")
                self.issues[0]["body"] = pointer
                binding.update(body=binding["body"].replace("local_engineer", "worker_b").replace("v0", "v1"),
                               updated_at="2026-11-09T02:04:00Z")
                self.codex_tick("02:20:00")
                self.codex_tick("03:01:00")
                self.assertIn("worker_b", self.one_codex_check()[2])

    def test_codex_check_105_106_binding_edits_do_not_erase_acceptance(self):
        self.codex_start()
        bindings = [self.codex_order(n, self.codex_due) for n in range(1300, 1304)]
        self.codex_tick("02:00:00")
        for n, binding in enumerate(bindings, 1300):
            updated = binding["body"].replace("local_engineer", "worker_b")
            if n == 1300:
                self.comment(n, updated, "2026-11-09T02:05:00Z")
            else:
                binding.update(body=updated, updated_at="2026-11-09T02:05:00Z")
            if n == 1302:
                self.issues[n - 1300]["body"] = self.issues[n - 1300]["body"].replace("{", '{"state":"等负责人",')
            if n == 1303:
                binding["body"] = updated.replace("v1", "v0")
        self.codex_tick("02:05:30")
        for n in range(1300, 1304):
            self.comment(n, "工程师｜Codex｜`worker_b`\n已接手今天 10:00 约定的复核", "2026-11-09T02:06:00Z")
        for n in (1300, 1301):
            binding = self.comments[str(n)][-2]
            binding.update(body=binding["body"] + "\n文字修订", updated_at="2026-11-09T02:07:00Z")
        self.issues[2]["body"] = self.issues[0]["body"]
        for n, binding in enumerate(bindings, 1300):
            self.codex_handover(n)
            current = self.comments[str(n)][-3]
            current.update(body=current["body"].replace("v1", "v2").replace("v0", "v2"),
                           updated_at="2026-11-09T02:27:00Z")
        self.codex_tick("02:28:00")
        self.assertEqual(self.codex_checks(), [])

    def test_codex_check_106_f2_edit_before_first_poll(self):
        self.codex_start()
        old = self.codex_order(1300, self.codex_due)
        self.codex_order(1301, self.codex_due)
        self.codex_tick("02:00:00")
        for n in (1300, 1301):
            body = old["body"].replace("local_engineer", "worker_b")
            if n == 1300:
                binding = self.comment(n, body, "2026-11-09T02:05:00Z")
            else:
                binding = self.comments[str(n)][1]
            self.comment(n, "工程师｜Codex｜`worker_b`\n已接手今天 10:00 约定的复核", "2026-11-09T02:06:00Z")
            binding.update(body=body + "\n仅改文字", updated_at="2026-11-09T02:07:00Z")
        self.codex_tick("02:20:00")
        self.assertEqual(self.codex_checks(), [])

    def test_codex_check_105_106_same_second_both_orders(self):
        leader = self.codex_start()
        bindings = [self.codex_order(n, self.codex_due) for n in range(1300, 1303)]
        self.codex_tick("02:00:00")
        stamp = "2026-11-09T02:05:00Z"
        for n, binding in enumerate(bindings, 1300):
            binding.update(body=binding["body"].replace("local_engineer", "worker_b"), updated_at=stamp)
            replies = [f"组长｜Codex｜`{leader}`\n10:00 到点已转发", "工程师｜Codex｜`worker_b`\n已接手今天 10:00 约定的复核"]
            if n == 1301:
                replies.reverse()
            if n == 1302:
                replies.pop()
            for reply in replies:
                self.comment(n, reply, stamp)
        self.codex_tick("02:20:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1302])

    def test_codex_check_105_f3_title_dates(self):
        self.codex_start()
        dates = ["昨天", "今天", "2026-11-08", "2026-11-09"]
        for n in range(1300, 1304):
            self.codex_order(n, self.codex_due)
        self.codex_tick("02:00:00")
        for n, date in enumerate(dates, 1300):
            self.comment(n, f"工程师｜Codex｜`local_engineer`\n【工程师 · #{n} 补记{date}的到点复核】\n已接手10:00约定的复核",
                         "2026-11-09T02:05:00Z")
        self.codex_tick("02:20:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1300, 1302])

    def test_codex_check_106_f3_multiple_previous_endpoints(self):
        self.codex_start()
        b = self.codex_order(1304, self.codex_due)
        self.codex_tick("01:54:00", platform="darwin")
        source = self.comments["1304"][0]
        source["body"] = source["body"].replace(self.codex_endpoint, "test-host-claude")
        self.comment(1304, self.binding_body("等到点", next_wake_at=self.codex_due).replace("local_engineer", "worker_a"),
                     "2026-11-09T01:55:00Z")
        self.codex_tick("01:58:00", platform="darwin")
        self.codex_tick("03:00:00", platform="darwin")
        state = self.lead_state()
        self.assertIn("worker_a", str(state["last_delivery"]["changes"]))
        self.assertEqual(len(state["baseline"]["issues"]["1304"]["bound"]), 2)
        self.codex_handover(1304)
        new = self.comments["1304"][-1]
        new["body"] = new["body"].replace("test-host-claude", self.codex_endpoint)
        b.update(body=b["body"].replace("v1", "v2"), updated_at="2026-11-09T03:02:00Z")
        self.codex_tick("03:03:00")
        self.codex_tick("03:04:00")
        self.assertIn("local_engineer", self.one_codex_check()[2])
        b.update(body=b["body"].replace("local_engineer", "worker_a"), updated_at="2026-11-09T03:05:00Z")
        self.codex_tick("03:06:00")
        self.assertEqual(len(self.codex_checks()), 1)  # same session and instant but original route unclear

    def test_codex_check_107_f1_f2_midnight_dates(self):
        leader = self.codex_start()
        worker = "工程师｜Codex｜`local_engineer`"
        manager = f"组长｜Codex｜`{leader}`"
        cases = [
            (worker, "复核", "已接手昨天 23:59 约定的复核", 0),
            (manager, "转发回执", "昨天 23:59 到点已转发", 0),
            (worker, "2026-11-09 到点复核", "已接手 23:59 约定的复核", 0),
            (worker, "昨天的到点复核", "已接手 23:59 约定的复核", 0),
            (worker, "复核", "已接手 2026-11-09 23:59 约定的复核", 0),
            (worker, "复核", "已接手 23:59 约定的复核", 1),
            (worker, "复核", "已接手今天 23:59 约定的复核", 1),
            (manager, "2026-11-10 到点复核", "昨天 23:59 到点已转发", 1),
            (manager, "2026-11-09 到点复核", "今天 23:59 到点已转发", 1),
            (manager, "昨天的到点复核", "23:58 到点已转发", 1),
            (manager, "2026-11-09 23:58 到点复核", "23:59 到点已转发", 1),
            (worker, "补记上一轮到点复核", "已接手昨天 23:59 约定的复核", 1),
        ]
        for n in range(1300, 1300 + len(cases)):
            self.codex_order(n, "2026-11-09T23:59:00+08:00")
        self.codex_tick("15:59:00")
        for n, (sender, title, text, _) in enumerate(cases, 1300):
            self.comment(n, f"{sender}\n【{sender.split('｜')[0]} · #{n} {title}】\n{text}", "2026-11-09T16:05:00Z")
        self.codex_tick("16:18:59")
        self.assertEqual(self.codex_checks(), [])
        self.codex_tick("16:19:00")
        self.codex_tick("16:20:00")
        counts = [n for n, _, _ in self.codex_checks()]
        for n, (_, title, body, expected) in enumerate(cases, 1300):
            with self.subTest(title=title, body=body):
                self.assertEqual(counts.count(n), expected)

    def test_codex_check_107_f2_previous_round_title(self):
        leader = self.codex_start()
        self.codex_order(1300, self.codex_due)
        self.codex_order(1301, self.codex_due)
        self.codex_tick("02:00:00")
        for n, label in ((1300, "补记上一轮"), (1301, "本轮")):
            self.comment(n, f"组长｜Codex｜`{leader}`\n【组长 · #{n} {label}到点复核】\n10:00 到点已转发。",
                         "2026-11-09T02:11:00Z")
        self.codex_tick("02:20:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1300])

    def test_codex_check_108_f2_missing_old_session(self):
        for phase in ("cold", "paused-legacy", "observed"):
            with self.subTest(phase=phase):
                self.path = self.inbox.parent / f"{phase}.json"
                self.issues.clear()
                leader = self.codex_start()
                bindings = [self.codex_order(n, self.codex_due) for n in range(1300, 1304)]
                pointer = self.issues[0]["body"]
                if phase == "observed":
                    self.codex_tick("02:00:00")
                for n in range(1300, 1304):
                    self.comment(n, f"组长｜Codex｜`{leader}`\n10:00 到点已转发", "2026-11-09T02:02:00Z")
                if phase == "paused-legacy":
                    for issue in self.issues:
                        issue["body"] = pointer.replace("{", '{"state":"等负责人",')
                    self.codex_tick("02:03:00", platform="darwin")
                    for issue in self.issues:
                        issue["body"] = pointer
                for binding in bindings[:3]:
                    binding.update(body=binding["body"].replace("local_engineer", "worker_b"),
                                   updated_at="2026-11-09T02:04:00Z")
                self.comment(1301, "工程师｜Codex｜`worker_b`\n已接手今天 10:00 约定的复核", "2026-11-09T02:04:00Z")
                self.comment(1302, f"组长｜Codex｜`{leader}`\n10:00 到点已转发", "2026-11-09T02:05:00Z")
                if phase == "observed":
                    bindings[3].update(body=bindings[3]["body"] + "\n仅改文字", updated_at="2026-11-09T02:04:00Z")
                self.codex_tick("02:06:00")
                self.codex_tick("02:20:00")
                self.codex_tick("02:25:00")
                self.assertEqual([n for n, _, _ in self.codex_checks()], [1300])

    def test_codex_check_107_f3_new_binding_after_legacy_delivery(self):
        self.codex_start()
        bindings = [self.codex_order(n, self.codex_due) for n in range(1300, 1306)]
        self.codex_tick("01:59:00", platform="darwin")
        self.codex_tick("03:00:00", platform="darwin")
        self.comment(1300, "普通留言覆盖最近的回执", "2026-11-09T03:01:00Z")
        self.codex_tick("03:01:00", platform="darwin")
        delivery = self.lead_state()["last_delivery"]
        self.assertEqual(delivery["at"], "2026-11-09T03:01:00Z")
        self.assertNotIn("仍在等到点", str(delivery))
        for n, old in enumerate(bindings, 1300):
            body = old["body"].replace("local_engineer", "worker_b")
            if n == 1301:  # this comment already existed, only the contents changed
                old.update(body=body, updated_at="2026-11-09T03:02:00Z")
            else:
                self.comment(n, old["body"] if n == 1302 else body,
                             delivery["at"] if n == 1303 else "2026-11-09T03:02:00Z")
        pointer = self.issues[4]["body"]
        self.issues[4]["body"] = pointer.replace("{", '{"state":"等负责人",')
        self.comment(1305, "工程师｜Codex｜`worker_b`\n已接手今天 10:00 约定的复核", "2026-11-09T03:02:30Z")
        self.codex_tick("03:03:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1300])
        self.issues[4]["body"] = pointer
        self.codex_tick("03:04:00")
        self.codex_tick("03:05:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1300, 1304])
        self.assertTrue(all("worker_b" in line for _, _, line in self.codex_checks()))

    def test_codex_check_107_f3_incomplete_or_migrated_marker(self):
        self.codex_start()
        for n in (1300, 1301, 1302):
            self.codex_order(n, self.codex_due)
        self.codex_tick("01:59:00", platform="darwin")
        self.codex_tick("03:00:00", platform="darwin")
        state = json.loads(self.path.read_bytes())
        lead = state["first_mate"]
        for n in ("1300", "1301"):
            del lead["last_delivery"]["changes"][n]
        del lead["baseline"]["issues"]["1300"]["wake"]["last_created"]
        del lead["baseline"]["issues"]["1301"]["wake"]
        watch.save(self.path, state)
        for n in (1300, 1301, 1302):
            self.comment(n, self.binding_body("等到点", self.codex_endpoint, next_wake_at=self.codex_due)
                         .replace("local_engineer", "worker_b"), "2026-11-09T03:02:00Z")
        self.codex_tick("03:03:00")
        self.assertEqual(self.one_codex_check()[0], 1302)
        baseline = self.lead_state()["baseline"]
        self.assertEqual(baseline["wake_notified"]["1302"], "2026-11-09T02:00:00Z")
        receipt = baseline["wake_receipts"]["1302"]
        self.assertEqual(json.loads(receipt)[-2:], ["local_engineer", "2026-11-09T02:00:00Z"])
        self.assertIn(receipt, baseline["codex_notified"])
        self.comment(1302, self.binding_body("等到点", self.codex_endpoint, next_wake_at=self.codex_due)
                     .replace("local_engineer", "worker_c"), "2026-11-09T03:04:00Z")
        self.codex_tick("03:05:00")
        self.assertEqual([n for n, _, _ in self.codex_checks()], [1302, 1302])
        baseline = self.lead_state()["baseline"]
        self.assertEqual(baseline["wake_notified"]["1302"], "2026-11-09T02:00:00Z")
        self.assertEqual(baseline["wake_receipts"]["1302"], receipt)
        self.assertIn(receipt, baseline["codex_notified"])

    def test_overdue_wake_at_sixty_minutes_once_per_due_time(self):
        self.register()
        binding = self.waiting_issue()
        self.tick()
        self.tick("2026-11-09T08:59:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T09:00:00Z")
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 17:00:00 卡住提醒｜会话 local_engineer 仍在等到点", text)
        self.assertIn("2026-11-09 16:00:00 +08:00", text)
        self.tick("2026-11-09T09:01:00Z")
        self.comment(1304, "组长｜Claude｜`local_leader`\n处理中", "2026-11-09T09:02:00Z")
        binding.update(body=self.binding_body("等到点", next_wake_at="2026-11-09T08:00:00Z"),
                       updated_at="2026-11-09T09:03:00Z")
        self.tick("2026-11-09T10:03:00Z")
        self.assertEqual(self.notices(), [])
        binding.update(body=self.binding_body("等到点", next_wake_at="2026-11-09T11:00:00Z"),
                       updated_at="2026-11-09T10:04:00Z")
        self.tick("2026-11-09T11:59:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T12:00:00Z")
        self.assertIn("2026-11-09 19:00:00 +08:00", self.take()[0])

    def test_overdue_wake_restarts_on_new_comment_but_not_edit(self):
        self.register()
        binding = self.waiting_issue()
        self.comment(1304, "组长｜Claude｜`local_leader`\n【唤醒异常】", "2026-11-09T08:05:00Z")
        self.tick("2026-11-09T08:05:00Z")
        binding["updated_at"] = "2026-11-09T08:55:00Z"
        self.tick("2026-11-09T09:04:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T09:05:00Z")
        self.assertIn("已连续 60 分钟无新评论", self.take()[0])

    def test_overdue_wake_skipped_delivery_retries(self):
        self.waiting_issue()
        self.tick()
        self.tick("2026-11-09T09:00:00Z")
        self.assertEqual(self.notices(), [])
        self.register()
        self.tick("2026-11-09T09:01:00Z")
        self.assertIn("仍在等到点", self.take()[0])

    def test_overdue_wake_ignores_ineligible_bindings(self):
        self.register()
        self.waiting_issue(1304, due="bad")
        self.waiting_issue(1305, due="2026-11-09T08:00:00")
        self.waiting_issue(1306, endpoint="test-host-codex")
        self.waiting_issue(1307)
        self.issues[-1]["body"] = self.issues[-1]["body"].replace('{', '{"state":"等负责人",')
        self.waiting_issue(1308, due=None)
        self.waiting_issue(1309)
        self.comments["1309"][0]["body"] = self.comments["1309"][0]["body"].replace('"v1"', '"v2"')
        binding = self.waiting_issue(1310)
        self.tick()
        binding.update(body=self.binding_body("等负责人", next_wake_at="2026-11-09T08:00:00Z"),
                       updated_at="2026-11-09T08:30:00Z")
        self.tick("2026-11-09T09:00:00Z")
        self.assertEqual(self.notices(), [])

    # #1328: 已交付超过 24 小时未关单
    def delivered_issue(self, number=1304, endpoint=watch.ROUTE_CONFIGS["claude"]["endpoint"]):
        self.register()
        self.add_issue(number, endpoint=endpoint)
        binding = self.comment(number, self.binding_body("已交付", endpoint), "2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:00:00Z")
        return binding

    def test_close_reminder_after_24_hours_once_per_binding_update(self):
        binding = self.delivered_issue(endpoint="test-host-codex")  # any endpoint: the lead has every Issue
        self.tick("2026-11-10T06:00:00Z")  # 23 hours
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-10T08:00:00Z")  # 25 hours
        [text] = self.take()
        self.assertIn("#1304  2026-11-10 16:00:00 已交付 25 小时未关单：验收后关单，"
                      "或写“【大副 · #1304 暂不关单：等…】”\n", text)
        self.tick("2026-11-10T09:00:00Z")
        self.tick("2026-11-11T09:00:00Z")
        self.assertEqual(self.notices(), [], "same binding update reminds once")
        binding["updated_at"] = "2026-11-11T10:00:00Z"  # delivered again
        self.tick("2026-11-11T10:00:00Z")
        self.assertEqual(self.notices(), [], "#1330: an edit that keeps 已交付 does not wake")
        self.tick("2026-11-12T09:59:00Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-12T10:00:00Z")
        [text] = self.take()
        self.assertIn("#1304  2026-11-12 18:00:00 已交付 24 小时未关单", text)

    def test_no_close_reminder_when_waiting_for_owner_deferred_or_closed(self):
        self.delivered_issue(1304)
        self.issues[-1]["body"] = self.issues[-1]["body"].replace('"comment_id":900}', '"comment_id":900,"state":"等负责人"}')
        self.add_issue(1305, dispatch_id=901)
        self.comment(1305, f"大副｜Claude｜`{LEAD}`\n【大副 · #1305 暂不关单：等合作方回复】",
                     "2026-11-09T06:00:00Z")  # before the binding: does not count
        self.comment(1305, self.binding_body("已交付"), "2026-11-09T07:00:00Z")
        self.comment(1305, f"大副｜Claude｜`{LEAD}`\n【大副 · #1305 暂不关单：等负责人验收】",
                     "2026-11-09T08:00:00Z")
        self.add_issue(1306, dispatch_id=902)
        self.comment(1306, self.binding_body("已交付"), "2026-11-09T07:00:00Z")
        self.tick("2026-11-09T08:00:00Z")
        self.assertNotIn("小时未关单", "".join(self.take()))  # the new comments on #1305/#1306
        self.issues = [i for i in self.issues if i["number"] != 1306]  # closed
        self.tick("2026-11-10T08:00:00Z")
        self.assertEqual(self.notices(), [])

    def test_close_reminder_not_lost_while_lead_not_registered(self):
        self.delivered_issue()
        (self.inbox / "session.txt").unlink()
        self.tick("2026-11-10T08:00:00Z")
        self.assertEqual(self.notices(), [])
        self.register()
        self.tick("2026-11-10T09:00:00Z")
        [text] = self.take()
        self.assertIn("#1304  2026-11-10 17:00:00 已交付 26 小时未关单", text)

    def test_close_reminder_only_when_binding_confirms_current_dispatch_version(self):  # #1330 (as Mac #1329)
        self.delivered_issue()
        self.issues[-1]["body"] = self.issues[-1]["body"].replace('"version":"v1"', '"version":"v2"')
        dispatch = self.comments["1304"][0]
        dispatch["body"] = dispatch["body"].replace('"version": "v1"', '"version": "v2"')
        self.tick("2026-11-10T08:00:00Z")  # v2 dispatched, engineer has not confirmed it yet
        self.assertEqual(self.notices(), [])
        self.assertNotIn("delivered_at", self.collect()["issues"]["1304"])

    # #1330: on managed Issues the lead wakes only when it has to act
    def engineer(self, text):
        return f"工程师｜Claude｜`local_engineer`\n{text}"

    def test_managed_issue_wakes_only_for_lead_conditions(self):
        self.register()
        self.add_issue(1304)
        self.add_issue(1305, endpoint="test-host-codex", dispatch_id=901)
        waiting = self.comment(1304, self.binding_body())
        other = self.comment(1305, self.binding_body())  # binding of an endpoint the current dispatch is not for
        self.tick()
        quiet = [  # #1335: new 工程师 comments wake now (test_1335_*), so none here
            "组长｜Claude｜`local_leader`\n【组长 · #1304 已建工程师会话】",
            "大副｜Claude｜`local_other-lead`\n【大副 · 旧班补充】",
            "组长｜Claude｜`local_leader`\n【组长 · #1304 记录】\n第三行\n第四行【唤醒异常】在前三行以外",
        ]
        for body in quiet:
            self.comment(1304, body, "2026-11-09T07:01:00Z")
        waiting["updated_at"], waiting["body"] = "2026-11-09T07:02:00Z", waiting["body"] + "\n补一句"  # same status
        other["updated_at"], other["body"] = "2026-11-09T07:02:00Z", self.binding_body(
            "已交付", "test-host-claude")
        self.tick()
        self.assertEqual(self.notices(), [], "none of these needs the lead")

        waiting["updated_at"], waiting["body"] = "2026-11-09T07:03:00Z", self.binding_body("等大副")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:03:00 评论修改\n", text)
        waiting["updated_at"] = "2026-11-09T07:04:00Z"  # edited again, still 等大副
        self.tick()
        self.tick()
        self.assertEqual(self.notices(), [])

        self.comment(1304, self.binding_body("已交付"), "2026-11-09T07:05:00Z")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:05:00 新评论\n", text)

        self.comment(1304, "负责人：这个先别做了", "2026-11-09T07:06:00Z")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:06:00 新评论\n", text)

        self.comment(1304, "组长｜Claude｜`local_leader`\n【唤醒异常】工程师会话叫不醒", "2026-11-09T07:07:00Z")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:07:00 新评论\n", text)

        self.comment(1339, "组长｜Claude｜`local_leader`\n【组长 · 回复点名】", "2026-11-09T07:08:00Z")
        self.tick()
        [text] = self.take()
        self.assertIn("#1339  2026-11-09 15:08:00 新评论\n", text)

    # #1335 A1/A2: a new comment whose first line starts 工程师｜ wakes; edits keep the #1330 rule.
    def test_1335_new_engineer_comment_wakes_lead(self):
        self.register()
        self.add_issue(1304)
        self.tick()
        report = self.comment(1304, self.engineer("【工程师 · #1304 请大副派单】"), "2026-11-09T07:01:00Z")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:01:00 新评论\n", text)
        self.assertIn("工程师或评审者的新评论", text)

        report["updated_at"], report["body"] = "2026-11-09T07:02:00Z", report["body"] + "\n补一句"
        self.tick()
        self.assertEqual(self.notices(), [], "an engineer edit that changes no binding status stays quiet")

    def test_1335_engineer_binding_edit_keeping_status_stays_quiet(self):
        self.register()
        self.add_issue(1304)
        binding = self.comment(1304, self.binding_body("等大副"))
        self.tick()
        binding["updated_at"], binding["body"] = "2026-11-09T07:02:00Z", binding["body"] + "\n补一句"
        self.tick()
        self.assertEqual(self.notices(), [])

    def test_1335_leader_session_record_and_own_comment_stay_quiet(self):
        self.register()
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "组长｜Claude｜`local_leader`\n【组长 · #1304 已建工程师会话】\n会话 local_engineer",
                     "2026-11-09T07:01:00Z")
        self.comment(1304, f"大副｜Claude｜`{LEAD}`\n【大副 · #1304 回复】\n收到", "2026-11-09T07:01:00Z")
        self.tick()
        self.assertEqual(self.notices(), [])

    # #1335 A4: 【组长 … 唤醒异常】 on the second line counts as 【唤醒异常】; the old form still counts.
    def test_1335_leader_wake_failure_title_wakes_in_both_forms(self):
        self.register()
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "组长｜Claude｜`local_leader`\n【组长 · #1304 唤醒异常】\n工程师会话叫不醒",
                     "2026-11-09T07:01:00Z")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:01:00 新评论\n", text)
        self.comment(1304, "组长｜Claude｜`local_leader`\n【唤醒异常】工程师会话叫不醒", "2026-11-09T07:02:00Z")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:02:00 新评论\n", text)

    def test_1335_wake_failure_mentioned_outside_title_stays_quiet(self):
        self.register()
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "组长｜Claude｜`local_leader`\n【组长 · #1304 已建工程师会话】\n上次的唤醒异常已处理",
                     "2026-11-09T07:01:00Z")
        self.tick()
        self.assertEqual(self.notices(), [])

    def test_stall_reminder_unchanged_with_quiet_comments(self):
        self.register()
        self.add_issue(1304)
        self.comment(1304, self.binding_body(), "2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:00:00Z")
        self.comment(1304, "组长｜Claude｜`local_leader`\n中间记录", "2026-11-09T07:10:00Z")  # #1335: not engineer
        self.tick("2026-11-09T07:10:00Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T07:40:00Z")
        [text] = self.take()
        self.assertIn("会话 local_engineer 进行中已 30 分钟无动静", text)

    # A5
    def test_waiter_receipt_and_logs_carry_target_and_waiter_state(self):
        self.register()
        self.add_issue(1304)
        self.tick()
        self.comment(1304, "人类留言")
        with self.assertLogs(level="INFO") as logs:
            self.tick()
        self.assertTrue(any("WRITTEN [first_mate]" in line and "waiter=DOWN" in line for line in logs.output))
        self.comment(1304, "第二条")
        with self.assertLogs(level="INFO") as logs:
            self.tick()
        self.assertTrue(any("WAITING [first_mate]" in line and "waiter=" in line for line in logs.output))
        self.assertEqual(len(self.notices()), 1)
        self.take()
        self.tick()
        self.assertTrue(self.lead_state()["last_delivery"]["receipt"].startswith("waiter:notice-"))
        self.assertEqual(len(self.notices()), 1)
        (self.inbox / "waiter.pid").write_text(str(watch.os.getpid()), encoding="utf-8")
        self.assertTrue(watch.claude_waiter_alive(self.inbox))

    def test_lead_failures_do_not_block_other_targets_and_others_do_not_block_lead(self):
        deliver, deliver_agy = Mock(return_value="r"), Mock(return_value="d")
        claude_inbox = watch.ROUTE_INBOXES["claude"]
        claude = {"format": watch.MANAGER_FORMAT, "issues": {}, "duty_comments": {}, "left": {}}
        self.register()
        self.add_issue(1304)
        tick_compat(self.path, snapshot=lambda: msnap(), snapshot_agy=lambda: msnap("1302"),
                   snapshot_claude=lambda: claude, snapshot_lead=self.collect,
                   deliver=deliver, deliver_agy=deliver_agy)
        claude_changed = {**claude, "duty_comments": {"7": TIME}}
        for broken in ("read", "deliver"):
            with self.subTest(broken=broken):
                deliver.reset_mock(), deliver_agy.reset_mock()
                kwargs = {"snapshot_lead": Mock(side_effect=RuntimeError("lead read failed"))}
                if broken == "deliver":
                    self.comment(1304, "人类留言")
                    kwargs = {"snapshot_lead": self.collect,
                              "deliver_lead": Mock(side_effect=OSError("lead disk full"))}
                body = f"edited-{broken}"
                with self.assertRaisesRegex((RuntimeError, OSError), "lead"):
                    tick_compat(self.path, snapshot=lambda: msnap(triggers=(body,)),
                               snapshot_agy=lambda: msnap("1302", triggers=(body,)),
                               snapshot_claude=lambda: claude_changed,
                               deliver=deliver, deliver_agy=deliver_agy, **kwargs)
                deliver.assert_called_once()
                deliver_agy.assert_called_once()
                for notice in claude_inbox.glob("notice-*.txt"):
                    notice.replace(claude_inbox / "delivered" / notice.name)
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertIn("pending", state["first_mate"])
        broken_codex = Mock(side_effect=RuntimeError("codex down"))
        self.path.write_text(json.dumps({k: v for k, v in state.items() if k != "first_mate"}), encoding="utf-8")
        tick_compat(self.path, snapshot_lead=self.collect)  # rebaseline lead
        self.comment(1304, "再一条")
        with self.assertRaisesRegex(RuntimeError, "codex down"):
            tick_compat(self.path, snapshot=lambda: msnap(triggers=("again",)), deliver=broken_codex,
                       snapshot_lead=self.collect)
        self.assertEqual(len(self.notices()), 1)

    def test_resolution_targets_only_lead(self):
        old, new = {"issues": {}}, {"issues": {"1": {}}}
        for action in ("lead_sent", "lead_unsent"):
            with self.subTest(action=action):
                others = {"codex": {"baseline": old, "pending": {"id": "codex", "snapshot": new}},
                          "antigravity": {"baseline": old}, "claude": {"baseline": old}}
                watch.save(self.path, {**others, "first_mate": {"baseline": old, "pending": {"id": "L", "snapshot": new}}})
                tick_compat(self.path, resolution=(action, "L"))
                state = json.loads(self.path.read_bytes())
                self.assertEqual(state.pop("first_mate"), {"baseline": new if action == "lead_sent" else old})
                self.assertEqual(state, others)


class CommandLineTest(unittest.TestCase):
    def run_main(self, *argv):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cfg_path = Path(temp.name) / "config.json"
        cfg_path.write_text(json.dumps(make_config(Path(temp.name)), ensure_ascii=False), encoding="utf-8")
        tick = Mock()
        with patch.object(watch, "tick", tick):
            watch.main(["--config", str(cfg_path), *argv])
        return tick.call_args.kwargs["resolution"]

    def test_every_target_has_resolution_flags(self):
        for target in ("codex", "antigravity", "claude", "first_mate", "deepseek", "qoder", "qodercn"):
            for flag, outcome in (("--resolve-sent", "sent"), ("--resolve-unsent", "unsent")):
                with self.subTest(target=target, flag=flag):
                    self.assertEqual(self.run_main(flag, target, "abc"), (target, outcome, "abc"))
        self.assertIsNone(self.run_main())

    def test_agy_resolution_reaches_antigravity_state(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        path = Path(temp.name) / "state.json"
        new = {"issues": {"1302": {}}}
        watch.save(path, {"codex": {"baseline": {}}, "antigravity": {"baseline": {}, "pending": {"id": "A", "snapshot": new}}})
        tick_compat(path, resolution=self.run_main("--resolve-sent", "antigravity", "A"))
        self.assertEqual(json.loads(path.read_bytes())["antigravity"], {"baseline": new})


class ClaudeHandoffWakeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.duty = {"alpha": "local_old_a", "beta": "local_old_b"}
        watch.configure({
            "data_dir": str(self.root),
            "projects": [{"name": name, "repository": f"example/{name}", "duty_issue": number,
                          "managed_label": "新轨"} for number, name in enumerate(self.duty, 4)],
        })
        self.alpha = self.root / "alpha" / "first-mate"
        self.beta = self.root / "beta" / "first-mate"
        self.comments = []
        self.enterContext(patch.object(watch, "github_issue", side_effect=self.get_issue))
        self.enterContext(patch.object(watch, "github_pages", side_effect=self.pages))
        self.enterContext(patch.object(watch, "post_escalations"))
        self.poll("06:59:00")

    def get_issue(self, number):
        return {"body": "## 当前在岗大副\n| 会话 ID | 投递方式 |\n|---|---|\n"
                        f"| {self.duty[watch.PROJECT_NAME]} | claude_waiter |\n"}

    def pages(self, url):
        return self.comments if url.endswith("/comments?per_page=100") else []

    def poll(self, at):
        with patch.object(watch, "utc_now", return_value=f"2026-11-09T{at}Z"):
            for project in watch.PROJECTS:
                watch.apply_project_context(project)
                watch.tick(watch.PROJECT_DIR / "state.json")

    def state(self, inbox):
        return json.loads((inbox.parent / "state.json").read_bytes())["first_mate"]

    def test_claude_handoff_flags_in_same_tick(self):
        self.duty["alpha"] = LEAD
        with self.assertLogs(level="INFO") as logs:
            self.poll("07:00:00")
        batch = self.state(self.alpha)["pending"]["id"]
        notice = self.alpha / f"notice-{batch}.txt"
        self.assertIn(watch.ON_DUTY_NOTICE_PREFIX, notice.read_text(encoding="utf-8"))
        self.assertTrue((self.alpha / watch.WAKE_FLAG).is_file())
        self.assertIn(f"untaken:{batch}", (self.alpha / watch.WAKE_FLAG).read_text(encoding="utf-8"))
        self.assertTrue(any(f"WAKE_FLAG [alpha/first_mate] key=untaken:{batch}" in line for line in logs.output))

    def test_claude_handoff_with_live_waiter(self):
        self.duty.update(alpha=LEAD, beta="local_next_b")
        for inbox in (self.alpha, self.beta):
            (inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
        self.poll("07:00:00")
        for inbox in (self.alpha, self.beta):
            self.assertFalse((inbox / watch.WAKE_FLAG).exists())
        [notice] = self.alpha.glob("notice-*.txt")
        notice.replace(self.alpha / "delivered" / notice.name)
        self.poll("07:00:10")
        (self.beta / "waiter.pid").unlink()
        self.poll("07:04:59")
        self.assertFalse((self.beta / watch.WAKE_FLAG).exists())
        self.poll("07:05:00")
        self.assertFalse((self.alpha / watch.WAKE_FLAG).exists())
        self.assertTrue((self.beta / watch.WAKE_FLAG).is_file())

    def test_claude_handoff_reuses_untaken_key(self):
        self.duty.update(alpha=LEAD, beta="local_next_b")
        self.poll("07:00:00")
        for inbox in (self.alpha, self.beta):
            flag = inbox / watch.WAKE_FLAG
            self.assertTrue(flag.is_file())
            flag.unlink()  # The timer consumed the flag, not the notice.
        (self.beta / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
        for at in ("07:03:00", "07:05:00", "07:29:59"):
            self.poll(at)
            for inbox in (self.alpha, self.beta):
                self.assertFalse((inbox / watch.WAKE_FLAG).exists())
                self.assertEqual(self.state(inbox)["wake"]["times"], [TIME])
        self.poll("07:30:00")
        self.assertTrue((self.alpha / watch.WAKE_FLAG).is_file())
        self.assertEqual(len(self.state(self.alpha)["wake"]["times"]), 2)
        (self.alpha / watch.WAKE_FLAG).unlink()
        self.poll("08:00:00")
        self.assertFalse((self.alpha / watch.WAKE_FLAG).exists())
        self.assertEqual(len(list((self.alpha.parent / "escalate").glob("first_mate-*.md"))), 1)

    def check_handoff_after_alerts(self, reminders, escalated=False):
        # The previous waiter's downtime started at the 06:59 baseline.
        flag = self.alpha / watch.WAKE_FLAG
        for at in ("07:09:00", "07:39:00")[:reminders]:
            self.poll(at)
            flag.unlink()
        if escalated:
            self.poll("08:09:00")
        old = self.state(self.alpha)["wake"]
        self.assertEqual(len(old["times"]), reminders)
        self.assertEqual("escalated" in old, escalated)

        # Hand off to Codex and back to the original Claude session.
        codex = {"body": "## 当前在岗大副\n| 会话 ID | 投递方式 |\n|---|---|\n"
                         "| 11111111-1111-1111-1111-111111111111 | codex_queue |\n"}
        with (patch.object(watch, "github_issue", return_value=codex),
              patch.object(watch, "enqueue_thread", return_value="queued") as queue):
            self.poll("08:10:00")
            queue.assert_called()
        folder = self.alpha.parent / "escalate"
        before = set(folder.glob("first_mate-*.md"))
        self.poll("08:12:00")
        state = self.state(self.alpha)
        key = f"untaken:{state['pending']['id']}"
        self.assertTrue(flag.is_file())
        self.assertIn(key, flag.read_text(encoding="utf-8"))
        self.assertEqual(state["wake"]["times"], ["2026-11-09T08:12:00Z"])
        self.assertNotIn("waiter_down_since", state)
        self.assertNotIn("escalated", state["wake"])
        flag.unlink()
        self.poll("08:17:00")
        self.assertFalse(flag.exists())
        self.poll("08:42:00")
        self.assertIn(key, flag.read_text(encoding="utf-8"))
        self.assertEqual(len(self.state(self.alpha)["wake"]["times"]), 2)
        self.assertEqual(set(folder.glob("first_mate-*.md")), before)

    def test_claude_handoff_after_one_reminder(self):
        self.check_handoff_after_alerts(1)

    def test_claude_handoff_after_two_reminders(self):
        self.check_handoff_after_alerts(2)

    def test_claude_handoff_after_escalation(self):
        self.check_handoff_after_alerts(2, escalated=True)

    def test_claude_handoff_restarts_idle_timer_after_receipt(self):
        self.assertEqual(self.state(self.alpha)["waiter_down_since"], "2026-11-09T06:59:00Z")
        self.duty["alpha"] = LEAD
        self.poll("07:07:00")
        flag = self.alpha / watch.WAKE_FLAG
        flag.unlink()
        [notice] = self.alpha.glob("notice-*.txt")
        notice.replace(self.alpha / "delivered" / notice.name)
        self.poll("07:10:00")
        self.assertFalse(flag.exists())
        self.assertNotIn("wake", self.state(self.alpha))
        self.assertEqual(self.state(self.alpha)["waiter_down_since"], "2026-11-09T07:10:00Z")
        self.poll("07:19:59")
        self.assertFalse(flag.exists())
        self.poll("07:20:00")
        self.assertIn("down:2026-11-09T07:10:00Z", flag.read_text(encoding="utf-8"))

    def test_ordinary_first_mate_notice_waits_five_minutes(self):
        self.comments.append({"id": 1, "body": "上岗通知：普通留言", "created_at": TIME, "updated_at": TIME})
        self.poll("07:00:00")
        self.assertFalse((self.alpha / watch.WAKE_FLAG).exists())
        self.poll("07:04:59")
        self.assertFalse((self.alpha / watch.WAKE_FLAG).exists())
        self.poll("07:05:00")
        self.assertTrue((self.alpha / watch.WAKE_FLAG).is_file())

    def test_claude_handoff_wake_is_project_local(self):
        self.duty["alpha"] = LEAD
        self.comments.append({"id": 1, "body": "普通留言", "created_at": TIME, "updated_at": TIME})
        with self.assertLogs(level="INFO") as logs:
            self.poll("07:00:00")
        self.assertTrue((self.alpha / watch.WAKE_FLAG).is_file())
        self.assertIn("wake", self.state(self.alpha))
        self.assertTrue(list(self.beta.glob("notice-*.txt")))
        self.assertFalse((self.beta / watch.WAKE_FLAG).exists())
        self.assertNotIn("wake", self.state(self.beta))
        flags = [line for line in logs.output if "WAKE_FLAG " in line]
        self.assertEqual(len(flags), 1)
        self.assertIn("[alpha/first_mate]", flags[0])


class WakeFlagTest(unittest.TestCase):
    """#1309 watchdog: the watcher judges every run whether the 组长 is receiving, and leaves a flag."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        self.inbox = self.root / "claude"
        (self.inbox / "delivered").mkdir(parents=True)
        self.state = {"claude": {}}

    def check(self, now, alive=True, reply="2026-11-20T00:00:00Z"):
        with patch.object(watch, "utc_now", return_value=now):
            watch.claude_watchdog(self.path, self.state, inbox=self.inbox, alive=lambda: alive,
                                  last_reply=lambda: reply)
        flag = self.inbox / "wake-needed.txt"
        return flag.read_text(encoding="utf-8") if flag.exists() else None

    def pending(self, at, batch="b1"):
        (self.inbox / f"notice-{batch}.txt").write_text("x", encoding="utf-8")
        self.state["claude"]["pending"] = {"id": batch, "at": at, "awaiting_waiter": True, "issues": ["1"]}

    def test_untaken_notice_flags_after_five_minutes(self):
        self.pending("2026-11-20T08:00:00Z")
        self.assertIsNone(self.check("2026-11-20T08:04:59Z"))
        text = self.check("2026-11-20T08:05:00Z")
        self.assertIn("没被取走", text)
        self.assertIn("untaken:b1", text)

    def test_taken_notice_without_model_reply_flags(self):
        self.state["claude"]["last_delivery"] = {"batch": "b2", "receipt": "waiter:notice-b2.txt",
                                                 "at": "2026-11-20T08:01:00Z", "written_at": "2026-11-20T08:00:00Z"}
        self.assertIsNone(self.check("2026-11-20T08:05:59Z", reply="2026-11-20T07:59:00Z"))
        text = self.check("2026-11-20T08:06:00Z", reply="2026-11-20T07:59:00Z")
        self.assertIn("没有回应", text)
        self.assertIn("noreply:b2", text)

    def test_reply_after_notice_or_unknown_transcript_does_not_flag(self):
        self.state["claude"]["last_delivery"] = {"batch": "b2", "receipt": "waiter:notice-b2.txt",
                                                 "at": "2026-11-20T08:01:00Z", "written_at": "2026-11-20T08:00:00Z"}
        self.assertIsNone(self.check("2026-11-20T08:30:00Z", reply="2026-11-20T08:00:05Z"))
        self.assertIsNone(self.check("2026-11-20T08:30:00Z", reply=None))

    def test_waiter_down_without_backlog_flags_after_ten_minutes(self):
        self.assertIsNone(self.check("2026-11-20T08:00:00Z", alive=False))
        self.assertIsNone(self.check("2026-11-20T08:09:59Z", alive=False))
        self.assertIn("等待程序", self.check("2026-11-20T08:10:00Z", alive=False))

    def test_waiter_back_resets_down_timer(self):
        self.check("2026-11-20T08:00:00Z", alive=False)
        self.check("2026-11-20T08:05:00Z", alive=True)
        self.assertIsNone(self.check("2026-11-20T08:12:00Z", alive=False))

    def test_same_problem_is_not_reflagged_within_thirty_minutes(self):  # #1326: was fifteen
        self.pending("2026-11-20T08:00:00Z")
        self.assertIsNotNone(self.check("2026-11-20T08:06:00Z"))
        (self.inbox / "wake-needed.txt").unlink()  # the fallback timer consumed it
        self.assertIsNone(self.check("2026-11-20T08:35:00Z"))
        self.assertIsNotNone(self.check("2026-11-20T08:36:00Z"))

    def test_flag_failure_is_logged_and_never_raises(self):
        self.pending("2026-11-20T08:00:00Z")
        with patch.object(watch, "save", side_effect=OSError("disk full")):
            with self.assertLogs(level="INFO") as logs:
                self.check("2026-11-20T08:06:00Z")
        self.assertTrue(any("WAKE_FLAG_FAILED" in line for line in logs.output))

    def test_lead_target_uses_its_own_inbox_state_and_wording(self):
        lead_inbox = self.root / "first-mate"
        lead_inbox.mkdir()
        (lead_inbox / "notice-L1.txt").write_text("x", encoding="utf-8")
        self.state["first_mate"] = {"pending": {"id": "L1", "at": "2026-11-20T08:00:00Z", "awaiting_waiter": True}}
        with patch.object(watch, "utc_now", return_value="2026-11-20T08:06:00Z"):
            watch.claude_watchdog(self.path, self.state, inbox=lead_inbox, alive=lambda: True,
                                  last_reply=lambda: None, target="first_mate")
        self.assertIn("untaken:L1", (lead_inbox / "wake-needed.txt").read_text(encoding="utf-8"))
        self.assertFalse((self.inbox / "wake-needed.txt").exists())
        self.assertEqual(self.state["first_mate"]["wake"]["key"], "untaken:L1")

    def test_last_model_reply_ignores_app_placeholders(self):
        transcript = self.root / "session.jsonl"
        rows = [{"type": "assistant", "madeBy": "model", "timestamp": "2026-11-20T08:00:00Z"},
                {"type": "user", "timestamp": "2026-11-20T08:01:00Z"},
                {"type": "assistant", "madeBy": "other", "timestamp": "2026-11-20T08:02:00Z"}]
        transcript.write_text("".join(json.dumps(r) + chr(10) for r in rows), encoding="utf-8")
        self.assertEqual(watch.last_model_reply(transcript), "2026-11-20T08:00:00Z")
        self.assertIsNone(watch.last_model_reply(self.root / "missing.jsonl"))


class WakeReminderCapTest(unittest.TestCase):
    """#1309 v7: two reminders for the same unrecovered problem, then one escalation for #1339."""
    check = WakeFlagTest.check
    pending = WakeFlagTest.pending

    def setUp(self):
        WakeFlagTest.setUp(self)
        self.escalate = self.root / "escalate"
        (self.inbox / "owner.txt").write_text("cli-leader", encoding="utf-8")

    def consume(self, now):
        text = self.check(now)
        (self.inbox / "wake-needed.txt").unlink(missing_ok=True)
        return text

    def escalations(self):
        return [p.read_text(encoding="utf-8") for p in sorted(self.escalate.glob("*.md"))]

    def test_third_reminder_becomes_one_escalation(self):
        self.pending("2026-11-20T08:00:00Z")
        self.assertIsNotNone(self.consume("2026-11-20T08:06:00Z"))
        self.assertIsNotNone(self.consume("2026-11-20T08:36:00Z"))  # #1326: reminders 30 minutes apart
        self.assertIsNone(self.consume("2026-11-20T08:45:00Z"))
        self.assertEqual(self.escalations(), [])
        self.assertIsNone(self.consume("2026-11-20T09:06:00Z"))  # would have been reminder 3
        [body] = self.escalations()
        self.assertIn("【存活检查 · 升级】本机组长会话（Claude Code 会话 `cli-leader`）", body)
        self.assertIn("11-20 16:06 第一次发现，到现在 60 分钟", body)
        self.assertIn("存活检查发“查单”消息 2 次（11-20 16:06、11-20 16:36），没有恢复", body)
        self.assertIn("没被取走", body)
        for later in ("2026-11-20T09:30:00Z", "2026-11-20T12:00:00Z"):
            self.assertIsNone(self.consume(later))
        self.assertEqual(len(self.escalations()), 1)

    def test_problem_changing_shape_still_counts(self):
        self.pending("2026-11-20T08:00:00Z", batch="b1")
        self.consume("2026-11-20T08:06:00Z")
        (self.inbox / "notice-b1.txt").unlink()
        self.pending("2026-11-20T08:07:00Z", batch="b9")
        self.assertIsNotNone(self.consume("2026-11-20T08:13:00Z"))
        self.assertIsNone(self.consume("2026-11-20T08:43:00Z"))  # #1326: 30 minutes after reminder 2
        self.assertEqual(len(self.escalations()), 1)

    def test_recovery_resets_the_count(self):
        self.pending("2026-11-20T08:00:00Z")
        self.consume("2026-11-20T08:06:00Z")
        self.consume("2026-11-20T08:36:00Z")  # #1326: reminders 30 minutes apart
        del self.state["claude"]["pending"]  # notice taken, reply seen: healthy again
        with self.assertLogs(level="INFO") as logs:
            self.assertIsNone(self.consume("2026-11-20T08:40:00Z"))
        self.assertTrue(any("WAKE_OK [claude]" in line for line in logs.output))
        self.pending("2026-11-20T09:00:00Z", batch="b2")
        self.assertIsNotNone(self.consume("2026-11-20T09:06:00Z"))
        self.assertIsNotNone(self.consume("2026-11-20T09:36:00Z"))
        self.assertEqual(self.escalations(), [])

    def test_legacy_wake_record_counts_as_one_reminder(self):
        self.pending("2026-11-20T08:00:00Z")
        self.state["claude"]["wake"] = {"key": "untaken:b1", "at": "2026-11-20T08:06:00Z"}
        self.assertIsNotNone(self.consume("2026-11-20T08:36:00Z"))  # #1326: 30 minutes apart
        self.assertIsNone(self.consume("2026-11-20T09:06:00Z"))
        self.assertEqual(len(self.escalations()), 1)


class CiResultTest(unittest.TestCase):
    """#1309 v7: ci-required results of a managed issue's open PR go into the 组长 notice."""
    setUp_claude = ClaudeWatchTest.setUp
    add_issue = ClaudeWatchTest.add_issue
    comment = ClaudeWatchTest.comment
    binding = ClaudeWatchTest.binding
    notices = ClaudeWatchTest.notices
    waiter_takes_all = ClaudeWatchTest.waiter_takes_all
    claude_pages = ClaudeWatchTest.pages

    def setUp(self):
        self.setUp_claude()
        self.prs = []
        self.runs = {}

    def pages(self, url):
        if url.endswith("/pulls?state=open&per_page=100"):
            return list(self.prs)
        return self.claude_pages(url)

    def get(self, url):
        sha = re.search(r"/commits/([0-9a-f]+)/check-runs\?check_name=ci-required&per_page=100$", url)[1]
        return {"check_runs": list(self.runs.get(sha, []))}

    def ci(self, numbers):
        return watch.pr_ci_results(numbers, pages=self.pages, get=self.get)

    def pr(self, number, title, sha):
        self.prs = [p for p in self.prs if p["number"] != number]
        self.prs.append({"number": number, "title": title, "head": {"sha": sha}})

    def ci_run(self, sha, run_id, conclusion, status="completed", at="2026-11-09T07:10:00Z"):
        self.runs.setdefault(sha, []).append({"id": run_id, "status": status, "conclusion": conclusion,
                                              "completed_at": at})

    collect = ClaudeWatchTest.collect

    def tick(self, now="2026-11-09T07:00:00Z"):
        current = self.collect(now, ci=self.ci)
        with patch.object(watch, "utc_now", return_value=now):
            tick_compat(self.path, snapshot_claude=lambda: current)
        return current

    def test_reads_latest_completed_run_of_linked_pr_heads(self):
        self.pr(1321, "[R2][#1308] 改 Job", "aaa1111")
        self.pr(1322, "[R0][#1308] 记录", "bbb2222")
        self.pr(1333, "[R0][#9999] 别的单", "ccc3333")
        self.ci_run("aaa1111", 1, "failure")
        self.ci_run("aaa1111", 2, "success")
        self.ci_run("aaa1111", 3, None, status="in_progress")
        self.ci_run("bbb2222", 4, None, status="queued")
        self.ci_run("ccc3333", 5, "success")
        found = self.ci(["1308", "1304"])
        self.assertEqual(found["1304"], {})
        self.assertEqual(found["1308"], {"1321": {"sha": "aaa1111", "run": 2, "result": "success",
                                                  "at": "2026-11-09T07:10:00Z"}})

    def test_new_result_wakes_leader_once_and_a_new_head_wakes_again(self):
        self.add_issue(1308)
        self.binding(1308)
        self.pr(1321, "[R2][#1308] 改 Job", "aaa1111")
        self.tick()
        self.assertEqual(self.notices(), [])
        self.ci_run("aaa1111", 2, "success")
        self.tick()
        [text] = self.waiter_takes_all()
        self.assertIn("#1308  2026-11-09 15:10:00 PR #1321 ci-required 成功（提交 aaa1111）", text)
        self.assertIn("CI 结果：请给该单的工程师会话发消息转告结果", text)
        self.tick()
        self.tick()
        self.assertEqual(self.notices(), [])
        self.pr(1321, "[R2][#1308] 改 Job", "ddd4444")  # new push: nothing until its run completes
        self.tick()
        self.assertEqual(self.notices(), [])
        self.ci_run("ddd4444", 7, "failure", at="2026-11-09T07:40:00Z")
        self.tick()
        [text] = self.waiter_takes_all()
        self.assertIn("PR #1321 ci-required 失败（提交 ddd4444）", text)

    def test_rerun_on_same_head_is_reported(self):
        self.add_issue(1308)
        self.pr(1321, "[R2][#1308] 改 Job", "aaa1111")
        self.ci_run("aaa1111", 2, "failure")
        self.tick()
        self.ci_run("aaa1111", 3, "success", at="2026-11-09T07:30:00Z")
        self.tick()
        [text] = self.waiter_takes_all()
        self.assertIn("ci-required 成功", text)

    def test_baseline_from_before_v2_only_starts_tracking(self):  # #1326 v2: no replay at the switch
        self.add_issue(1308)
        self.pr(1321, "[R2][#1308] 改 Job", "aaa1111")
        self.ci_run("aaa1111", 2, "success")
        watch.save(self.path, {"claude": {"baseline": {"issues": {"1308": {"comments": {}}}, "duty_comments": {}}}})
        self.tick()
        self.assertEqual(self.notices(), [])
        self.ci_run("aaa1111", 3, "failure", at="2026-11-09T07:30:00Z")
        self.tick()
        [text] = self.waiter_takes_all()
        self.assertIn("ci-required 失败", text)

    def test_ci_read_failure_keeps_known_results_and_comments_still_deliver(self):
        self.add_issue(1308)
        self.pr(1321, "[R2][#1308] 改 Job", "aaa1111")
        self.ci_run("aaa1111", 2, "success")
        self.tick()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        previous = {"claude": state["claude"]["baseline"]}
        self.comment(1308, "人类留言")

        def broken(numbers):
            raise RuntimeError("gh exit 1: EOF")

        with self.assertLogs(level="ERROR") as logs:
            current = watch.collect_managers(pages=self.pages, now=TIME, previous=previous, ci=broken)["claude"]
        self.assertTrue(any("ci read" in line for line in logs.output))
        self.assertIn("ci:1321:2:success", current["issues"]["1308"]["triggers"])
        with patch.object(watch, "utc_now", return_value=TIME):
            tick_compat(self.path, snapshot_claude=lambda: current)
        [text] = self.waiter_takes_all()
        self.assertIn("新评论", text)
        self.assertNotIn("ci-required", text)


def entries(*rows):
    return "".join(json.dumps(r, ensure_ascii=False) + chr(10) for r in rows)


def model(at, *tools):
    content = [{"type": "tool_use", "id": t, "name": "Bash"} for t in tools] or [{"type": "text", "text": "ok"}]
    return {"type": "assistant", "madeBy": "model", "timestamp": at, "message": {"content": content}}


def result(at, *tools):
    return {"type": "user", "timestamp": at,
            "message": {"content": [{"type": "tool_result", "tool_use_id": t} for t in tools]}}


def said(at, text="消息"):
    return {"type": "user", "timestamp": at, "message": {"content": text}}


class TranscriptActivityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.transcript = Path(temp.name) / "s.jsonl"

    def activity(self, *rows):
        self.transcript.write_text(entries(*rows), encoding="utf-8")
        return watch.transcript_activity(self.transcript)

    def test_reports_last_input_reply_and_open_call(self):
        self.assertEqual(
            self.activity(said("2026-11-21T08:00:00Z"), model("2026-11-21T08:00:05Z", "t1"),
                          result("2026-11-21T08:00:09Z", "t1"), model("2026-11-21T08:00:10Z", "t2", "t3"),
                          result("2026-11-21T08:00:11Z", "t2")),
            ("2026-11-21T08:00:00Z", "2026-11-21T08:00:10Z", ("Bash", "2026-11-21T08:00:10Z"), 0))

    def test_abandoned_call_and_placeholder_are_ignored(self):
        placeholder = {"type": "assistant", "madeBy": "other", "timestamp": "2026-11-21T08:05:00Z",
                       "message": {"content": [{"type": "text", "text": "No response requested."}]}}
        self.assertEqual(
            self.activity(model("2026-11-21T08:00:00Z", "t1"), model("2026-11-21T08:01:00Z"),
                          said("2026-11-21T08:04:00Z"), placeholder),
            ("2026-11-21T08:04:00Z", "2026-11-21T08:01:00Z", None, 0))

    def test_missing_transcript(self):
        self.assertEqual(watch.transcript_activity(self.transcript), (None, None, None, 0))

    def test_counts_background_tasks_started_since_the_last_input(self):
        def call(at, tid, name="Bash", **inp):
            return {"type": "assistant", "madeBy": "model", "timestamp": at,
                    "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}
        rows = [call("2026-11-21T08:00:00Z", "old", run_in_background=True), result("2026-11-21T08:00:01Z", "old"),
                said("2026-11-21T08:01:00Z", "<task-notification>old done</task-notification>"),
                call("2026-11-21T08:02:00Z", "w1", run_in_background=True), result("2026-11-21T08:02:01Z", "w1"),
                call("2026-11-21T08:02:02Z", "m1", name="Monitor"), result("2026-11-21T08:02:03Z", "m1"),
                call("2026-11-21T08:02:04Z", "f1", run_in_background=False), result("2026-11-21T08:02:05Z", "f1"),
                call("2026-11-21T08:02:06Z", "s1", name="TaskStop"), result("2026-11-21T08:02:07Z", "s1"),
                model("2026-11-21T08:02:08Z")]
        self.assertEqual(self.activity(*rows)[3], 1)
        self.assertEqual(self.activity(*rows, said("2026-11-21T08:09:00Z", "<task-notification>w1</task-notification>"))[3], 0)


class EngineerProblemTest(unittest.TestCase):
    NOW = "2026-11-21T08:20:00Z"

    def test_stopped_session_with_its_own_background_wait(self):
        kind, text = watch.engineer_problem(None, (None, "2026-11-21T08:19:00Z", None, 1), self.NOW)
        self.assertEqual(kind, "stopped")
        self.assertIn("1 个后台任务", text)

    def test_stopped_session_waiting_only_for_messages_is_not_stuck(self):
        # a message brings a stopped session back, so nothing is lost
        self.assertIsNone(watch.engineer_problem(None, ("2026-11-21T06:00:00Z", "2026-11-21T06:00:10Z", None, 0),
                                                 self.NOW))
        self.assertEqual(watch.engineer_problem(None, ("2026-11-21T08:10:00Z", "2026-11-21T08:00:00Z", None, 0),
                                                self.NOW)[0], "noreply")

    def test_stuck_inside_a_call_only_after_fifteen_minutes(self):
        inside = ("Bash", "2026-11-21T08:05:01Z")
        self.assertIsNone(watch.engineer_problem("busy", (None, "2026-11-21T08:05:01Z", inside, 0), self.NOW))
        kind, text = watch.engineer_problem("busy", (None, "2026-11-21T08:05:00Z", ("Bash", "2026-11-21T08:05:00Z"), 0),
                                            self.NOW)
        self.assertEqual(kind, "tool")
        self.assertIn("卡在工具 Bash 里已 15 分钟", text)

    def test_input_without_reply_after_three_minutes(self):
        self.assertIsNone(watch.engineer_problem("idle", ("2026-11-21T08:17:01Z", "2026-11-21T08:00:00Z", None, 0),
                                                 self.NOW))
        kind, _ = watch.engineer_problem("idle", ("2026-11-21T08:17:00Z", "2026-11-21T08:00:00Z", None, 0), self.NOW)
        self.assertEqual(kind, "noreply")

    def test_waiting_between_turns_is_not_stuck(self):
        self.assertIsNone(watch.engineer_problem("idle", ("2026-11-21T06:00:00Z", "2026-11-21T06:00:10Z", None, 1),
                                                 self.NOW))
        self.assertIsNone(watch.engineer_problem("busy", ("2026-11-21T06:00:00Z", "2026-11-21T06:00:10Z", None, 1),
                                                 self.NOW))


class EngineerWatchTest(unittest.TestCase):
    """#1309 v7: a stuck 进行中 engineer is reported to the 组长 within one run, at most twice, then escalated."""
    setUp_claude = ClaudeWatchTest.setUp
    add_issue = ClaudeWatchTest.add_issue
    comment = ClaudeWatchTest.comment
    binding = ClaudeWatchTest.binding
    notices = ClaudeWatchTest.notices
    waiter_takes_all = ClaudeWatchTest.waiter_takes_all
    claude_pages = ClaudeWatchTest.pages
    pages = ClaudeWatchTest.pages

    def setUp(self):
        self.setUp_claude()
        self.escalate = Path(self.path.parent) / "escalate"
        self.status = {"other": "idle"}  # another session is listed: the listing itself works
        self.act = ("cli-eng", (None, "2026-11-09T06:00:00Z", None, 1))  # waiting on its own background task

    def tick(self, now="2026-11-09T07:00:00Z"):
        current = watch.collect_managers(pages=self.pages, now=now)["claude"]
        state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        with patch.object(watch, "utc_now", return_value=now):
            watch.engineer_watch(self.path, current, state, statuses=lambda: dict(self.status),
                                 activity=lambda session: self.act)
            tick_compat(self.path, snapshot_claude=lambda: current)
        return current

    def escalations(self):
        return [p.read_text(encoding="utf-8") for p in sorted(self.escalate.glob("*.md"))]

    def test_stopped_engineer_is_reminded_twice_then_escalated_once(self):
        self.add_issue(1310)
        self.binding(1310)
        self.status = {"cli-eng": "idle", "other": "busy"}
        self.tick("2026-11-09T07:00:00Z")
        self.assertEqual(self.notices(), [])
        self.status = {"other": "busy"}  # the app stopped the engineer's process
        self.tick("2026-11-09T07:02:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("#1310  2026-11-09 15:02:00 工程师卡住｜会话 local_engineer 会话进程已停，它在等的 1 个后台任务也一起断了", text)
        self.assertIn("（第 1 次提醒）", text)
        self.assertIn("工程师卡住：请给对应的工程师会话发一条消息叫醒", text)
        self.tick("2026-11-09T07:04:00Z")
        self.tick("2026-11-09T07:11:00Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T07:12:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("（第 2 次提醒）", text)
        self.tick("2026-11-09T07:21:00Z")
        self.assertEqual(self.escalations(), [])
        self.tick("2026-11-09T07:22:00Z")
        self.assertEqual(self.notices(), [])
        [body] = self.escalations()
        self.assertIn("【存活检查 · 升级】#1310 工程师会话 `local_engineer`", body)
        self.assertIn("11-09 15:02 第一次发现，到现在 20 分钟", body)
        self.assertIn("在组长的通知里提醒叫醒 2 次（11-09 15:02、11-09 15:12），没有恢复", body)
        self.tick("2026-11-09T08:00:00Z")
        self.assertEqual(len(self.escalations()), 1)
        self.assertFalse(any("工程师卡住" in t for t in self.waiter_takes_all()))  # only the 30-minute stall line

    def test_recovery_clears_the_count(self):
        self.add_issue(1310)
        self.binding(1310)
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:02:00Z")  # not listed: stopped
        self.waiter_takes_all()
        self.status = {"cli-eng": "idle"}
        self.tick("2026-11-09T07:04:00Z")
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(state["claude"]["engineers"], {})
        self.status = {"other": "idle"}
        self.tick("2026-11-09T07:06:00Z")
        [text] = self.waiter_takes_all()
        self.assertIn("（第 1 次提醒）", text)

    def test_stuck_inside_a_call_escalates_at_once_without_reminders(self):
        self.add_issue(1310)
        self.binding(1310)
        self.status = {"cli-eng": "busy"}
        self.act = ("cli-eng", (None, "2026-11-09T06:40:00Z", ("PowerShell", "2026-11-09T06:40:00Z"), 0))
        self.tick("2026-11-09T06:54:00Z")
        self.assertEqual(self.escalations(), [])
        self.tick("2026-11-09T06:56:00Z")
        self.assertEqual(self.notices(), [])
        [body] = self.escalations()
        self.assertIn("卡在工具 PowerShell 里已 16 分钟", body)
        self.assertIn("没有提醒：它卡在一次工具调用中途，发消息叫不醒", body)
        self.tick("2026-11-09T07:30:00Z")
        self.assertEqual(len(self.escalations()), 1)

    def test_not_in_progress_unknown_or_unlisted_is_ignored(self):
        self.add_issue(1310)
        self.binding(1310, status="等大副")
        self.add_issue(1311)
        self.binding(1311)
        self.act = None  # session not on this machine, or archived
        self.status = {"other": "idle"}
        self.tick("2026-11-09T07:00:00Z")
        self.tick("2026-11-09T07:20:00Z")
        self.assertEqual(self.notices(), [])

    def test_listing_failure_is_logged_and_never_raises(self):
        self.add_issue(1310)
        self.binding(1310)
        current = watch.collect_managers(pages=self.pages, now=TIME)["claude"]

        def broken():
            raise OSError("claude.exe missing")

        with self.assertLogs(level="ERROR") as logs:
            watch.engineer_watch(self.path, current, {}, statuses=broken, activity=lambda s: self.act)
        self.assertTrue(any("ENGINEER_CHECK_FAILED" in line for line in logs.output))
        self.assertNotIn("stuck", current["issues"]["1310"])

    def test_empty_listing_is_treated_as_unknown(self):
        self.add_issue(1310)
        self.binding(1310)
        current = watch.collect_managers(pages=self.pages, now=TIME)["claude"]
        with self.assertLogs(level="ERROR"):
            watch.engineer_watch(self.path, current, {}, statuses=dict, activity=lambda s: self.act)
        self.assertNotIn("stuck", current["issues"]["1310"])


DS = "test-host-deepseek"


class DeepSeekWatchTest(unittest.TestCase):
    """#1324: notices for the DeepSeek 组长 on the four wake conditions, plus #1339 directives."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        self.inbox = self.root / "deepseek"
        self.claude_inbox = self.root / "claude"
        self.issues = []
        self.comments = {}

    def add_issue(self, number, endpoint=DS, labels=("新轨",), version="v1", when=TIME):
        self.issues = [i for i in self.issues if i["number"] != number]
        self.issues.append({"number": number, "state": "open", "body": "", "updated_at": when,
                            "labels": [{"name": n} for n in labels]})
        self.dispatch(number, version, endpoint, when)

    def dispatch(self, number, version, endpoint=DS, when=TIME):
        data = json.dumps({"version": version, "endpoint": endpoint, "first_mate_session_id": "lead"})
        dispatch_id = self.comment(number, f"大副｜Claude｜`lead`\n【大副 · 派单 {version}】\n"
                                           f"```agent-waker-dispatch\n{data}\n```", when)
        issue = next(i for i in self.issues if i["number"] == number)
        issue["body"] = f"正文\n```agent-waker-pointer\n{{\"version\":\"{version}\",\"comment_id\":{dispatch_id}}}\n```"

    def comment(self, number, body, when=TIME):
        items = self.comments.setdefault(str(number), [])
        comment_id = 1000 + len(items)
        items.append({"id": comment_id, "created_at": when, "updated_at": when, "body": body})
        return comment_id

    def binding(self, number, status="进行中", version="v1", when=TIME, next_wake_at=None):
        data = {"endpoint": DS, "session_id": "session-eng", "confirmed_version": version, "status": status}
        if next_wake_at:
            data["next_wake_at"] = next_wake_at
        self.comment(number, f"工程师｜DeepSeek｜`session-eng`\n```agent-waker-binding\n{json.dumps(data)}\n```",
                     when)

    def pages(self, url):
        if url.endswith("/issues?state=open&per_page=100"):
            return list(self.issues)
        match = re.search(r"/issues/(\d+)/comments\?per_page=100$", url)
        if match:
            return list(self.comments.get(match[1], []))
        raise AssertionError(url)

    def collect(self, now="2026-11-09T07:00:00Z"):
        state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        previous = {k: (state.get(k) or {}).get("baseline") or {} for k in ("claude", "deepseek")}
        return watch.collect_managers(pages=self.pages, now=now, previous=previous)

    def tick(self, now="2026-11-09T07:00:00Z", **kwargs):
        current = self.collect(now)["deepseek"]
        with patch.object(watch, "utc_now", return_value=now):
            tick_compat(self.path, snapshot_deepseek=lambda: current, **kwargs)
        return current

    def notices(self, inbox=None):
        return sorted((inbox or self.inbox).glob("notice-*.txt"))

    def take(self):
        texts = []
        for notice in self.notices():
            target = self.inbox / "delivered" / notice.name
            notice.replace(target)
            texts.append(target.read_text(encoding="utf-8"))
        return texts

    def test_routes_only_current_dispatch_to_deepseek(self):
        self.add_issue(1304)
        self.add_issue(1305, endpoint=watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.add_issue(1306, labels=())
        self.add_issue(1307)
        self.dispatch(1307, "v2", endpoint="other-host-deepseek")  # reassigned away
        self.assertEqual(list(self.collect()["deepseek"]["issues"]), ["1304"])

    def test_first_run_notifies_open_conditions_but_only_baselines_1339(self):
        self.add_issue(1304)
        self.comment(1339, f"大副｜Claude｜`lead`\n【大副 · 致 {DS} 组长：旧指示】")
        self.tick()
        [text] = self.take()
        self.assertIn("#1304", text)
        self.assertIn("新单", text)
        self.assertNotIn("\n#1339  ", text)

    def test_new_unbound_dispatch_notifies_once(self):
        self.tick()
        self.add_issue(1304)
        self.tick()
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 15:00:00 新单（派单 v1，没有本执行端的绑定）", text)
        self.tick()
        self.comment(1304, "组长｜DeepSeek｜test-host-deepseek\n【组长 · #1304 已建工程师会话】")
        self.tick()
        self.assertEqual(self.notices(), [])
        self.binding(1304)
        self.tick()
        self.assertEqual(self.notices(), [])

    def test_version_change_notifies(self):
        self.add_issue(1304)
        self.binding(1304, status="已交付")
        self.tick()
        self.assertEqual(self.notices(), [])
        self.dispatch(1304, "v2", when="2026-11-09T08:00:00Z")
        self.tick("2026-11-09T08:01:00Z")
        [text] = self.take()
        self.assertIn("派单版本变了（工程师确认 v1，当前 v2）", text)
        self.tick("2026-11-09T08:03:00Z")
        self.assertEqual(self.notices(), [])

    def test_next_wake_at_notifies_once_when_due(self):
        self.add_issue(1304)
        self.binding(1304, status="等到点", next_wake_at="2026-11-09T16:00:00+08:00")
        self.tick("2026-11-09T07:59:59Z")
        self.assertEqual(self.notices(), [])
        self.tick("2026-11-09T08:00:00Z")
        [text] = self.take()
        self.assertIn("#1304  2026-11-09 16:00:00 到点（next_wake_at）", text)
        self.tick("2026-11-09T08:02:00Z")
        self.tick("2026-11-09T09:00:00Z")
        self.assertEqual(self.notices(), [])

    def test_lead_reply_after_binding_update_notifies_in_any_status(self):  # #1326 v2: was 等大副/已交付 only
        for status in ("等大副", "已交付", "等到点", "进行中"):
            with self.subTest(status=status):
                self.setUp()
                self.add_issue(1304)
                self.comment(1304, "大副｜Claude｜`lead`\n【大副 · 旧回复】", "2026-11-09T06:00:00Z")
                self.binding(1304, status=status, when="2026-11-09T07:00:00Z")
                self.tick()
                self.assertEqual(self.notices(), [])  # a reply before the binding update does not count
                self.comment(1304, "大副｜Claude｜`lead`\n【大副 · 回复】", "2026-11-09T07:10:00Z")
                self.tick("2026-11-09T07:11:00Z")
                [text] = self.take()
                self.assertIn("大副新回复（评论 1003，工程师绑定状态“%s”）" % status, text)

    def test_engineer_and_leader_comments_do_not_notify_but_unsigned_ones_do(self):  # #1326 v2
        self.add_issue(1304)
        self.binding(1304)
        self.tick()
        self.comment(1304, "工程师｜DeepSeek｜`session-eng`\n进展")
        self.comment(1304, "组长｜DeepSeek｜x\n记录")
        self.tick()
        self.assertEqual(self.notices(), [])
        self.comment(1304, "人类留言")
        self.tick()
        [text] = self.take()
        self.assertIn("新评论 1004（第一行不是角色名，多半是负责人本人）", text)

    def test_1339_directives_to_this_endpoint_notify(self):
        self.tick()
        self.comment(1339, f"大副｜Claude｜`lead`\n【大副 · 致 {DS} 组长：测试】")
        self.comment(1339, f"大副｜Claude｜`lead`\n【大副 · 致 {DS}-other】")
        self.comment(1339, "大副｜Claude｜`lead`\n【大副 · 致 test-host-claude】")
        self.comment(1339, f"组长｜DeepSeek｜x\n【大副 · 致 {DS}】")
        self.tick()
        [text] = self.take()
        self.assertIn("#1339  2026-11-09 15:00:00 大副点名（评论 1000）", text)
        self.assertNotIn("评论 1001", text)
        self.tick()
        self.assertEqual(self.notices(), [])

    def test_notice_has_claude_format_and_deepseek_instruction(self):
        self.add_issue(1304)
        self.tick()
        [notice] = self.notices()
        lines = notice.read_text(encoding="utf-8").splitlines()
        batch = re.fullmatch(r"notice-([0-9a-f]{32})\.txt", notice.name)[1]
        self.assertEqual(lines[0], f"GitHub 有更新（本机只读监听，批次 {batch}，新加坡时间）：")
        self.assertTrue(lines[1].startswith("#1304  2026-11-09 15:00:00 "))
        self.assertIn("开工说明", lines[-1])
        self.assertIn("重新起等待程序", lines[-1])

    def test_waiter_receipt_finishes_batch_and_holds_later_changes_until_then(self):
        self.add_issue(1304)
        self.tick()
        self.add_issue(1305)
        self.tick()
        self.assertEqual(len(self.notices()), 1)  # 1305 waits for the receipt
        self.take()
        self.tick()
        state = json.loads(self.path.read_text(encoding="utf-8"))["deepseek"]
        self.assertTrue(state["last_delivery"]["receipt"].startswith("waiter:notice-"))
        [text] = self.take()
        self.assertIn("#1305", text)

    def test_claude_and_deepseek_routes_stay_separate(self):
        self.add_issue(1304)
        self.add_issue(1305, endpoint=watch.ROUTE_CONFIGS["claude"]["endpoint"])
        claude = self.collect()["claude"]
        tick_compat(self.path, snapshot_claude=lambda: claude)
        self.tick()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(list(state["claude"]["baseline"]["issues"]), ["1305"])
        self.assertEqual(self.notices(self.claude_inbox), [])
        [text] = self.take()
        self.assertNotIn("#1305", text)

    def test_deepseek_failure_does_not_block_other_targets(self):
        deliver, deliver_claude = Mock(return_value="r"), Mock(return_value=None)
        self.add_issue(1305, endpoint=watch.ROUTE_CONFIGS["claude"]["endpoint"])
        tick_compat(self.path, snapshot=lambda: msnap(), snapshot_claude=lambda: self.collect()["claude"])
        self.tick()
        self.add_issue(1304)
        self.comment(1305, "新留言")
        broken = Mock(side_effect=OSError("disk full"))
        current = self.collect()
        with self.assertRaisesRegex(OSError, "disk full"):
            tick_compat(self.path, snapshot=lambda: msnap(triggers=("x",)),
                       snapshot_claude=lambda: current["claude"],
                       snapshot_deepseek=lambda: current["deepseek"],
                       deliver=deliver, deliver_claude=deliver_claude, deliver_deepseek=broken)
        deliver.assert_called_once()
        deliver_claude.assert_called_once()
        broken.assert_called_once()

    def test_missing_notice_and_receipt_holds_until_resolved(self):
        self.add_issue(1304)
        self.tick()
        [notice] = self.notices()
        notice.unlink()
        self.tick()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        batch = state["deepseek"]["pending"]["id"]
        tick_compat(self.path, resolution=("deepseek_unsent", batch))
        self.tick()
        self.assertEqual(len(self.notices()), 1)


class DeepSeekCommandLineTest(unittest.TestCase):
    run_main = CommandLineTest.run_main

    def test_deepseek_resolution_flags(self):
        self.assertEqual(self.run_main("--resolve-sent", "deepseek", "abc"), ("deepseek", "sent", "abc"))
        self.assertEqual(self.run_main("--resolve-unsent", "deepseek", "abc"), ("deepseek", "unsent", "abc"))

    def test_sent_resolution_reaches_deepseek_state(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "state.json"
        new = {"issues": {"1304": {}}}
        watch.save(path, {"deepseek": {"baseline": {}, "pending": {"id": "D", "snapshot": new}}})
        tick_compat(path, resolution=("deepseek_sent", "D"))
        self.assertEqual(json.loads(path.read_bytes())["deepseek"], {"baseline": new})


class DeepSeekWakeFlagTest(unittest.TestCase):
    """#1324: wake-needed for the DeepSeek 组长, read by its 30-minute fallback timer."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        self.inbox = self.root / "deepseek"
        (self.inbox / "delivered").mkdir(parents=True)
        self.escalate = self.root / "escalate"
        self.state = {}

    def check(self, now, alive=False):
        with patch.object(watch, "utc_now", return_value=now), \
                patch.object(watch, "claude_waiter_alive", return_value=alive):
            watch.file_waiter_watchdog(self.path, self.state, "deepseek")
        flag = self.inbox / "wake-needed.txt"
        text = flag.read_text(encoding="utf-8") if flag.exists() else None
        flag.unlink(missing_ok=True)  # the fallback timer consumed it
        return text

    def started(self):
        (self.inbox / "waiter-started.txt").write_text("2026-11-20T07:59:00Z", encoding="utf-8")

    def lead(self):
        # #1352: the current 组长 session and its timer; only the file's presence is checked.
        (self.inbox / "lead.txt").write_text(
            "session-11111111-1111-4111-8111-111111111111\n"
            "schedule-22222222-2222-4222-8222-222222222222",
            encoding="utf-8",
        )

    def pending(self, at, batch="b1"):
        (self.inbox / f"notice-{batch}.txt").write_text("x", encoding="utf-8")
        self.state.setdefault("deepseek", {})["pending"] = {"id": batch, "at": at, "awaiting_waiter": True}

    def escalations(self):
        return [p.read_text(encoding="utf-8") for p in sorted(self.escalate.glob("*.md"))]

    def test_not_watched_until_a_waiter_has_started(self):
        self.pending("2026-11-20T08:00:00Z")
        for now in ("2026-11-20T08:00:00Z", "2026-11-20T08:30:00Z", "2026-11-20T10:00:00Z"):
            self.assertIsNone(self.check(now))
        self.assertEqual(self.escalations(), [])
        self.assertNotIn("wake", self.state["deepseek"])

    def test_lead_file_alone_enables_watchdog(self):  # #1352 A1①
        self.lead()
        self.assertFalse((self.inbox / "waiter-started.txt").exists())
        self.assertIsNone(self.check("2026-11-20T08:00:00Z"))
        self.assertIsNone(self.check("2026-11-20T08:09:59Z"))
        text = self.check("2026-11-20T08:10:00Z")
        self.assertIsNotNone(text, "lead.txt alone did not enable the watchdog")
        self.assertIn("等待程序已停 10 分钟", text)

    def test_no_marker_files_skip_watchdog(self):  # #1352 A1②
        self.assertIsNone(self.check("2026-11-20T08:00:00Z"))
        self.assertIsNone(self.check("2026-11-20T08:10:00Z"))
        self.assertNotIn("deepseek", self.state)

    def test_lead_file_with_waiter_started_still_watches(self):  # #1352 A1③
        self.lead()
        self.started()
        self.assertIsNone(self.check("2026-11-20T08:00:00Z"))
        self.assertIn("等待程序已停 10 分钟", self.check("2026-11-20T08:10:00Z"))

    def test_waiter_down_flags_after_ten_minutes(self):
        self.started()
        self.assertIsNone(self.check("2026-11-20T08:00:00Z"))
        self.assertIsNone(self.check("2026-11-20T08:09:59Z"))
        text = self.check("2026-11-20T08:10:00Z")
        self.assertIn("等待程序已停 10 分钟", text)
        self.assertIsNone(self.check("2026-11-20T08:12:00Z", alive=True))

    def test_untaken_notice_flags_after_five_minutes_without_transcript_check(self):
        self.started()
        self.pending("2026-11-20T08:00:00Z")
        self.assertIsNone(self.check("2026-11-20T08:04:59Z", alive=True))
        self.assertIn("untaken:b1", self.check("2026-11-20T08:05:00Z", alive=True))
        self.state["deepseek"] = {"last_delivery": {"batch": "b2", "receipt": "waiter:notice-b2.txt",
                                                    "at": "2026-11-20T09:00:00Z", "written_at": "2026-11-20T08:59:00Z"}}
        self.assertIsNone(self.check("2026-11-20T09:30:00Z", alive=True))  # no Claude transcript to read

    def test_reflags_every_thirty_minutes_then_escalates_once(self):
        self.started()
        self.pending("2026-11-20T08:00:00Z")
        self.assertIsNotNone(self.check("2026-11-20T08:05:00Z", alive=True))
        self.assertIsNone(self.check("2026-11-20T08:20:00Z", alive=True))  # timer has not had its turn yet
        self.assertIsNotNone(self.check("2026-11-20T08:35:00Z", alive=True))
        self.assertIsNone(self.check("2026-11-20T09:04:00Z", alive=True))
        self.assertEqual(self.escalations(), [])
        self.assertIsNone(self.check("2026-11-20T09:05:00Z", alive=True))
        [body] = self.escalations()
        self.assertIn("【存活检查 · 升级】本机 DeepSeek 组长会话（`test-host-deepseek`）", body)
        self.assertIn("写 wake-needed 标记 2 次（11-20 16:05、11-20 16:35），组长的 30 分钟存活检查没有处理好", body)
        self.assertIn("没被取走", body)
        self.assertIsNone(self.check("2026-11-20T12:00:00Z", alive=True))
        self.assertEqual(len(self.escalations()), 1)
        self.assertEqual([p.name[:9] for p in self.escalate.glob("*.md")], ["deepseek-"])

    def test_claude_and_lead_targets_reflag_every_thirty_minutes_too(self):  # #1326: was fifteen
        claude = self.root / "claude"
        claude.mkdir()
        (claude / "notice-c1.txt").write_text("x", encoding="utf-8")
        state = {"claude": {"pending": {"id": "c1", "at": "2026-11-20T08:00:00Z", "awaiting_waiter": True}}}
        for now, flagged in (("2026-11-20T08:05:00Z", True), ("2026-11-20T08:20:00Z", False),
                             ("2026-11-20T08:35:00Z", True)):
            with patch.object(watch, "utc_now", return_value=now):
                watch.claude_watchdog(self.path, state, inbox=claude, alive=lambda: True, last_reply=lambda: None)
            self.assertEqual((claude / "wake-needed.txt").exists(), flagged)
            (claude / "wake-needed.txt").unlink(missing_ok=True)


@unittest.skipUnless(shutil.which("pwsh"), "pwsh not installed")
class DeepSeekWaitScriptTest(unittest.TestCase):
    """#1324: deepseek-wait.ps1, run with a temporary USERPROFILE (Qoder and QoderCN below, #1326 v2)."""
    NAME = "deepseek"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.inbox = self.home / self.NAME
        self.SCRIPT = COLLAB_DIR / f"{self.NAME}-wait.ps1"

    def run_waiter(self, timeout=30):
        return subprocess.run(["pwsh", "-NoProfile", "-File", str(self.SCRIPT), "-DataDir", str(self.home)],
                                    capture_output=True, timeout=timeout)

    def test_takes_notice_prints_it_and_exits(self):
        (self.inbox / "delivered").mkdir(parents=True)
        (self.inbox / "notice-abc.txt").write_text("GitHub 有更新 #1304\n", encoding="utf-8")
        result = self.run_waiter()
        out = result.stdout.decode("utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("GitHub 有更新 #1304", out)
        self.assertIn(f"{self.NAME}-wait.ps1", out)
        self.assertTrue((self.inbox / "delivered" / "notice-abc.txt").exists())
        self.assertEqual(self.notices_left(), [])
        self.assertFalse((self.inbox / "waiter.pid").exists())
        self.assertTrue((self.inbox / "waiter-started.txt").exists())

    def test_running_waiter_is_not_duplicated(self):
        self.inbox.mkdir(parents=True)
        sleeper = subprocess.Popen(["pwsh", "-NoProfile", "-Command", "Start-Sleep 60"])
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        (self.inbox / "waiter.pid").write_text(str(sleeper.pid), encoding="utf-8")
        (self.inbox / "notice-abc.txt").write_text("x", encoding="utf-8")
        result = self.run_waiter()
        out = result.stdout.decode("utf-8")
        self.assertIn(f"已有等待进程 pid {sleeper.pid} 在运行", out)
        self.assertIn("这不是通知", out)
        self.assertEqual(len(self.notices_left()), 1)  # left for the running waiter

    def test_stale_pid_of_another_program_does_not_block(self):
        (self.inbox / "delivered").mkdir(parents=True)
        (self.inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")  # python, not pwsh
        (self.inbox / "notice-abc.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.run_waiter().returncode, 0)
        self.assertEqual(self.notices_left(), [])

    def notices_left(self):
        return sorted(self.inbox.glob("notice-*.txt"))


class QoderWaitScriptTest(DeepSeekWaitScriptTest):
    NAME = "qoder"


class QoderCNWaitScriptTest(DeepSeekWaitScriptTest):
    NAME = "qodercn"


LEAD_ID = "local_fm-test-0001"


class ManagerRoutesTest(unittest.TestCase):
    """#1326 v2: one collector for all six 组长 routes. Only the eight kinds of #1327 and comments without a role
    first line notify; each Issue line carries the dispatch version, the binding and the IDs the 组长 recorded."""
    ROUTES = {"codex": watch.ROUTE_CONFIGS["codex"]["endpoint"], "antigravity": watch.ROUTE_CONFIGS["antigravity"]["endpoint"], "claude": watch.ROUTE_CONFIGS["claude"]["endpoint"],
              "deepseek": DS, "qoder": watch.ROUTE_CONFIGS["qoder"]["endpoint"], "qodercn": watch.ROUTE_CONFIGS["qodercn"]["endpoint"]}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        watch.configure(make_config(self.root))
        self.inboxes = {k: self.root / k for k in ("claude", "deepseek", "qoder", "qodercn")}
        self.sent = {"codex": [], "antigravity": []}
        self.issues, self.comments, self.calls, self.next_id = [], {}, [], 5000

    # --- fake GitHub ---
    def add_issue(self, number, endpoint, version="v1", when=TIME, labels=("新轨",)):
        self.issues = [i for i in self.issues if i["number"] != number]
        self.issues.append({"number": number, "state": "open", "body": "", "updated_at": when,
                            "labels": [{"name": n} for n in labels]})
        return self.dispatch(number, version, endpoint, when)

    def dispatch(self, number, version, endpoint, when=TIME):
        data = json.dumps({"version": version, "endpoint": endpoint, "first_mate_session_id": LEAD_ID})
        cid = self.comment(number, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 派单 {version}】\n"
                                   f"```agent-waker-dispatch\n{data}\n```", when)
        issue = next(i for i in self.issues if i["number"] == number)
        issue["body"] = f"正文\n```agent-waker-pointer\n{{\"version\":\"{version}\",\"comment_id\":{cid}}}\n```"
        return cid

    def comment(self, number, body, when=TIME):
        self.next_id += 1
        self.comments.setdefault(str(number), []).append(
            {"id": self.next_id, "created_at": when, "updated_at": when, "body": body})
        return self.next_id

    def binding(self, number, endpoint, status="进行中", version="v1", when=TIME, session="local_eng", **extra):
        data = {"endpoint": endpoint, "session_id": session, "confirmed_version": version, "status": status, **extra}
        return self.comment(number, f"工程师｜X｜`{session}`\n```agent-waker-binding\n{json.dumps(data)}\n```", when)

    def reply(self, number, when=TIME):
        return self.comment(number, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 回复】请继续", when)

    def pages(self, url):
        self.calls.append(url)
        if url.endswith("/issues?state=open&per_page=100"):
            return list(self.issues)
        match = re.search(r"/issues/(\d+)/comments\?per_page=100$", url)
        if match:
            return list(self.comments.get(match[1], []))
        raise AssertionError(url)

    # --- runs ---
    def collect(self, now=TIME, ci=None):
        state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        previous = {k: (state.get(k) or {}).get("baseline") or {} for k in self.ROUTES}
        return watch.collect_managers(pages=self.pages, now=now, previous=previous, ci=ci)

    def tick(self, now=TIME, ci=None, **kwargs):
        current = self.collect(now, ci)
        with patch.object(watch, "utc_now", return_value=now):
            tick_compat(self.path, snapshot=lambda: current["codex"], deliver=self.codex,
                       snapshot_agy=lambda: current["antigravity"], deliver_agy=self.agy,
                       snapshot_claude=lambda: current["claude"], snapshot_deepseek=lambda: current["deepseek"],
                       snapshot_qoder=lambda: current["qoder"], snapshot_qodercn=lambda: current["qodercn"], **kwargs)

    def codex(self, message):
        self.sent["codex"].append(message)
        return "receipt"

    def agy(self, message):
        self.sent["antigravity"].append(message)
        return "delivered"

    def messages(self):
        """{route: [messages since the last call]}; file notices are taken the way a waiter takes them."""
        got = {key: list(texts) for key, texts in self.sent.items() if texts}
        for texts in self.sent.values():
            texts.clear()
        for key, inbox in self.inboxes.items():
            for notice in sorted(inbox.glob("notice-*.txt")):
                target = inbox / "delivered" / notice.name
                notice.replace(target)
                got.setdefault(key, []).append(target.read_text(encoding="utf-8"))
        return got

    def start(self):
        self.tick()
        self.assertEqual(self.messages(), {})

    # #1334 A6: the 未绑定提醒 reaches every 组长 route, recognized by its 组长｜<软件>｜ first line.
    SOFTWARE = {"codex": "Codex", "antigravity": "Antigravity", "claude": "Claude", "deepseek": "DeepSeek",
                "qoder": "Qoder", "qodercn": "QoderCN"}

    def test_unbound_reminder_on_every_route(self):
        self.start()
        for n, (key, endpoint) in enumerate(self.ROUTES.items()):
            self.add_issue(1312 + n, endpoint)
            self.comment(1312 + n, f"组长｜{self.SOFTWARE[key]}｜`x`\n【组长 · #{1312 + n} 已建工程师会话】")
        self.tick()
        self.messages()  # 新单
        self.tick("2026-11-09T07:29:00Z")
        self.assertEqual(self.messages(), {})
        self.tick("2026-11-09T07:30:00Z")
        got = self.messages()
        self.assertEqual(set(got), set(self.ROUTES))
        for n, key in enumerate(self.ROUTES):
            [text] = got[key]
            self.assertIn(f"#{1312 + n}  2026-11-09 15:30:00 未绑定提醒｜已建工程师会话 30 分钟仍没有绑定", text)
            self.assertIn("按 #1339 与 rule/roles/dispatcher.md 写【唤醒异常】，不要重复建会话", text)
        self.tick("2026-11-09T08:30:00Z")
        self.assertEqual(self.messages(), {})

    def test_unbound_reminder_ignores_other_software_record(self):  # a Qoder record does not count for QoderCN
        self.start()
        self.add_issue(1312, watch.ROUTE_CONFIGS["qodercn"]["endpoint"])
        self.comment(1312, "组长｜Qoder｜`x`\n【组长 · #1312 已建工程师会话】")
        self.tick()
        self.messages()
        self.tick("2026-11-09T08:00:00Z")
        self.assertEqual(self.messages(), {})

    # --- routing ---
    def test_each_route_gets_only_issues_currently_dispatched_to_it(self):
        for n, endpoint in enumerate(self.ROUTES.values()):
            self.add_issue(1312 + n, endpoint)
        self.add_issue(1330, "other-host-claude")
        self.add_issue(1331, watch.ROUTE_CONFIGS["claude"]["endpoint"], labels=())
        self.add_issue(1332, watch.ROUTE_CONFIGS["qoder"]["endpoint"])
        self.dispatch(1332, "v2", "other-host-qoder")  # reassigned away
        self.assertEqual({k: list(v["issues"]) for k, v in self.collect().items()},
                         {k: [str(1312 + n)] for n, k in enumerate(self.ROUTES)})

    def test_live_run_reads_each_github_endpoint_once(self):
        for n, endpoint in enumerate(self.ROUTES.values()):
            self.add_issue(1312 + n, endpoint)
        pages = watch.cached(self.pages)
        watch.collect_managers(pages=pages, now=TIME)
        watch.collect_first_mate(pages=pages, get_issue=lambda number: {"body": duty_body()})
        self.assertEqual(len(self.calls), 1 + 6 + 1)  # open Issues, each managed Issue's comments, #1339
        self.assertEqual(len(self.calls), len(set(self.calls)))

    # --- the eight kinds ---
    def test_new_unbound_dispatch_notifies_every_route_once(self):  # 1
        self.start()
        for n, endpoint in enumerate(self.ROUTES.values()):
            self.add_issue(1312 + n, endpoint)
        self.tick()
        got = self.messages()
        self.assertEqual(set(got), set(self.ROUTES))
        for n, key in enumerate(self.ROUTES):
            [text] = got[key]
            self.assertIn(f"#{1312 + n}  2026-11-09 15:00:00 新单（派单 v1，没有本执行端的绑定）"
                          "｜派单 v1｜未绑定｜组长记录：无", text)
        self.tick()
        self.assertEqual(self.messages(), {})

    def test_version_due_and_reply_in_any_status_each_notify_once(self):  # 2, 3, 4
        self.start()
        self.add_issue(1313, DS)
        self.binding(1313, DS, status="等到点", when="2026-11-09T07:01:00Z",
                     next_wake_at="2026-11-09T16:00:00+08:00")
        self.tick("2026-11-09T07:02:00Z")
        self.assertEqual(self.messages(), {})  # a new Issue that is already bound is none of the eight
        reply = self.reply(1313, "2026-11-09T07:05:00Z")
        self.tick("2026-11-09T07:06:00Z")
        [text] = self.messages()["deepseek"]
        self.assertIn(f"大副新回复（评论 {reply}，工程师绑定状态“等到点”）", text)
        self.tick("2026-11-09T07:59:59Z")
        self.assertEqual(self.messages(), {})
        self.tick("2026-11-09T08:00:00Z")
        [text] = self.messages()["deepseek"]
        self.assertIn("#1313  2026-11-09 16:00:00 到点（next_wake_at）", text)
        self.dispatch(1313, "v2", DS, "2026-11-09T08:10:00Z")
        self.tick("2026-11-09T08:11:00Z")
        [text] = self.messages()["deepseek"]
        self.assertIn("派单版本变了（工程师确认 v1，当前 v2）｜派单 v2｜绑定 local_eng（等到点）", text)
        self.assertNotIn("大副新回复", text)  # the new dispatch comment is the version change itself
        self.tick("2026-11-09T08:12:00Z")
        self.assertEqual(self.messages(), {})

    def test_lead_reply_while_in_progress_notifies(self):  # 4: #1315 waited ~2 hours for this
        self.start()
        self.add_issue(1313, watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.binding(1313, watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.tick()
        reply = self.reply(1313, "2026-11-09T07:05:00Z")
        self.tick("2026-11-09T07:06:00Z")
        [text] = self.messages()["claude"]
        self.assertIn(f"大副新回复（评论 {reply}，工程师绑定状态“进行中”）｜派单 v1｜绑定 local_eng（进行中）", text)

    def test_stall_reminds_once_per_quiet_spell(self):  # 5
        self.start()
        self.add_issue(1313, watch.ROUTE_CONFIGS["codex"]["endpoint"])
        self.binding(1313, watch.ROUTE_CONFIGS["codex"]["endpoint"])
        self.tick()
        self.tick("2026-11-09T07:29:59Z")
        self.assertEqual(self.messages(), {})
        self.tick("2026-11-09T07:30:00Z")
        [text] = self.messages()["codex"]
        self.assertIn("卡住提醒｜会话 local_eng 进行中已 30 分钟无动静，请核对该会话是否仍在运行", text)
        self.tick("2026-11-09T08:00:00Z")
        self.assertEqual(self.messages(), {})
        self.comment(1313, "工程师｜X｜`local_eng`\n进展", "2026-11-09T08:05:00Z")
        self.tick("2026-11-09T08:34:59Z")
        self.assertEqual(self.messages(), {})
        self.tick("2026-11-09T08:35:00Z")
        self.assertIn("进行中已 30 分钟无动静", self.messages()["codex"][0])

    def test_ci_result_reaches_any_route(self):  # 6
        self.start()
        self.add_issue(1313, watch.ROUTE_CONFIGS["qoder"]["endpoint"])
        self.binding(1313, watch.ROUTE_CONFIGS["qoder"]["endpoint"])
        self.tick()
        run = {"sha": "abc1234def", "run": 7, "result": "success", "at": "2026-11-09T07:10:00Z"}
        self.tick(ci=lambda numbers: {"1313": {"1333": run}})
        [text] = self.messages()["qoder"]
        self.assertIn("#1313  2026-11-09 15:10:00 PR #1333 ci-required 成功（提交 abc1234）", text)
        self.tick(ci=lambda numbers: {"1313": {"1333": run}})
        self.assertEqual(self.messages(), {})

    def test_reassignment_away_notifies_once(self):  # 7
        self.start()
        self.add_issue(1313, watch.ROUTE_CONFIGS["antigravity"]["endpoint"])
        self.tick()
        self.messages()
        self.dispatch(1313, "v2", "other-host-antigravity", "2026-11-09T07:10:00Z")
        self.tick()
        [text] = self.messages()["antigravity"]
        self.assertIn("#1313  2026-11-09 15:00:00 不再派给本执行端", text)
        self.assertNotIn("｜派单", text)
        self.tick()
        self.assertEqual(self.messages(), {})

    def test_1339_directive_reaches_every_listed_recipient(self):  # 8: 900000 reached only the first
        self.start()
        several = self.comment(1339, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 致 test-host-codex、"
                                     "other-host-codex、test-host-deepseek、other-host-deepseek 组长】只读调研")
        one = self.comment(1339, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 致 test-host-qodercn 组长："
                                 "请 test-host-qoder 配合】")
        self.tick()
        got = self.messages()
        self.assertEqual(set(got), {"codex", "deepseek", "qodercn"})
        for key in ("codex", "deepseek"):
            self.assertIn(f"#1339  2026-11-09 15:00:00 大副点名（评论 {several}）", got[key][0])
        self.assertIn(f"大副点名（评论 {one}）", got["qodercn"][0])
        self.tick()
        self.assertEqual(self.messages(), {})

    # #1334 A4: the 点名 row carries the directive text from the third line on (first 600 characters).
    def test_1339_directive_row_carries_text(self):
        self.start()
        cid = self.comment(1339, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 致 test-host-qoder 组长】\n"
                                 "\n请只读核对 #1312 的绑定。\n做完回复本评论。")
        self.tick()
        [text] = self.messages()["qoder"]
        self.assertIn(f"大副点名（评论 {cid}）：请只读核对 #1312 的绑定。\n做完回复本评论。", text)
        self.assertNotIn("…（未完", text)

    def test_1339_directive_text_cut_at_600_characters(self):
        self.start()
        cid = self.comment(1339, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 致 test-host-qoder】\n"
                                 + "甲" * 599 + "乙丙丁")
        self.tick()
        [text] = self.messages()["qoder"]
        self.assertIn("：" + "甲" * 599 + f"乙…（未完，见评论 {cid}）", text)
        self.assertNotIn("丙", text)

    def test_1339_directive_text_reaches_each_listed_recipient(self):
        self.start()
        cid = self.comment(1339, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 致 test-host-codex、"
                                 "test-host-deepseek 组长】\n各自只读调研一次。")
        self.tick()
        got = self.messages()
        for key in ("codex", "deepseek"):
            self.assertIn(f"大副点名（评论 {cid}）：各自只读调研一次。", got[key][0])

    def test_addressed_to_reads_the_recipients_on_the_second_line(self):
        e = watch.ROUTE_CONFIGS["codex"]["endpoint"]
        for body in (f"来源\n【大副 · 致 {e}】", f"来源\r\n【大副 · 致 {e} · 测试】",
                     f"来源\n\n【大副 · 致 {e}】", f"来源\n  【大副 · 致 {e}】",
                     f"来源\n【大副 · 致 other-host-codex、{e} 组长】"):
            self.assertTrue(watch.addressed_to(e, body), body)
        for body in (f"【大副 · 致 {e}】\n普通第二行", f"来源\n普通第二行\n【大副 · 致 {e}】",
                     f"来源\n【大副 · 致 {e}-other】", "来源\n【大副 · 致 other-host-codex】",
                     f"来源\n【大副 · 致 other-host-codex：转告 {e}】", "来源\n【接入申请】", None):
            self.assertFalse(watch.addressed_to(e, body), body)

    # --- the extra rule and what no longer notifies ---
    def test_only_comments_without_a_role_first_line_notify(self):
        self.start()
        self.add_issue(1313, watch.ROUTE_CONFIGS["qoder"]["endpoint"])
        self.binding(1313, watch.ROUTE_CONFIGS["qoder"]["endpoint"], status="等大副")
        self.tick()
        for body in ("工程师｜Qoder（test-host-qoder）｜`x`\n进展",
                     "【组长】新建工程师会话｜执行端：test-host-qoder｜会话ID："
                     "33333333-3333-3333-3333-333333333333｜派单版本：v1",
                     "组长｜Qoder｜x\n记录", f"大副｜Claude｜`{LEAD_ID}`\n普通说明",
                     "认领｜other-host-qoder｜s", "存活检查｜本机 test-host｜监听程序生成\n【存活检查 · 升级】x",
                     "组长｜Claude｜`local_x`\n别的执行端的记录"):
            self.comment(1313, body)
        self.binding(1313, "other-host-qoder")  # another endpoint's binding
        self.issues[0]["body"] += "\n正文改了"
        self.tick()
        self.assertEqual(self.messages(), {})
        human = self.comment(1313, "这个先停一下，等我看完")
        self.tick()
        [text] = self.messages()["qoder"]
        self.assertIn(f"新评论 {human}（第一行不是角色名，多半是负责人本人）", text)
        self.tick()
        self.assertEqual(self.messages(), {})

    def test_reply_notifies_even_when_the_binding_changed_before_the_next_run(self):  # #1326 v3 gap
        self.start()
        self.add_issue(1313, watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.binding(1313, watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.tick()
        reply = self.reply(1313, "2026-11-09T07:05:00Z")
        self.binding(1313, watch.ROUTE_CONFIGS["claude"]["endpoint"], status="等大副", when="2026-11-09T07:06:00Z")
        self.tick("2026-11-09T07:07:00Z")
        [text] = self.messages()["claude"]
        self.assertIn(f"大副新回复（评论 {reply}，工程师绑定状态“等大副”）", text)
        self.tick("2026-11-09T07:08:00Z")
        self.assertEqual(self.messages(), {})

    def test_new_issue_does_not_replay_old_replies_but_later_ones_notify_even_unbound(self):
        self.start()
        self.add_issue(1313, DS)
        self.reply(1313)  # history at the time the Issue is first seen
        self.tick()
        [text] = self.messages()["deepseek"]
        self.assertIn("新单", text)
        self.assertNotIn("大副新回复", text)
        reply = self.reply(1313, "2026-11-09T07:05:00Z")
        self.tick("2026-11-09T07:06:00Z")
        [text] = self.messages()["deepseek"]
        self.assertIn(f"大副新回复（评论 {reply}，工程师绑定状态“未绑定”）", text)

    def test_v2_baseline_without_replies_only_starts_tracking_them(self):
        self.start()
        self.add_issue(1313, watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.binding(1313, watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.tick()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        del state["claude"]["baseline"]["issues"]["1313"]["replies"]  # as written by #1326 v2
        watch.save(self.path, state)
        self.reply(1313, "2026-11-09T06:59:00Z")  # posted before the switch, not yet seen
        self.tick("2026-11-09T07:01:00Z")
        self.assertEqual(self.messages(), {})
        reply = self.reply(1313, "2026-11-09T07:05:00Z")
        self.tick("2026-11-09T07:06:00Z")
        self.assertIn(f"大副新回复（评论 {reply}", self.messages()["claude"][0])

    # --- what each line carries ---
    def test_notice_line_carries_version_binding_and_recorded_ids(self):
        self.start()
        self.add_issue(1313, DS)
        self.comment(1313, "组长｜DeepSeek｜`test-host-deepseek`\n\n【组长 · #1313 已建工程师会话】\n\n"
                           f"- 派单：v1，执行端 `test-host-deepseek`，`first_mate_session_id` = `{LEAD_ID}`\n"
                           "- 新工程师会话：`session-44444444-4444-4444-4444-444444444444`\n"
                           "- 投递：`schedule-55555555-5555-5555-5555-555555555555`，`target=new_once`")
        self.binding(1313, DS, session="session-44444444-4444-4444-4444-444444444444")
        self.tick()
        self.reply(1313, "2026-11-09T07:05:00Z")
        self.tick("2026-11-09T07:06:00Z")
        [text] = self.messages()["deepseek"]
        self.assertIn("｜派单 v1｜绑定 session-44444444-4444-4444-4444-444444444444（进行中）｜组长记录："
                      "工程师会话 session-44444444-4444-4444-4444-444444444444、"
                      "定时任务 schedule-55555555-5555-5555-5555-555555555555", text)
        self.assertNotIn(LEAD_ID, text)

    def test_manager_record_reads_each_endpoints_own_record_formats(self):
        def c(cid, body, when=TIME):
            return {"id": cid, "created_at": when, "body": body}
        claude = [c(1, "组长｜Claude｜`local_00000001-0000-0000-0000-000000000001`\n"
                       "【组长 · test-host-claude】#1324 工程师会话已开工\n\n"
                       "- 工程师会话：`local_00000002-0000-0000-0000-000000000002`"),
                  c(2, "组长｜Claude｜`local_00000001-0000-0000-0000-000000000001`\n"
                       "【组长 · test-host-claude】#1324 已留启动卡片，等负责人点", "2026-11-09T08:00:00Z")]
        self.assertEqual(watch.manager_record(claude, watch.ROUTE_CONFIGS["claude"]["endpoint"], watch.MANAGER_ROUTES["claude"][1]),
                         [["工程师会话", "local_00000002-0000-0000-0000-000000000002"]])
        qoder = [c(3, "【组长】新建工程师会话｜执行端：test-host-qoder｜会话ID："
                      "33333333-3333-3333-3333-333333333333｜派单版本：v1")]
        self.assertEqual(watch.manager_record(qoder, watch.ROUTE_CONFIGS["qoder"]["endpoint"], watch.MANAGER_ROUTES["qoder"][1]),
                         [["工程师会话", "33333333-3333-3333-3333-333333333333"]])
        self.assertEqual(watch.manager_record(qoder, watch.ROUTE_CONFIGS["qodercn"]["endpoint"], watch.MANAGER_ROUTES["qodercn"][1]), [])
        self.assertEqual(watch.manager_record(qoder, DS, watch.MANAGER_ROUTES["deepseek"][1]), [])

    # --- switching over and new routes ---
    def test_pre_v2_baseline_only_starts_tracking_but_1339_and_reassignment_still_notify(self):
        self.add_issue(1313, watch.ROUTE_CONFIGS["claude"]["endpoint"])  # unbound at the switch: was notified before, not replayed
        self.add_issue(1314, watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.binding(1314, watch.ROUTE_CONFIGS["claude"]["endpoint"])
        self.reply(1314)  # an old reply after the binding: not replayed either
        self.add_issue(1315, watch.ROUTE_CONFIGS["codex"]["endpoint"])  # was this endpoint's before the switch
        old = {"issues": {n: {"comments": {}} for n in ("1313", "1314", "1315")}, "duty_comments": {}, "left": {}}
        watch.save(self.path, {"claude": {"baseline": old}})
        directive = self.comment(1339, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 致 test-host-claude 组长】查单")
        self.tick()
        got = self.messages()
        self.assertEqual(list(got), ["claude"])
        [text] = got["claude"]
        self.assertIn(f"大副点名（评论 {directive}）", text)
        self.assertIn("#1315  2026-11-09 15:00:00 不再派给本执行端", text)
        self.assertNotIn("#1313", text)
        self.assertNotIn("#1314", text)
        reply = self.reply(1314, "2026-11-09T07:10:00Z")
        self.tick()
        self.assertIn(f"大副新回复（评论 {reply}", self.messages()["claude"][0])

    def test_new_routes_first_run_notifies_open_conditions_and_only_baselines_1339(self):
        self.add_issue(1313, watch.ROUTE_CONFIGS["qodercn"]["endpoint"])
        self.comment(1339, f"大副｜Claude｜`{LEAD_ID}`\n【大副 · 致 test-host-qodercn 组长：旧指示】")
        self.tick()
        got = self.messages()
        self.assertEqual(list(got), ["qodercn"])
        [text] = got["qodercn"]
        self.assertIn("#1313  2026-11-09 15:00:00 新单", text)
        self.assertNotIn("\n#1339  ", text)
        self.assertTrue(text.rstrip().endswith("请按开工说明【每次被叫醒】处理上面列出的单（#1339 一行是给本执行端的指示）。"
                                               "处理完重新起等待程序。"))
        self.assertTrue((self.inboxes["qodercn"] / "delivered").is_dir())
        self.assertFalse((self.inboxes["qoder"]).exists() and list(self.inboxes["qoder"].glob("notice-*")))

    def test_one_route_failing_does_not_block_the_others(self):
        self.start()
        for n, endpoint in enumerate(self.ROUTES.values()):
            self.add_issue(1312 + n, endpoint)
        broken = Mock(side_effect=OSError("disk full"))
        with self.assertRaisesRegex(OSError, "disk full"):
            self.tick(deliver_qoder=broken)
        broken.assert_called_once()
        self.assertEqual(set(self.messages()), set(self.ROUTES) - {"qoder"})
        self.assertIn("pending", json.loads(self.path.read_text(encoding="utf-8"))["qoder"])

    def test_qoder_hold_is_resolved_by_its_own_flags(self):
        self.start()
        self.add_issue(1313, watch.ROUTE_CONFIGS["qoder"]["endpoint"])
        self.tick()
        [notice] = sorted(self.inboxes["qoder"].glob("notice-*.txt"))
        notice.unlink()
        self.tick()
        batch = json.loads(self.path.read_text(encoding="utf-8"))["qoder"]["pending"]["id"]
        tick_compat(self.path, resolution=("qoder_unsent", batch))
        self.tick()
        self.assertEqual(len(self.messages()["qoder"]), 1)


class QoderCommandLineTest(unittest.TestCase):
    run_main = CommandLineTest.run_main

    def test_qoder_and_qodercn_resolution_flags(self):
        for name in ("qoder", "qodercn"):
            for outcome in ("sent", "unsent"):
                self.assertEqual(self.run_main(f"--resolve-{outcome}", name, "abc"), (name, outcome, "abc"))

    def test_sent_resolution_reaches_only_its_route(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "state.json"
        new = {"issues": {"1313": {}}}
        others = {"qoder": {"baseline": {}, "pending": {"id": "Q", "snapshot": new}}}
        watch.save(path, {**others, "qodercn": {"baseline": {}, "pending": {"id": "C", "snapshot": new}}})
        tick_compat(path, resolution=("qodercn_sent", "C"))
        state = json.loads(path.read_bytes())
        self.assertEqual(state["qodercn"], {"baseline": new})
        self.assertEqual(state["qoder"], others["qoder"])


class QoderWakeFlagTest(unittest.TestCase):
    """#1326 v2: Qoder/QoderCN waiters are watched like DeepSeek's, once they have started."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        self.escalate = self.root / "escalate"
        self.state = {}

    def test_qoder_and_qodercn_flag_then_escalate_in_their_own_folders(self):
        for key, label in (("qoder", "Qoder"), ("qodercn", "QoderCN")):
            inbox = self.root / key
            (inbox / "delivered").mkdir(parents=True)
            if True:
                def check(now):
                    with patch.object(watch, "utc_now", return_value=now), \
                            patch.object(watch, "claude_waiter_alive", return_value=False):
                        watch.file_waiter_watchdog(self.path, self.state, key)
                    flag = inbox / "wake-needed.txt"
                    text = flag.read_text(encoding="utf-8") if flag.exists() else None
                    flag.unlink(missing_ok=True)
                    return text
                self.assertIsNone(check("2026-11-20T09:00:00Z"))  # no waiter has started yet
                (inbox / "waiter-started.txt").write_text("x", encoding="utf-8")
                self.assertIsNone(check("2026-11-20T09:00:00Z"))
                self.assertIn("等待程序已停 10 分钟", check("2026-11-20T09:10:00Z"))
                self.assertIsNone(check("2026-11-20T09:39:00Z"))
                self.assertIsNotNone(check("2026-11-20T09:40:00Z"))
                self.assertIsNone(check("2026-11-20T10:10:00Z"))
            [body] = [p.read_text(encoding="utf-8") for p in self.escalate.glob(f"{key}-*.md")]
            self.assertIn(f"【存活检查 · 升级】本机 {label} 组长会话（`test-host-{key}`）", body)
            self.assertIn("组长的 30 分钟存活检查没有处理好", body)


class AntigravityRelayTest(unittest.TestCase):
    """#1326 v4: the Antigravity route writes notice files for the macs-relay sidecar (as Mac #1323), and a
    10-minute backlog or a failed relay leaves one escalation (as Mac #1325 v4)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        self.inbox = self.root / "antigravity"
        self.escalate = self.root / "escalate"
        self.state = {}

    def run_tick(self, snap):
        tick_compat(self.path, snapshot_agy=lambda: snap)

    def notice(self, name, folder="", at="2026-11-24T14:00:00Z", text="#1339  2026-11-24 22:00:00 大副点名（评论 1）"):
        target = self.inbox / folder / f"notice-{name}.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        stamp = watch.datetime.fromisoformat(at).timestamp()
        os.utime(target, (stamp, stamp))
        return target

    def check(self, now):
        with patch.object(watch, "claude_waiter_alive", return_value=True):
            watch.antigravity_watch(self.path, self.state, now=now)
        return [p.read_text(encoding="utf-8") for p in sorted(self.escalate.glob("antigravity-*.md"))]

    def test_delivery_writes_a_notice_file_for_the_relay(self):
        self.run_tick(msnap("1302"))
        self.run_tick(msnap("1302", triggers=("x",)))
        [notice] = sorted(self.inbox.glob("notice-*.txt"))
        self.assertIn("#1302", notice.read_text(encoding="utf-8"))
        state = json.loads(self.path.read_text(encoding="utf-8"))["antigravity"]
        self.assertTrue(state["pending"]["awaiting_waiter"])

    def test_delivered_is_the_receipt_and_failed_is_skipped_not_held(self):
        self.run_tick(msnap("1302"))
        self.run_tick(msnap("1302", triggers=("x",)))
        [notice] = sorted(self.inbox.glob("notice-*.txt"))
        (self.inbox / "failed").mkdir()
        notice.replace(self.inbox / "failed" / notice.name)
        with self.assertLogs(level="INFO") as logs:
            self.run_tick(msnap("1302", triggers=("x", "y")))
        self.assertTrue(any("SKIPPED [antigravity]" in line for line in logs.output))
        state = json.loads(self.path.read_text(encoding="utf-8"))["antigravity"]
        self.assertEqual(state["last_delivery"]["receipt"], f"failed:{notice.name}")
        [second] = sorted(self.inbox.glob("notice-*.txt"))  # the next change is written, x is not re-sent
        self.assertIn("事件 y", second.read_text(encoding="utf-8"))
        self.assertNotIn("事件 x", second.read_text(encoding="utf-8"))
        second.replace(self.inbox / "delivered" / second.name)
        with self.assertLogs(level="INFO") as logs:
            self.run_tick(msnap("1302", triggers=("x", "y")))
        self.assertTrue(any("DELIVERED [antigravity]" in line for line in logs.output))

    def test_backlog_escalates_once_after_ten_minutes_and_clears_when_taken(self):
        self.inbox.mkdir()
        stuck = self.notice("a", at="2026-11-24T14:00:00Z")
        self.assertEqual(self.check("2026-11-24T14:09:59Z"), [])
        [body] = self.check("2026-11-24T14:10:00Z")
        self.assertIn("【存活检查 · 升级】本机 Antigravity 组长会话（`22222222-2222-2222-2222-222222222222`）", body)
        self.assertIn("积压：notice-a.txt（#1339，11-24 22:00 写出）已 10 分钟没有被 sidecar 移走，sidecar 在运行", body)
        self.assertEqual(len(self.check("2026-11-24T15:00:00Z")), 1)  # same problem: once
        (self.inbox / "delivered").mkdir()
        stuck.replace(self.inbox / "delivered" / stuck.name)
        with self.assertLogs(level="INFO") as logs:
            self.check("2026-11-24T15:01:00Z")
        self.assertTrue(any("ESCALATE_CLEAR [antigravity]" in line for line in logs.output))
        self.notice("b", at="2026-11-24T15:02:00Z")
        self.assertEqual(len(self.check("2026-11-24T15:12:00Z")), 2)  # a new problem after recovery

    def test_failed_relay_escalates_once_with_the_logged_reason_until_a_later_delivery(self):
        self.inbox.mkdir()
        self.notice("old", "failed", at="2026-11-24T13:00:00Z")
        self.notice("ok", "delivered", at="2026-11-24T13:30:00Z")
        self.assertEqual(self.check("2026-11-24T14:00:00Z"), [])  # failed before the last delivery: not counted
        self.notice("bad", "failed", at="2026-11-24T14:05:00Z")
        (self.inbox / "sidecar.log").write_text(
            "2026-11-24T14:04:00.000Z FAILED notice-bad.txt attempt 2/3: send-message exit 1: first\n"
            "2026-11-24T14:05:00.000Z FAILED notice-bad.txt attempt 3/3: send-message exit 1: refused\n", encoding="utf-8")
        [body] = self.check("2026-11-24T14:06:00Z")
        self.assertIn("转送失败：notice-bad.txt（#1339，11-24 22:05 写出）已进 `failed\\`；最后一次原因：attempt 3/3: send-message exit 1: refused", body)
        self.assertIn("sidecar 隔 60 秒重试，3 次都失败", body)
        self.notice("bad2", "failed", at="2026-11-24T14:20:00Z")
        self.assertEqual(len(self.check("2026-11-24T14:21:00Z")), 1)  # still the same problem
        self.notice("later", "delivered", at="2026-11-24T14:30:00Z")
        self.check("2026-11-24T14:31:00Z")
        self.assertNotIn("relay_escalated", self.state["antigravity"])

    def test_no_folder_or_broken_files_never_raise(self):
        self.assertEqual(self.check("2026-11-24T14:00:00Z"), [])
        self.inbox.mkdir()
        with patch.object(watch, "escalate", side_effect=OSError("disk full")):
            self.notice("a", at="2026-11-24T14:00:00Z")
            with self.assertLogs(level="ERROR") as logs:
                self.check("2026-11-24T14:30:00Z")
        self.assertTrue(any("ESCALATE_FAILED [antigravity]" in line for line in logs.output))


class AntigravityLeadWatchTest(unittest.TestCase):
    """#1336: when lead\\antigravity-session.txt matches the on-duty lead, watch.py uses sidecar relay monitoring
    for lead\\ instead of claude_watchdog(target='lead'), and reports sidecar waiter status accurately."""

    LEAD_AGY = "66666666-6666-6666-6666-666666666666"
    LEAD_CLAUDE = "local_claude-lead-1"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        watch.configure(make_config(self.root))
        self.path = self.root / "state.json"
        self.lead_inbox = self.root / "first-mate"
        self.agy_inbox = self.root / "antigravity"
        self.claude_inbox = self.root / "claude"
        self.escalate = self.root / "escalate"
        for d in (self.lead_inbox, self.agy_inbox, self.claude_inbox):
            (d / "delivered").mkdir(parents=True)
        (self.claude_inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
        self.enterContext(patch.object(watch, "FILE_WAITERS", ()))

    def setup_lead(self, session, agy_marker=None, state_extra=None):
        (self.lead_inbox / "session.txt").write_text(session, encoding="utf-8")
        marker = self.lead_inbox / "antigravity-session.txt"
        if agy_marker is None:
            marker.unlink(missing_ok=True)
        else:
            marker.write_text(agy_marker, encoding="utf-8")
        state = {"first_mate": {"baseline": {"on_duty": session, "issues": {}}, **(state_extra or {})}}
        watch.save(self.path, state)

    def notice(self, name, folder="", at="2026-11-25T14:00:00Z",
               text="#1336  2026-11-25 22:00:00 新评论"):
        target = self.lead_inbox / folder / f"notice-{name}.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        stamp = watch.datetime.fromisoformat(at).timestamp()
        os.utime(target, (stamp, stamp))
        return target

    def live_tick(self, now, on_duty, transcript_reply=None):
        transcript = self.root / "stale-claude.jsonl"
        if transcript_reply is not None:
            row = {"type": "assistant", "madeBy": "model", "timestamp": transcript_reply}
            transcript.write_text(json.dumps(row) + "\n", encoding="utf-8")

        def fake_transcript(inbox=None):
            if inbox == self.lead_inbox and (self.lead_inbox / "owner.txt").exists() and transcript.exists():
                return transcript
            return None

        with (patch.object(watch, "utc_now", return_value=now),
              patch.object(watch, "collect_managers", return_value={}),
              patch.object(watch, "ROUTE_CONFIGS", {"antigravity": watch.ROUTE_CONFIGS["antigravity"], "claude": watch.ROUTE_CONFIGS["claude"]}),
              patch.object(watch, "collect_first_mate", return_value={"on_duty": on_duty, "issues": {}}),
              patch.object(watch, "claude_transcript", side_effect=fake_transcript),
              patch.object(watch, "post_escalations")):
            tick_compat(self.path)
        return json.loads(self.path.read_text(encoding="utf-8"))

    def escalations(self):
        return [p.read_text(encoding="utf-8") for p in sorted(self.escalate.glob("first_mate-*.md"))]

    def test_antigravity_lead_delivery_logs_sidecar_waiter_status(self):
        (self.lead_inbox / "session.txt").write_text(self.LEAD_AGY, encoding="utf-8")
        (self.lead_inbox / "antigravity-session.txt").write_text(self.LEAD_AGY, encoding="utf-8")
        (self.agy_inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
        base = {"on_duty": self.LEAD_AGY, "issues": {"1336": {"comments": {}, "last_comment_at": "", "running_session": None}}}
        tick_compat(self.path, snapshot_lead=lambda: base)
        updated = {"on_duty": self.LEAD_AGY, "issues": {"1336": {
            "comments": {"1": ["2026-11-25T14:00:00Z", False, None, True]},
            "last_comment_at": "2026-11-25T14:00:00Z", "running_session": None}}}
        with self.assertLogs(level="INFO") as logs:
            tick_compat(self.path, snapshot_lead=lambda: updated)
        self.assertTrue(any("WRITTEN [first_mate]" in line and "waiter=alive" in line for line in logs.output), logs.output)
        with self.assertLogs(level="INFO") as logs:
            tick_compat(self.path, snapshot_lead=lambda: updated)
        self.assertTrue(any("WAITING [first_mate]" in line and "waiter=alive" in line for line in logs.output), logs.output)
        (self.agy_inbox / "waiter.pid").unlink()
        with self.assertLogs(level="INFO") as logs:
            tick_compat(self.path, snapshot_lead=lambda: updated)
        self.assertTrue(any("WAITING [first_mate]" in line and "waiter=DOWN" in line for line in logs.output), logs.output)
        # When antigravity-session.txt is cleared (Claude on duty), lead\waiter.pid is used even if sidecar is alive.
        (self.agy_inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
        (self.lead_inbox / "antigravity-session.txt").write_text("", encoding="utf-8")
        with self.assertLogs(level="INFO") as logs:
            tick_compat(self.path, snapshot_lead=lambda: updated)
        self.assertTrue(any("WAITING [first_mate]" in line and "waiter=DOWN" in line for line in logs.output), logs.output)

    def test_antigravity_lead_skips_claude_watchdog_on_noreply_and_idle(self):
        self.setup_lead(self.LEAD_AGY, agy_marker=self.LEAD_AGY, state_extra={
            "last_delivery": {"batch": "b1", "receipt": "waiter:notice-b1.txt",
                              "at": "2026-11-25T14:00:05Z", "written_at": "2026-11-25T14:00:00Z"},
        })
        (self.lead_inbox / "owner.txt").write_text("old-claude-owner", encoding="utf-8")
        for now in ("2026-11-25T14:06:00Z", "2026-11-25T14:15:00Z", "2026-11-25T14:46:00Z"):
            state = self.live_tick(now, self.LEAD_AGY, transcript_reply="2026-11-25T13:50:00Z")
            self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())
            self.assertNotIn("wake", state["first_mate"])
            self.assertNotIn("waiter_down_since", state["first_mate"])
            self.assertEqual(self.escalations(), [])

    def test_antigravity_lead_backlog_escalates_once_and_clears_on_recovery(self):
        self.setup_lead(self.LEAD_AGY, agy_marker=self.LEAD_AGY)
        (self.agy_inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
        stuck = self.notice("a", at="2026-11-25T14:00:00Z")
        self.live_tick("2026-11-25T14:09:59Z", self.LEAD_AGY)
        self.assertEqual(self.escalations(), [])
        self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())
        state = self.live_tick("2026-11-25T14:10:00Z", self.LEAD_AGY)
        [body] = self.escalations()
        self.assertIn(f"本机 Antigravity 大副会话（`{self.LEAD_AGY}`）", body)
        self.assertIn("积压：notice-a.txt（#1336，11-25 22:00 写出）已 10 分钟没有被 sidecar 移走，sidecar 在运行", body)
        self.assertIn("relay_escalated", state["first_mate"])
        self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())
        self.live_tick("2026-11-25T15:00:00Z", self.LEAD_AGY)
        self.assertEqual(len(self.escalations()), 1)
        stuck.replace(self.lead_inbox / "delivered" / stuck.name)
        with self.assertLogs(level="INFO") as logs:
            state = self.live_tick("2026-11-25T15:01:00Z", self.LEAD_AGY)
        self.assertTrue(any("ESCALATE_CLEAR [first_mate]" in line for line in logs.output), logs.output)
        self.assertNotIn("relay_escalated", state["first_mate"])
        self.notice("b", at="2026-11-25T15:02:00Z")
        self.live_tick("2026-11-25T15:12:00Z", self.LEAD_AGY)
        self.assertEqual(len(self.escalations()), 2)

    def test_antigravity_lead_failed_notice_escalates_once_and_clears_on_later_delivery(self):
        self.setup_lead(self.LEAD_AGY, agy_marker=self.LEAD_AGY)
        self.notice("old", "failed", at="2026-11-25T13:00:00Z")
        self.notice("ok", "delivered", at="2026-11-25T13:30:00Z")
        self.live_tick("2026-11-25T14:00:00Z", self.LEAD_AGY)
        self.assertEqual(self.escalations(), [])
        self.notice("bad", "failed", at="2026-11-25T14:05:00Z")
        (self.lead_inbox / "sidecar.log").write_text(
            "2026-11-25T14:05:00.000Z FAILED notice-bad.txt attempt 3/3: send-message exit 1: refused\n",
            encoding="utf-8",
        )
        state = self.live_tick("2026-11-25T14:06:00Z", self.LEAD_AGY)
        [body] = self.escalations()
        self.assertIn("转送失败：notice-bad.txt（#1336，11-25 22:05 写出）已进 `failed\\`；最后一次原因：attempt 3/3: send-message exit 1: refused", body)
        self.assertIn("relay_escalated", state["first_mate"])
        self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())
        self.notice("bad2", "failed", at="2026-11-25T14:20:00Z")
        self.live_tick("2026-11-25T14:21:00Z", self.LEAD_AGY)
        self.assertEqual(len(self.escalations()), 1)
        self.notice("later", "delivered", at="2026-11-25T14:30:00Z")
        with self.assertLogs(level="INFO") as logs:
            state = self.live_tick("2026-11-25T14:31:00Z", self.LEAD_AGY)
        self.assertTrue(any("ESCALATE_CLEAR [first_mate]" in line for line in logs.output), logs.output)
        self.assertNotIn("relay_escalated", state["first_mate"])

    def test_claude_lead_keeps_claude_watchdog_when_antigravity_marker_empty_or_mismatched(self):
        for marker in (None, "", "   ", self.LEAD_AGY):
            with self.subTest(marker=marker):
                (self.lead_inbox / watch.WAKE_FLAG).unlink(missing_ok=True)
                self.setup_lead(self.LEAD_CLAUDE, agy_marker=marker, state_extra={
                    "last_delivery": {"batch": "b1", "receipt": "waiter:notice-b1.txt",
                                      "at": "2026-11-25T14:00:05Z", "written_at": "2026-11-25T14:00:00Z"},
                })
                (self.lead_inbox / "owner.txt").write_text("claude-owner", encoding="utf-8")
                state = self.live_tick("2026-11-25T14:06:00Z", self.LEAD_CLAUDE,
                                       transcript_reply="2026-11-25T13:50:00Z")
                flag = self.lead_inbox / watch.WAKE_FLAG
                self.assertTrue(flag.exists())
                self.assertIn("noreply:b1", flag.read_text(encoding="utf-8"))
                self.assertNotIn("relay_escalated", state["first_mate"])

                # Idle >10m without waiter.pid still triggers waiter-down flag for Claude lead
                flag.unlink()
                self.setup_lead(self.LEAD_CLAUDE, agy_marker=marker)
                self.live_tick("2026-11-25T14:00:00Z", self.LEAD_CLAUDE)
                self.assertFalse(flag.exists())
                self.live_tick("2026-11-25T14:10:00Z", self.LEAD_CLAUDE)
                self.assertTrue(flag.exists())
                self.assertIn("down:", flag.read_text(encoding="utf-8"))

    def test_antigravity_lead_marker_read_error_logs_and_skips_watchdog(self):
        self.setup_lead(self.LEAD_AGY, agy_marker=self.LEAD_AGY)
        with (patch.object(watch, "first_mate_antigravity", side_effect=PermissionError("locked")),
              self.assertLogs(level="ERROR") as logs):
            state = self.live_tick("2026-11-25T14:15:00Z", self.LEAD_AGY)
        self.assertTrue(any("WAKE_FLAG_FAILED [first_mate]" in line for line in logs.output), logs.output)
        self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())
        self.assertNotIn("waiter_down_since", state["first_mate"])
        self.assertNotIn("wake", state["first_mate"])


class CodexLeadWatchTest(unittest.TestCase):
    """#1337: when lead\\codex-session.txt matches the on-duty lead, watch.py skips claude_watchdog(target='lead')
    (no false wake-needed.txt or #1339 escalation); Antigravity and Claude watchdog paths stay unchanged otherwise."""

    LEAD_CODEX = "77777777-7777-7777-7777-777777777777"
    LEAD_AGY = "66666666-6666-6666-6666-666666666666"
    LEAD_CLAUDE = "local_claude-lead-1"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        watch.configure(make_config(self.root))
        self.path = self.root / "state.json"
        self.lead_inbox = self.root / "first-mate"
        self.agy_inbox = self.root / "antigravity"
        self.claude_inbox = self.root / "claude"
        self.escalate = self.root / "escalate"
        for d in (self.lead_inbox, self.agy_inbox, self.claude_inbox):
            (d / "delivered").mkdir(parents=True)
        (self.claude_inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
        self.enterContext(patch.object(watch, "FILE_WAITERS", ()))

    def setup_lead(self, session, codex_marker=None, agy_marker=None, state_extra=None):
        (self.lead_inbox / "session.txt").write_text(session, encoding="utf-8")
        for filename, value in (("codex-session.txt", codex_marker), ("antigravity-session.txt", agy_marker)):
            marker = self.lead_inbox / filename
            if value is None:
                marker.unlink(missing_ok=True)
            else:
                marker.write_text(value, encoding="utf-8")
        state = {"first_mate": {"baseline": {"on_duty": session, "issues": {}}, **(state_extra or {})}}
        watch.save(self.path, state)

    def live_tick(self, now, on_duty, transcript_reply=None):
        transcript = self.root / "stale-claude.jsonl"
        if transcript_reply is not None:
            row = {"type": "assistant", "madeBy": "model", "timestamp": transcript_reply}
            transcript.write_text(json.dumps(row) + "\n", encoding="utf-8")

        def fake_transcript(inbox=None):
            if inbox == self.lead_inbox and (self.lead_inbox / "owner.txt").exists() and transcript.exists():
                return transcript
            return None

        with (patch.object(watch, "utc_now", return_value=now),
              patch.object(watch, "collect_managers", return_value={}),
              patch.object(watch, "ROUTE_CONFIGS", {"antigravity": watch.ROUTE_CONFIGS["antigravity"], "claude": watch.ROUTE_CONFIGS["claude"]}),
              patch.object(watch, "collect_first_mate", return_value={"on_duty": on_duty, "issues": {}}),
              patch.object(watch, "claude_transcript", side_effect=fake_transcript),
              patch.object(watch, "post_escalations")):
            tick_compat(self.path)
        return json.loads(self.path.read_text(encoding="utf-8"))

    def escalations(self):
        return [p.read_text(encoding="utf-8") for p in sorted(self.escalate.glob("first_mate-*.md"))]

    def test_lead_codex_helper_reads_utf8_sig_strips_and_propagates_non_missing_oserror(self):
        (self.lead_inbox / "session.txt").write_text(self.LEAD_CODEX, encoding="utf-8")
        self.assertFalse(watch.first_mate_codex())
        self.assertFalse(watch.first_mate_codex(self.LEAD_CODEX))
        (self.lead_inbox / "codex-session.txt").write_text("", encoding="utf-8")
        self.assertFalse(watch.first_mate_codex(self.LEAD_CODEX))
        (self.lead_inbox / "codex-session.txt").write_text("   \n", encoding="utf-8")
        self.assertFalse(watch.first_mate_codex(self.LEAD_CODEX))
        (self.lead_inbox / "codex-session.txt").write_text("other-session", encoding="utf-8")
        self.assertFalse(watch.first_mate_codex(self.LEAD_CODEX))
        (self.lead_inbox / "codex-session.txt").write_bytes(f"\ufeff  {self.LEAD_CODEX}  \r\n".encode("utf-8"))
        self.assertTrue(watch.first_mate_codex())
        self.assertTrue(watch.first_mate_codex(self.LEAD_CODEX))
        self.assertFalse(watch.first_mate_codex("different-session"))
        self.assertFalse(watch.first_mate_codex(""))
        with patch.object(Path, "read_text", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                watch.first_mate_codex(self.LEAD_CODEX)

    def test_codex_lead_skips_claude_watchdog_on_noreply_and_idle(self):
        # 1) Stale waiter delivery (>5m noreply) + stale owner.txt + old Claude transcript: no flag, no escalation.
        self.setup_lead(self.LEAD_CODEX, codex_marker=f"\ufeff{self.LEAD_CODEX}\n", state_extra={
            "last_delivery": {"batch": "b1", "receipt": "waiter:notice-b1.txt",
                              "at": "2026-11-26T00:00:05Z", "written_at": "2026-11-26T00:00:00Z"},
        })
        (self.lead_inbox / "owner.txt").write_text("old-claude-owner", encoding="utf-8")
        for now in ("2026-11-26T00:06:00Z", "2026-11-26T00:46:00Z"):
            state = self.live_tick(now, self.LEAD_CODEX, transcript_reply="2026-11-25T23:50:00Z")
            self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())
            self.assertNotIn("wake", state["first_mate"])
            self.assertNotIn("waiter_down_since", state["first_mate"])
            self.assertEqual(self.escalations(), [])
        # 2) Pure idle (>10m and >70m) with no lead\waiter.pid and direct Codex delivery receipt: no flag, no escalation.
        self.setup_lead(self.LEAD_CODEX, codex_marker=f"\ufeff{self.LEAD_CODEX}\n", state_extra={
            "last_delivery": {"batch": "b2", "receipt": "11111111-2222-3333-4444-555555555555",
                              "at": "2026-11-26T00:00:05Z"},
        })
        for now in ("2026-11-26T00:00:00Z", "2026-11-26T00:15:00Z", "2026-11-26T00:46:00Z", "2026-11-26T01:20:00Z"):
            state = self.live_tick(now, self.LEAD_CODEX, transcript_reply="2026-11-25T23:50:00Z")
            self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())
            self.assertNotIn("wake", state["first_mate"])
            self.assertNotIn("waiter_down_since", state["first_mate"])
            self.assertEqual(self.escalations(), [])

    def test_antigravity_and_claude_watchdogs_unchanged_when_codex_marker_missing_empty_or_mismatched(self):
        for marker in (None, "", "   ", self.LEAD_CODEX):
            with self.subTest(role="claude", marker=marker):
                flag = self.lead_inbox / watch.WAKE_FLAG
                flag.unlink(missing_ok=True)
                self.setup_lead(self.LEAD_CLAUDE, codex_marker=marker, state_extra={
                    "last_delivery": {"batch": "b1", "receipt": "waiter:notice-b1.txt",
                                      "at": "2026-11-26T00:00:05Z", "written_at": "2026-11-26T00:00:00Z"},
                })
                (self.lead_inbox / "owner.txt").write_text("claude-owner", encoding="utf-8")
                self.live_tick("2026-11-26T00:06:00Z", self.LEAD_CLAUDE, transcript_reply="2026-11-25T23:50:00Z")
                self.assertTrue(flag.exists())
                self.assertIn("noreply:b1", flag.read_text(encoding="utf-8"))
                flag.unlink()
                self.setup_lead(self.LEAD_CLAUDE, codex_marker=marker)
                self.live_tick("2026-11-26T00:00:00Z", self.LEAD_CLAUDE)
                self.live_tick("2026-11-26T00:10:00Z", self.LEAD_CLAUDE)
                self.assertTrue(flag.exists())
                self.assertIn("down:", flag.read_text(encoding="utf-8"))

            with self.subTest(role="antigravity", marker=marker):
                (self.lead_inbox / watch.WAKE_FLAG).unlink(missing_ok=True)
                for p in list(self.escalate.glob("first_mate-*.md")) if self.escalate.exists() else []:
                    p.unlink()
                for p in list(self.lead_inbox.glob("notice-*.txt")):
                    p.unlink()
                self.setup_lead(self.LEAD_AGY, codex_marker=marker, agy_marker=self.LEAD_AGY)
                (self.agy_inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
                stuck = self.lead_inbox / "notice-a.txt"
                stuck.write_text("#1337  2026-11-26 08:00:00 新评论", encoding="utf-8")
                stamp = watch.datetime.fromisoformat("2026-11-26T00:00:00Z").timestamp()
                os.utime(stuck, (stamp, stamp))
                state = self.live_tick("2026-11-26T00:10:00Z", self.LEAD_AGY)
                self.assertEqual(len(self.escalations()), 1)
                self.assertIn("relay_escalated", state["first_mate"])
                self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())

    def test_codex_lead_marker_read_error_logs_and_skips_claude_watchdog(self):
        self.setup_lead(self.LEAD_CODEX, codex_marker=self.LEAD_CODEX)
        with (patch.object(watch, "first_mate_codex", side_effect=PermissionError("locked")),
              self.assertLogs(level="ERROR") as logs):
            state = self.live_tick("2026-11-26T00:15:00Z", self.LEAD_CODEX)
        self.assertTrue(any("WAKE_FLAG_FAILED [first_mate]" in line for line in logs.output), logs.output)
        self.assertFalse((self.lead_inbox / watch.WAKE_FLAG).exists())
        self.assertNotIn("waiter_down_since", state["first_mate"])
        self.assertNotIn("wake", state["first_mate"])
        self.assertEqual(self.escalations(), [])


class EscalationPostTest(unittest.TestCase):
    r"""#1326: watch.py posts escalate\*.md on #1339 itself (as the Mac watcher does, #1325 v3)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        watch.configure(make_config(root))
        self.escalate = root / "escalate"
        self.escalate.mkdir()
        self.posted = []

    def file(self, name, body="存活检查｜本机 test-host｜监听程序生成\n【存活检查 · 升级】x\n"):
        path = self.escalate / f"{name}.md"
        path.write_text(body, encoding="utf-8")
        return path

    def gh(self, *outcomes):
        """A fake gh: each call takes the next outcome (returncode, or an exception to raise)."""
        outcomes = list(outcomes)

        def run(args, timeout):
            self.posted.append(([str(a) for a in args], timeout, Path(args[-1]).read_text(encoding="utf-8")))
            outcome = outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return subprocess.CompletedProcess(args, outcome, b"https://github.com/x/1339#issuecomment-9\n",
                                               b"HTTP 502: bad gateway" if outcome else b"")
        return run

    def post(self, run, find=lambda body, since: None):
        with self.assertLogs(level="INFO") as logs:
            watch.post_escalations(find=find, run=run)
        return "\n".join(logs.output)

    def test_posts_file_as_is_on_1339_only_and_deletes_it(self):
        path = self.file("claude-a", "正文\r\n第二行\n")
        body = path.read_text(encoding="utf-8")
        log = self.post(self.gh(0))
        [(args, timeout, sent)] = self.posted
        self.assertEqual(args, [str(watch.GH), "issue", "comment", "1339", "--repo", "example/collab-repo",
                                "--body-file", str(path)])
        self.assertEqual(timeout, watch.POST_TIMEOUT)
        self.assertEqual(sent, body)
        self.assertFalse(path.exists())
        self.assertIn("ESCALATE_POSTED claude-a.md https://github.com/x/1339#issuecomment-9", log)

    def test_failed_post_keeps_file_and_next_run_retries(self):
        path = self.file("lead-a")
        log = self.post(self.gh(1))
        self.assertTrue(path.exists())
        self.assertIn("ESCALATE_POST_FAILED lead-a.md gh exit 1", log)
        self.post(self.gh(0))
        self.assertFalse(path.exists())
        self.assertEqual(len(self.posted), 2)

    def test_timeout_is_a_failure_and_stops_this_run(self):
        first, second = self.file("a"), self.file("b")
        log = self.post(self.gh(subprocess.TimeoutExpired("gh", watch.POST_TIMEOUT)))
        self.assertTrue(first.exists() and second.exists())
        self.assertEqual(len(self.posted), 1)
        self.assertIn("ESCALATE_POST_FAILED a.md TimeoutExpired", log)

    def test_rejected_file_does_not_block_the_next(self):
        first, second = self.file("a"), self.file("b")
        self.post(self.gh(1, 0))
        self.assertTrue(first.exists())
        self.assertFalse(second.exists())

    def test_body_already_on_1339_is_not_posted_again(self):
        path = self.file("engineer-1")
        seen = []
        log = self.post(self.gh(), find=lambda body, since: seen.append((body, since)) or "https://github.com/c/1")
        self.assertEqual(self.posted, [])
        self.assertFalse(path.exists())
        self.assertIn("ESCALATE_POSTED engineer-1.md https://github.com/c/1 (already on #1339)", log)
        self.assertRegex(seen[0][1], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_1339_read_failure_posts_nothing(self):
        path = self.file("a")

        def broken(body, since):
            raise RuntimeError("gh exit 1: EOF")
        log = self.post(self.gh(), find=broken)
        self.assertEqual(self.posted, [])
        self.assertTrue(path.exists())
        self.assertIn("ESCALATE_POST_FAILED a.md check RuntimeError", log)

    def test_no_files_or_no_folder_touches_nothing(self):
        def never(*_):
            raise AssertionError("must not be called")
        watch.post_escalations(find=never, run=never)
        self.escalate.rmdir()
        watch.post_escalations(find=never, run=never)
        (self.escalate.parent / "x.tmp").write_text("x", encoding="utf-8")
        watch.post_escalations(find=never, run=never)

    def test_posted_escalation_reads_1339_since_and_matches_exact_body(self):
        asked = []

        def pages(endpoint):
            asked.append(endpoint)
            return [{"body": "别的", "html_url": "u0"}, {"body": "正文\n第二行", "html_url": "u1"}]
        self.assertEqual(watch.posted_escalation("正文\r\n第二行\r\n", "2026-11-24T10:00:00Z", pages=pages), "u1")
        self.assertIsNone(watch.posted_escalation("正文", "2026-11-24T10:00:00Z", pages=pages))
        self.assertEqual(asked[0], f"{watch.REPO}/issues/1339/comments?since=2026-11-24T10:00:00Z&per_page=100")

    def test_live_run_posts_even_when_github_reads_fail(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        watch.configure(make_config(Path(temp.name)))
        boom = RuntimeError("gh exit 1: EOF")
        for name in ("collect_managers", "collect_first_mate"):
            self.enterContext(patch.object(watch, name, side_effect=boom))
        self.enterContext(patch.object(watch, "claude_watchdog"))
        self.enterContext(patch.object(watch, "file_waiter_watchdog"))
        self.enterContext(patch.object(watch, "first_mate_registered", return_value=None))
        self.enterContext(patch.object(watch, "antigravity_watch"))
        with patch.object(watch, "post_escalations") as post, self.assertLogs(level="INFO"):
            with self.assertRaises(RuntimeError):
                tick_compat(Path(temp.name) / "state.json")
        post.assert_called_once_with()


class DesktopCodexResumeDeliveryTest(unittest.TestCase):
    """#1338 v3: both Codex 组长 and on-duty Codex lead share desktop codex.exe queue --resume (no --remote);
    missing desktop CLI raises a clear error and enters existing HOLD handling without fallback."""

    def test_resolve_desktop_codex_finds_appx_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "OpenAI.Codex_pkg"
            exe = pkg / "app" / "resources" / "codex.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"")
            completed = subprocess.CompletedProcess([], 0, stdout=f"\n  {pkg}  \n", stderr="")
            with patch.object(watch.subprocess, "run", return_value=completed) as run:
                resolved = watch.resolve_desktop_codex(os_name="nt")
            self.assertEqual(resolved, exe)
            self.assertEqual(run.call_args.kwargs.get("stdin"), subprocess.DEVNULL)
            self.assertEqual(run.call_args.kwargs.get("errors"), "replace")

    def test_resolve_desktop_codex_raises_clear_error_when_missing_or_lookup_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_pkg = Path(tmp) / "OpenAI.Codex_empty"
            empty_pkg.mkdir()
            for effect in (
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
                subprocess.CompletedProcess([], 0, stdout=f"{empty_pkg}\n", stderr=""),
                subprocess.CompletedProcess([], 1, stdout="", stderr="Appx unavailable"),
                subprocess.TimeoutExpired("powershell.exe", 15),
                OSError("powershell missing"),
            ):
                with patch.object(watch.subprocess, "run", side_effect=[effect]):
                    with self.assertRaisesRegex(RuntimeError, r"desktop codex\.exe"):
                        watch.resolve_desktop_codex(os_name="nt")
        with self.assertRaisesRegex(RuntimeError, r"desktop codex\.exe"):
            watch.resolve_desktop_codex(os_name="posix", platform="linux")

    def test_manager_and_lead_routes_share_enqueue_thread_with_resume_and_no_remote(self):
        desktop = Path(r"C:\Program Files\WindowsApps\OpenAI.Codex\app\resources\codex.exe")
        result = Mock(returncode=0, stdout=b"Queued message 88888888-8888-8888-8888-888888888888 for thread x.\n", stderr=b"")
        with (patch.object(watch, "resolve_desktop_codex", return_value=desktop),
              patch.object(watch, "run_command", return_value=result) as run):
            watch.configure(make_config(Path(tempfile.gettempdir()) / "collab-test-codex"))
            receipt = watch.deliver_route("codex", "mgr-notice")
        self.assertEqual(receipt, "88888888-8888-8888-8888-888888888888")
        run.assert_called_once_with([desktop, "queue", "--resume", "--thread", watch.ROUTE_CONFIGS["codex"]["session_id"], "--message", "mgr-notice"], 35)
        self.assertNotIn("--remote", run.call_args.args[0])

        with tempfile.TemporaryDirectory() as tmp:
            lead_inbox = Path(tmp) / "first-mate"
            lead_inbox.mkdir()
            lead_id = "77777777-7777-7777-7777-777777777777"
            (lead_inbox / "session.txt").write_text(lead_id, encoding="utf-8")
            (lead_inbox / "codex-session.txt").write_text(lead_id, encoding="utf-8")
            with (patch.object(watch, "FIRST_MATE_INBOX", lead_inbox),
                  patch.object(watch, "resolve_desktop_codex", return_value=desktop),
                  patch.object(watch, "run_command", return_value=result) as run):
                receipt = watch.deliver_first_mate("lead-notice", lead_id)
            self.assertEqual(receipt, "88888888-8888-8888-8888-888888888888")
            run.assert_called_once_with([desktop, "queue", "--resume", "--thread", lead_id, "--message", "lead-notice"], 35)
            self.assertNotIn("--remote", run.call_args.args[0])

    def test_queue_resume_warning(self):
        tid = "11111111-1111-1111-1111-111111111111"
        receipt = "88888888-8888-8888-8888-888888888888"
        queued = f"Queued message {receipt} for thread {tid}.\n".encode()
        warning = f"Warning: message was queued, but could not resume thread {tid}: private detail\n".encode()
        self.enterContext(patch.object(watch, "PROJECT_NAME", "sample"))
        self.enterContext(patch.object(watch, "resolve_desktop_codex", return_value="codex.exe"))
        for stdout, stderr, code in (
            (queued, warning, 0),
            (warning + queued, warning, 0),
            (queued + b"WARNING: failed to resume thread\n", b"", 0),
            (queued, b"warning: unable to resume thread\n", 0),
            (queued, b"Warning: resume thread failed\n", 0),
            (queued, warning, 1),
            (b"", warning, 0),
        ):
            result = Mock(returncode=code, stdout=stdout, stderr=stderr)
            with (self.subTest(stdout=stdout, stderr=stderr, code=code),
                  patch.object(watch, "run_command", return_value=result) as run,
                  self.assertLogs(level="WARNING") as logs):
                if code or not stdout:
                    with self.assertRaisesRegex(RuntimeError, f"queue exit {code}") as raised:
                        watch.enqueue_thread("private message", tid)
                    self.assertNotIn("private", str(raised.exception))
                else:
                    self.assertEqual(watch.enqueue_thread("private message", tid), receipt)
                run.assert_called_once()
                self.assertEqual([r.getMessage() for r in logs.records], [
                    f"CODEX_RESUME_FAILED [sample/{tid}] receipt={receipt if stdout else '-'} reason=resume_failed"
                ])

        unrelated = b"Warning: unrelated error\nfailed to resume thread\nWarning: resume succeeded, telemetry failed\n"
        with (patch.object(watch, "run_command", return_value=Mock(returncode=0, stdout=queued, stderr=unrelated)),
              self.assertNoLogs(level="WARNING")):
            self.assertEqual(watch.enqueue_thread("private message", tid), receipt)

    def test_missing_desktop_codex_holds_batch_without_fallback_or_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            watch.configure(make_config(Path(tmp)))
            state_path = Path(tmp) / "state.json"
            tick_compat(state_path, snapshot=lambda: msnap(triggers=()))
            with (patch.object(watch, "resolve_desktop_codex", side_effect=RuntimeError("desktop codex.exe not found")),
                  patch.object(watch, "run_command") as run,
                  self.assertLogs(level="ERROR") as logs):
                with self.assertRaisesRegex(RuntimeError, r"desktop codex\.exe not found"):
                    tick_compat(state_path, snapshot=lambda: msnap(triggers=("unbound:v1",)))
            run.assert_not_called()
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertIn("pending", saved["codex"])
            self.assertTrue(any("HOLD [codex] batch=" in line and "desktop codex.exe not found" in line for line in logs.output),
                            logs.output)

    def test_post_launch_failure_or_missing_receipt_raises_without_retry(self):
        desktop = Path(r"C:\Program Files\WindowsApps\OpenAI.Codex\app\resources\codex.exe")
        for outcome, pattern in (
            (Mock(returncode=1, stdout=b"", stderr=b"daemon error"), "queue exit 1"),
            (Mock(returncode=0, stdout=b"ok without uuid", stderr=b""), "queue exit 0"),
        ):
            with (patch.object(watch, "resolve_desktop_codex", return_value=desktop),
                  patch.object(watch, "run_command", return_value=outcome) as run):
                with self.assertRaisesRegex(RuntimeError, pattern):
                    watch.enqueue_thread("msg", "tid-1")
            self.assertEqual(run.call_count, 1)
        with (patch.object(watch, "resolve_desktop_codex", return_value=desktop),
              patch.object(watch, "run_command", side_effect=subprocess.TimeoutExpired("codex", 35)) as run):
            with self.assertRaises(subprocess.TimeoutExpired):
                watch.enqueue_thread("msg", "tid-timeout")
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
