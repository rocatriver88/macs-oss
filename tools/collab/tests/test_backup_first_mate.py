"""Tests for #1357 / #1358 v4: 3-row backup roster, active handover R7 on-duty notice, and wait-script identity checks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

COLLAB_DIR = Path(__file__).resolve().parents[1]
if str(COLLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLLAB_DIR))

import watch  # noqa: E402


CLAUDE_PRIMARY = "local_11111111-1111-1111-1111-111111111111"
AGY_BACKUP = "00000000-0000-0000-0000-0000000000a1"
CODEX_BACKUP = "00000000-0000-0000-0000-0000000000c2"
DISPATCHER_AGY = "00000000-0000-0000-0000-0000000000d1"
DISPATCHER_CODEX = "00000000-0000-0000-0000-0000000000d2"
DISPATCHER_CLAUDE = "local_22222222-2222-2222-2222-222222222222"
CODEX_RECEIPT = "44444444-4444-4444-4444-444444444444"

CYCLIC_BACKUPS = [
    (1, "example-win-claude", CLAUDE_PRIMARY, "claude_waiter"),
    (2, "example-win-antigravity", AGY_BACKUP, "antigravity_relay"),
    (3, "example-win-codex", CODEX_BACKUP, "codex_queue"),
]


def make_config(root: Path, *, extra_first_mate: dict | None = None) -> dict:
    fm_cfg: dict = {"enabled": True}
    if extra_first_mate:
        fm_cfg.update(extra_first_mate)
    return {
        "repository": "example/macs-test",
        "duty_issue": 1339,
        "managed_label": "新轨",
        "data_dir": str(root),
        "host_name": "test-host",
        "first_mate": fm_cfg,
        "routes": {
            "antigravity": {
                "enabled": True,
                "endpoint": "example-win-antigravity",
                "delivery": "antigravity_relay",
                "session_id": DISPATCHER_AGY,
            },
            "codex": {
                "enabled": True,
                "endpoint": "example-win-codex",
                "delivery": "codex_queue",
                "session_id": DISPATCHER_CODEX,
            },
            "claude": {
                "enabled": True,
                "endpoint": "example-win-claude",
                "delivery": "claude_waiter",
            },
        },
    }


def duty_body(on_duty: str = CLAUDE_PRIMARY, software: str = "Claude 桌面应用", backups=CYCLIC_BACKUPS) -> str:
    lines = [
        "## 当前在岗大副",
        "| 会话 ID | 软件 | 电脑 | 上岗时间 |",
        "|---|---|---|---|",
        f"| `{on_duty}` | {software} | example-win | 2026-11-29 |",
    ]
    if backups is not None:
        lines.extend([
            "",
            "## 备用大副",
            "| 顺位 | 执行端 | 会话 ID | 投递方式 | 说明 |",
            "|---|---|---|---|---|",
        ])
        for rank, endpoint, sid, delivery in backups:
            lines.append(f"| {rank} | `{endpoint}` | `{sid}` | `{delivery}` | 顺位 {rank} |")
    lines.extend(["", "## 在用执行端", "| 执行端 | 状态 |", "|---|---|"])
    return "\n".join(lines) + "\n"


class BackupFirstMateRosterParseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        watch.configure(make_config(self.root))

    def tearDown(self):
        self.tmp.cleanup()

    def test_configure_rejects_removed_failover_minutes_key(self):
        """v4 scope: auto-failover is removed so first_mate.failover_minutes is rejected as unknown."""
        with self.assertRaises(ValueError):
            watch.configure(make_config(self.root, extra_first_mate={"failover_minutes": 60}))

    def test_backup_first_mates_requires_full_ordered_roster(self):
        """R1 / A-4 / Q-1: absent table returns []; present table must list Claude > Antigravity > Codex."""
        self.assertEqual(watch.backup_first_mates(duty_body(backups=None)), [])

        # Two-row table missing Claude must be rejected
        two_row = duty_body(
            backups=[
                (1, "example-win-antigravity", AGY_BACKUP, "antigravity_relay"),
                (2, "example-win-codex", CODEX_BACKUP, "codex_queue"),
            ]
        )
        with self.assertRaises(ValueError):
            watch.backup_first_mates(two_row)

        # Wrong order (Antigravity before Claude) must be rejected
        wrong_order = duty_body(
            backups=[
                (1, "example-win-antigravity", AGY_BACKUP, "antigravity_relay"),
                (2, "example-win-claude", CLAUDE_PRIMARY, "claude_waiter"),
                (3, "example-win-codex", CODEX_BACKUP, "codex_queue"),
            ]
        )
        with self.assertRaises(ValueError):
            watch.backup_first_mates(wrong_order)

        # Table with placeholder for one of the three roles must be rejected
        incomplete = duty_body(
            backups=[
                (1, "example-win-claude", CLAUDE_PRIMARY, "claude_waiter"),
                (2, "example-win-antigravity", AGY_BACKUP, "antigravity_relay"),
                (3, "example-win-codex", "<pending-uuid>", "codex_queue"),
            ]
        )
        with self.assertRaises(ValueError):
            watch.backup_first_mates(incomplete)

        # Empty ## 备用大副 heading at EOF (with or without trailing newline) must be rejected
        eof_heading = duty_body(backups=None).rstrip() + "\n\n## 备用大副"
        with self.assertRaises(ValueError):
            watch.backup_first_mates(eof_heading)
        with self.assertRaises(ValueError):
            watch.backup_first_mates(eof_heading + "   \n")

        # Full 3-row roster parses sorted by rank into Claude > Antigravity > Codex
        full = watch.backup_first_mates(
            duty_body(
                backups=[
                    (3, "example-win-codex", CODEX_BACKUP, "codex_queue"),
                    (1, "example-win-claude", CLAUDE_PRIMARY, "claude_waiter"),
                    (2, "example-win-antigravity", AGY_BACKUP, "antigravity_relay"),
                ]
            )
        )
        self.assertEqual(
            [e["endpoint"] for e in full],
            ["example-win-claude", "example-win-antigravity", "example-win-codex"],
        )


class ActiveHandoverAndRoutingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        watch.configure(make_config(self.root))
        self.path = self.root / "state.json"
        self.inbox = self.root / "first-mate"
        self.inbox.mkdir(parents=True, exist_ok=True)
        (self.inbox / "session.txt").write_text(CLAUDE_PRIMARY, encoding="utf-8")
        self.duty = duty_body(CLAUDE_PRIMARY, backups=CYCLIC_BACKUPS)
        self.issues_list = [
            {
                "number": 1367,
                "state": "open",
                "labels": [{"name": "新轨"}],
                "body": "",
                "comments": 0,
                "updated_at": "2026-11-29T00:00:00Z",
            }
        ]
        self.comments: dict[int, list[dict]] = {1339: [], 1367: []}
        self._next_cid = 5000

    def tearDown(self):
        self.tmp.cleanup()

    def add_comment(self, issue_num: int, body: str, ts: str):
        self._next_cid += 1
        self.comments.setdefault(issue_num, []).append(
            {"id": self._next_cid, "body": body, "created_at": ts, "updated_at": ts}
        )
        for item in self.issues_list:
            if item["number"] == issue_num:
                item["comments"] = len(self.comments[issue_num])
                item["updated_at"] = ts

    def get_issue(self, number: str):
        if str(number) == "1339":
            return {"number": 1339, "body": self.duty}
        raise KeyError(number)

    def pages(self, url: str):
        if "/issues?state=open" in url:
            return list(self.issues_list)
        for num, items in self.comments.items():
            if f"/issues/{num}/comments" in url:
                return list(items)
        return []

    def collect(self):
        return watch.collect_first_mate(pages=self.pages, get_issue=self.get_issue)

    def run_tick(self, now: str, *, waiter_alive: bool = True, codex_mock=None):
        with (
            patch.object(watch, "utc_now", return_value=now),
            patch.object(watch, "claude_waiter_alive", return_value=waiter_alive),
            patch.object(watch, "enqueue_thread", side_effect=codex_mock or (lambda m, t: CODEX_RECEIPT)),
        ):
            watch.tick(self.path, snapshot_first_mate=self.collect)

    def fm_state(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8")).get("first_mate") or {}

    def notices(self) -> list[Path]:
        return sorted(self.inbox.glob("notice-*.txt"))

    def take_notices(self) -> list[str]:
        (self.inbox / "delivered").mkdir(parents=True, exist_ok=True)
        texts = []
        for notice in self.notices():
            target = self.inbox / "delivered" / notice.name
            notice.replace(target)
            texts.append(target.read_text(encoding="utf-8"))
        return texts

    def test_delivery_follows_duty_table_switch_and_handback(self):
        """A2-1: changing #1339 on-duty updates on-duty.txt and routing; handback restores Claude."""
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=True)
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{CLAUDE_PRIMARY}\nexample-win-claude\n",
        )

        # Switch #1339 to Antigravity backup
        self.duty = duty_body(AGY_BACKUP, software="Antigravity", backups=CYCLIC_BACKUPS)
        self.add_comment(1367, "切到 AGY 后的新评论", "2026-11-29T01:05:00Z")
        self.run_tick("2026-11-29T01:05:00Z", waiter_alive=True)
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{AGY_BACKUP}\nexample-win-antigravity\n",
        )
        self.assertEqual(
            (self.inbox / "antigravity-session.txt").read_text(encoding="utf-8").strip(),
            AGY_BACKUP,
        )
        self.assertEqual(len(self.notices()), 1)
        self.take_notices()
        self.run_tick("2026-11-29T01:08:00Z", waiter_alive=True)

        # Switch #1339 to Codex backup
        self.duty = duty_body(CODEX_BACKUP, software="Codex", backups=CYCLIC_BACKUPS)
        self.add_comment(1367, "切到 Codex 后的新评论", "2026-11-29T01:10:00Z")
        codex_calls = []

        def fake_codex(msg, tid):
            codex_calls.append((tid, msg))
            return CODEX_RECEIPT

        self.run_tick("2026-11-29T01:10:00Z", waiter_alive=True, codex_mock=fake_codex)
        self.assertEqual(len(codex_calls), 1)
        self.assertEqual(codex_calls[0][0], CODEX_BACKUP)
        self.assertFalse((self.inbox / "antigravity-session.txt").exists())
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{CODEX_BACKUP}\nexample-win-codex\n",
        )

        # Hand back #1339 to original Claude
        self.duty = duty_body(CLAUDE_PRIMARY, software="Claude 桌面应用", backups=CYCLIC_BACKUPS)
        self.add_comment(1367, "交回 Claude 后的新评论", "2026-11-29T01:15:00Z")
        self.run_tick("2026-11-29T01:15:00Z", waiter_alive=True, codex_mock=fake_codex)
        self.assertEqual(len(codex_calls), 1)
        self.assertFalse((self.inbox / "antigravity-session.txt").exists())
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{CLAUDE_PRIMARY}\nexample-win-claude\n",
        )
        self.assertEqual(len(self.notices()), 1)

    def test_original_first_mate_recovery_does_not_reclaim_duty(self):
        """A2-2: once #1339 switches to a backup, original Claude recovering alive does not reclaim duty."""
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=False)
        self.duty = duty_body(AGY_BACKUP, software="Antigravity", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:05:00Z", waiter_alive=False)
        self.take_notices()

        # Original Claude's session.txt and waiter process come back alive -> routing MUST stay on AGY_BACKUP
        (self.inbox / "session.txt").write_text(CLAUDE_PRIMARY, encoding="utf-8")
        self.add_comment(1367, "原大副恢复后的新评论", "2026-11-29T01:10:00Z")
        self.run_tick("2026-11-29T01:10:00Z", waiter_alive=True)
        self.assertEqual(
            (self.inbox / "antigravity-session.txt").read_text(encoding="utf-8").strip(),
            AGY_BACKUP,
        )
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{AGY_BACKUP}\nexample-win-antigravity\n",
        )
        self.assertEqual(len(self.notices()), 1)
        self.assertIn(f"收件大副：{AGY_BACKUP}", self.notices()[0].read_text(encoding="utf-8"))

    def test_corrupt_on_duty_file_is_rebuilt_atomically_without_aborting_tick(self):
        """A-7: invalid UTF-8 bytes in on-duty.txt must not crash watcher; file is atomically repaired."""
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=True)
        (self.inbox / watch.ON_DUTY_FILE).write_bytes(b"\xff\xfe\x00broken")
        self.add_comment(1367, "损坏后的新评论", "2026-11-29T01:03:00Z")
        self.run_tick("2026-11-29T01:03:00Z", waiter_alive=True)
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{CLAUDE_PRIMARY}\nexample-win-claude\n",
        )
        self.assertEqual(len(self.notices()), 1)

    def test_handover_sends_on_duty_notice_once_per_switch(self):
        """A6 (R7): changing #1339 on-duty delivers one on-duty notice to the new first mate and never repeats."""
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=True)
        self.assertEqual(self.notices(), [], "cold baseline must not emit on-duty notice")

        # 1) Active handover Claude -> Codex
        self.duty = duty_body(CODEX_BACKUP, software="Codex", backups=CYCLIC_BACKUPS)
        (self.inbox / "session.txt").unlink()
        codex_calls = []

        def fake_codex(msg, tid):
            codex_calls.append((tid, msg))
            return CODEX_RECEIPT

        self.run_tick("2026-11-29T01:05:00Z", waiter_alive=False, codex_mock=fake_codex)
        self.assertEqual(len(codex_calls), 1)
        self.assertEqual(codex_calls[0][0], CODEX_BACKUP)
        self.assertIn("你已在岗，先读 #1339 最新的交接记录再处理", codex_calls[0][1])

        self.run_tick("2026-11-29T01:08:00Z", waiter_alive=False, codex_mock=fake_codex)
        self.assertEqual(len(codex_calls), 1)

        # 2) Handover Codex -> Antigravity
        self.duty = duty_body(AGY_BACKUP, software="Antigravity", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:15:00Z", waiter_alive=False, codex_mock=fake_codex)
        self.assertEqual(len(codex_calls), 1)
        self.assertEqual(
            (self.inbox / "antigravity-session.txt").read_text(encoding="utf-8").strip(),
            AGY_BACKUP,
        )
        [agy_text] = self.take_notices()
        self.assertIn("你已在岗，先读 #1339 最新的交接记录再处理", agy_text)

        self.run_tick("2026-11-29T01:18:00Z", waiter_alive=False, codex_mock=fake_codex)
        self.assertEqual(self.notices(), [])
        self.run_tick("2026-11-29T01:21:00Z", waiter_alive=False, codex_mock=fake_codex)
        self.assertEqual(self.notices(), [])

        # 3) Circular handback Antigravity -> Claude
        self.duty = duty_body(CLAUDE_PRIMARY, software="Claude 桌面应用", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:30:00Z", waiter_alive=False, codex_mock=fake_codex)
        self.assertFalse((self.inbox / "antigravity-session.txt").exists())
        self.assertEqual(
            (self.inbox / "session.txt").read_text(encoding="utf-8").strip(),
            CLAUDE_PRIMARY,
        )
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{CLAUDE_PRIMARY}\nexample-win-claude\n",
        )
        [claude_text] = self.take_notices()
        self.assertIn("你已在岗，先读 #1339 最新的交接记录再处理", claude_text)

        self.run_tick("2026-11-29T01:33:00Z", waiter_alive=True, codex_mock=fake_codex)
        self.assertEqual(self.notices(), [])
        self.run_tick("2026-11-29T01:36:00Z", waiter_alive=True, codex_mock=fake_codex)
        self.assertEqual(self.notices(), [])

    def test_handback_after_untaken_handover_still_delivers_on_duty_notice(self):
        """A-2 (v4): Claude -> AGY -> Claude before AGY takes its notice MUST still notify Claude on handback."""
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=True)

        # Handover Claude -> Antigravity; AGY never takes its notice
        self.duty = duty_body(AGY_BACKUP, software="Antigravity", backups=CYCLIC_BACKUPS)
        self.add_comment(1367, "交班期间的业务评论", "2026-11-29T01:05:00Z")
        self.run_tick("2026-11-29T01:05:00Z", waiter_alive=False)
        self.assertEqual(len(self.notices()), 1)
        stale_agy_notice = self.notices()[0].name

        # Hand back Antigravity -> Claude BEFORE AGY takes the notice
        self.duty = duty_body(CLAUDE_PRIMARY, software="Claude 桌面应用", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:08:00Z", waiter_alive=False)
        self.assertFalse((self.inbox / "antigravity-session.txt").exists())
        self.assertEqual(len(self.notices()), 1)
        self.assertNotEqual(self.notices()[0].name, stale_agy_notice)
        [claude_text] = self.take_notices()
        self.assertEqual(
            claude_text.count("你已在岗，先读 #1339 最新的交接记录再处理"),
            1,
            "handback to Claude must not be swallowed when baseline on_duty was still Claude",
        )
        self.assertIn("#1367", claude_text)
        self.assertIn(f"收件大副：{CLAUDE_PRIMARY}", claude_text)

        # Subsequent ticks with no further switch must not repeat the on-duty notice
        self.run_tick("2026-11-29T01:11:00Z", waiter_alive=True)
        self.assertEqual(self.notices(), [])
        self.run_tick("2026-11-29T01:14:00Z", waiter_alive=True)
        self.assertEqual(self.notices(), [])

    def test_double_handover_drops_stale_notice_and_sends_single_on_duty_notice(self):
        """A-2: Claude -> AGY (untaken) -> Codex delivers exactly one R7 on-duty notice and unread comments."""
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=False)
        self.add_comment(1367, "旧积压业务评论", "2026-11-29T01:02:00Z")
        self.duty = duty_body(AGY_BACKUP, software="Antigravity", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:05:00Z", waiter_alive=False)
        self.assertEqual(len(self.notices()), 1)

        # Before Antigravity takes it, #1339 switches again to Codex -> Codex receives EXACTLY ONE 你已在岗!
        codex_calls = []

        def fake_codex(msg, tid):
            codex_calls.append((tid, msg))
            return CODEX_RECEIPT

        self.duty = duty_body(CODEX_BACKUP, software="Codex", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:08:00Z", waiter_alive=False, codex_mock=fake_codex)
        self.assertEqual(len(codex_calls), 1)
        self.assertEqual(codex_calls[0][0], CODEX_BACKUP)
        self.assertEqual(codex_calls[0][1].count("你已在岗，先读 #1339 最新的交接记录再处理"), 1)
        self.assertIn("#1367", codex_calls[0][1])
        self.assertEqual(self.notices(), [])
        self.assertFalse((self.inbox / "antigravity-session.txt").exists())

    def test_antigravity_marker_written_strictly_after_stale_notices_unlinked(self):
        """A-2: Codex -> Claude -> AGY double handover removes Claude's stale notice BEFORE exposing AGY marker."""
        self.duty = duty_body(CODEX_BACKUP, software="Codex", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=False)

        # Codex hands over to Claude; Claude never takes its notice
        self.duty = duty_body(CLAUDE_PRIMARY, software="Claude 桌面应用", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:05:00Z", waiter_alive=False)
        self.assertEqual(len(self.notices()), 1)
        stale_name = self.notices()[0].name
        self.assertFalse((self.inbox / "antigravity-session.txt").exists())

        # Before Claude takes it, #1339 switches to Antigravity; observe inbox at the exact instant marker is written
        self.duty = duty_body(AGY_BACKUP, software="Antigravity", backups=CYCLIC_BACKUPS)
        notices_seen_when_marker_granted = []
        real_sync = watch._sync_antigravity_marker

        def spy_sync(session_id, delivery, inbox=None):
            if delivery == "antigravity_relay" and session_id == AGY_BACKUP:
                notices_seen_when_marker_granted.append([p.name for p in self.notices()])
            return real_sync(session_id, delivery, inbox=inbox)

        with patch.object(watch, "_sync_antigravity_marker", side_effect=spy_sync):
            self.run_tick("2026-11-29T01:10:00Z", waiter_alive=False)

        self.assertTrue(notices_seen_when_marker_granted, "antigravity-session.txt must be granted for AGY")
        self.assertEqual(
            notices_seen_when_marker_granted[0],
            [],
            f"stale Claude notice {stale_name} was still on disk when antigravity-session.txt was written!",
        )
        self.assertEqual(len(self.notices()), 1)
        self.assertNotEqual(self.notices()[0].name, stale_name)
        agy_text = self.notices()[0].read_text(encoding="utf-8")
        self.assertIn(f"收件大副：{AGY_BACKUP}", agy_text)
        self.assertEqual(agy_text.count("你已在岗，先读 #1339 最新的交接记录再处理"), 1)

    def test_active_handover_rejects_local_dispatcher_session_id(self):
        """A-6 (v4): active handover refuses to publish markers or deliver R7 to any local dispatcher session."""
        bad_roster = [
            (1, "example-win-claude", CLAUDE_PRIMARY, "claude_waiter"),
            (2, "example-win-antigravity", DISPATCHER_AGY, "antigravity_relay"),
            (3, "example-win-codex", CODEX_BACKUP, "codex_queue"),
        ]
        self.duty = duty_body(CLAUDE_PRIMARY, backups=bad_roster)
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=True)

        # 1) Switch #1339 to Antigravity dispatcher session ID -> must reject before publishing marker or R7!
        self.duty = duty_body(DISPATCHER_AGY, software="Antigravity", backups=bad_roster)
        self.add_comment(1367, "误切组长期间的新评论", "2026-11-29T01:05:00Z")
        with self.assertRaises(ValueError):
            self.run_tick("2026-11-29T01:05:00Z", waiter_alive=True)
        self.assertFalse((self.inbox / "antigravity-session.txt").exists())
        self.assertEqual(self.notices(), [], "must not write any notice or R7 to a dispatcher session")
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{CLAUDE_PRIMARY}\nexample-win-claude\n",
            "on-duty.txt must not publish a rejected dispatcher session ID",
        )

        # 2) Also reject a dynamically registered local Claude dispatcher session ID (claude/session.txt)
        claude_disp_inbox = self.root / "claude"
        claude_disp_inbox.mkdir(parents=True, exist_ok=True)
        (claude_disp_inbox / "session.txt").write_text(DISPATCHER_CLAUDE, encoding="utf-8")
        bad_claude_roster = [
            (1, "example-win-claude", DISPATCHER_CLAUDE, "claude_waiter"),
            (2, "example-win-antigravity", AGY_BACKUP, "antigravity_relay"),
            (3, "example-win-codex", CODEX_BACKUP, "codex_queue"),
        ]
        self.duty = duty_body(DISPATCHER_CLAUDE, software="Claude 桌面应用", backups=bad_claude_roster)
        with self.assertRaises(ValueError):
            self.run_tick("2026-11-29T01:06:00Z", waiter_alive=True)
        self.assertEqual(self.notices(), [])
        self.assertEqual(
            (self.inbox / "session.txt").read_text(encoding="utf-8").strip(),
            CLAUDE_PRIMARY,
            "first-mate/session.txt must not be overwritten with local Claude dispatcher session ID",
        )

        # 3) Direct deliver_first_mate defense-in-depth rejects dispatcher session IDs too
        with self.assertRaises(ValueError):
            watch.deliver_first_mate("test", DISPATCHER_AGY, delivery="antigravity_relay")

        # 4) Once #1339 is corrected to the real Antigravity backup, markers & R7 + waiting comment deliver cleanly!
        self.duty = duty_body(AGY_BACKUP, software="Antigravity", backups=CYCLIC_BACKUPS)
        self.run_tick("2026-11-29T01:08:00Z", waiter_alive=True)
        self.assertEqual(
            (self.inbox / "antigravity-session.txt").read_text(encoding="utf-8").strip(),
            AGY_BACKUP,
        )
        self.assertEqual(
            (self.inbox / watch.ON_DUTY_FILE).read_text(encoding="utf-8"),
            f"{AGY_BACKUP}\nexample-win-antigravity\n",
        )
        [agy_text] = self.take_notices()
        self.assertEqual(agy_text.count("你已在岗，先读 #1339 最新的交接记录再处理"), 1)
        self.assertIn("#1367", agy_text)

    def test_on_duty_notice_preserved_across_missing_registration_without_backup_table(self):
        """A-4 / Q-1: even without ## 备用大副, R7 on-duty notice is preserved until target registers."""
        self.duty = duty_body(CLAUDE_PRIMARY, backups=None)
        self.run_tick("2026-11-29T01:00:00Z", waiter_alive=True)

        # Switch #1339 to a new non-table session while session.txt is cleared -> SKIP, but preserve pending shift!
        other = "local_99999999-9999-9999-9999-999999999999"
        self.duty = duty_body(other, backups=None)
        (self.inbox / "session.txt").unlink()
        self.run_tick("2026-11-29T01:03:00Z", waiter_alive=False)
        self.assertEqual(self.notices(), [])

        # Once the new session registers session.txt, it receives its preserved R7 on-duty notice once
        (self.inbox / "session.txt").write_text(other, encoding="utf-8")
        self.run_tick("2026-11-29T01:06:00Z", waiter_alive=True)
        [text] = self.take_notices()
        self.assertIn("你已在岗，先读 #1339 最新的交接记录再处理", text)
        self.run_tick("2026-11-29T01:09:00Z", waiter_alive=True)
        self.assertEqual(self.notices(), [])


class WaitScriptOffDutyExitTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "requires Windows pwsh")
    def test_windows_wait_script_exits_when_off_duty_and_validates_full_marker(self):
        """A2-3, A-1, A-7 (Windows): startup exit, live-loop exit, recipient check, full-file encoding/NUL check."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "install"
            install.mkdir()
            script = install / "first-mate-wait.ps1"
            shutil.copy2(COLLAB_DIR / "first-mate-wait.ps1", script)

            data_dir = root / "data"
            inbox = data_dir / "first-mate"
            inbox.mkdir(parents=True)

            # 1) Startup off-duty check
            (inbox / "on-duty.txt").write_text(
                f"{AGY_BACKUP}\nexample-win-antigravity\n", encoding="utf-8"
            )
            (inbox / "session.txt").write_text("existing-session", encoding="utf-8")
            notice = inbox / "notice-keep.txt"
            notice.write_text(f"for-agy\n收件大副：{AGY_BACKUP}\n", encoding="utf-8")

            env = os.environ.copy()
            env["CLAUDE_CODE_SESSION_ID"] = "owner-should-not-write"
            result = subprocess.run(
                [
                    "pwsh", "-NoProfile", "-File", str(script),
                    "-DataDir", str(data_dir), "-SessionId", CLAUDE_PRIMARY,
                ],
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("已改由 example-win-antigravity 在岗，不要处理任何单，等交接", result.stdout)
            self.assertEqual((inbox / "session.txt").read_text(encoding="utf-8"), "existing-session")
            self.assertFalse((inbox / "waiter.pid").exists())
            self.assertFalse((inbox / "owner.txt").exists())
            self.assertTrue(notice.is_file())
            self.assertFalse((inbox / "delivered" / notice.name).exists())

            # 2) A-1: running old waiter must NOT steal a notice written for AGY_BACKUP mid-wait
            (inbox / "on-duty.txt").write_text(
                f"{CLAUDE_PRIMARY}\nexample-win-claude\n", encoding="utf-8"
            )
            proc = subprocess.Popen(
                [
                    "pwsh", "-NoProfile", "-File", str(script),
                    "-DataDir", str(data_dir), "-SessionId", CLAUDE_PRIMARY,
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            )
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and not (inbox / "waiter.pid").is_file():
                    time.sleep(0.05)
                time.sleep(0.6)
                self.assertTrue(notice.is_file(), "running Claude waiter stole notice addressed to AGY_BACKUP")
                self.assertFalse((inbox / "delivered" / notice.name).exists())

                (inbox / "on-duty.txt").write_text(
                    f"{AGY_BACKUP}\nexample-win-antigravity\n", encoding="utf-8"
                )
                stdout, stderr = proc.communicate(timeout=15)
                self.assertEqual(proc.returncode, 0, stderr)
                self.assertIn("已改由 example-win-antigravity 在岗，不要处理任何单，等交接", stdout)
                self.assertTrue(notice.is_file())
                self.assertFalse((inbox / "delivered" / notice.name).exists())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()

            # 3) A-7: all corrupt on-duty.txt forms (invalid UTF-8 line 1, NUL in ASCII line 1,
            # valid ASCII line 1 + invalid UTF-8 line 2, replacement char U+FFFD on line 2) are unavailable.
            corrupt_samples = [
                ("line1-bad-utf8", b"\xff\xfe\x00corrupt"),
                ("line1-nul", b"other\x00-session\nother\n"),
                ("line2-bad-utf8", b"other-session\n\xff\xfe\n"),
                ("line2-fffd", b"other-session\n\xef\xbf\xbd\n"),
            ]
            for tag, raw in corrupt_samples:
                with self.subTest(sample=tag):
                    (inbox / "on-duty.txt").write_bytes(raw)
                    own_notice = inbox / f"notice-own-{tag}.txt"
                    own_notice.write_text(f"for-claude-{tag}\n收件大副：{CLAUDE_PRIMARY}\n", encoding="utf-8")
                    ok = subprocess.run(
                        [
                            "pwsh", "-NoProfile", "-File", str(script),
                            "-DataDir", str(data_dir), "-SessionId", CLAUDE_PRIMARY,
                        ],
                        capture_output=True, text=True, encoding="utf-8", timeout=20,
                    )
                    self.assertEqual(ok.returncode, 0, ok.stderr)
                    self.assertIn(f"for-claude-{tag}", ok.stdout)
                    self.assertNotIn("已改由", ok.stdout)
                    self.assertNotIn("for-agy", ok.stdout)
                    self.assertTrue((inbox / "delivered" / own_notice.name).is_file())
                    self.assertTrue(notice.is_file())

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "requires POSIX bash")
    def test_posix_wait_script_exits_when_off_duty_and_validates_full_marker(self):
        """A2-3, A-1, A-7 (POSIX): startup exit, recipient check, and full-file UTF-8/NUL validation."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "first-mate-wait.sh"
            shutil.copy2(COLLAB_DIR / "first-mate-wait.sh", script)

            data_dir = root / "data"
            inbox = data_dir / "first-mate"
            inbox.mkdir(parents=True)
            (inbox / "on-duty.txt").write_text(
                f"{AGY_BACKUP}\nexample-win-antigravity\n", encoding="utf-8"
            )
            (inbox / "session.txt").write_text("existing-session", encoding="utf-8")
            notice = inbox / "notice-keep.txt"
            notice.write_text(f"for-agy\n收件大副：{AGY_BACKUP}\n", encoding="utf-8")

            env = os.environ.copy()
            env["CLAUDE_CODE_SESSION_ID"] = "owner-should-not-write"
            result = subprocess.run(
                [shutil.which("bash"), str(script), CLAUDE_PRIMARY, str(data_dir)],
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("已改由 example-win-antigravity 在岗，不要处理任何单，等交接", result.stdout)
            self.assertEqual((inbox / "session.txt").read_text(encoding="utf-8"), "existing-session")
            self.assertFalse((inbox / "waiter.pid").exists())
            self.assertFalse((inbox / "owner.txt").exists())
            self.assertTrue(notice.is_file())
            self.assertFalse((inbox / "delivered" / notice.name).exists())

            # A-7: all corrupt on-duty.txt forms (including valid ASCII line 1 + invalid UTF-8 line 2!)
            corrupt_samples = [
                ("line1-bad-utf8", b"\xff\xfe\x00corrupt"),
                ("line1-nul", b"other\x00-session\nother\n"),
                ("line2-bad-utf8", b"other-session\n\xff\xfe\n"),
                ("line2-fffd", b"other-session\n\xef\xbf\xbd\n"),
            ]
            for tag, raw in corrupt_samples:
                with self.subTest(sample=tag):
                    (inbox / "on-duty.txt").write_bytes(raw)
                    own_notice = inbox / f"notice-own-{tag}.txt"
                    own_notice.write_text(f"for-claude-{tag}\n收件大副：{CLAUDE_PRIMARY}\n", encoding="utf-8")
                    ok = subprocess.run(
                        [shutil.which("bash"), str(script), CLAUDE_PRIMARY, str(data_dir)],
                        capture_output=True, text=True, encoding="utf-8", timeout=20,
                    )
                    self.assertEqual(ok.returncode, 0, ok.stderr)
                    self.assertIn(f"for-claude-{tag}", ok.stdout)
                    self.assertNotIn("已改由", ok.stdout)
                    self.assertNotIn("for-agy", ok.stdout)
                    self.assertTrue((inbox / "delivered" / own_notice.name).is_file())
                    self.assertTrue(notice.is_file())


if __name__ == "__main__":
    unittest.main()
