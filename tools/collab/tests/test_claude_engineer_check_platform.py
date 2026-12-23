"""#1355: the Claude engineer stuck check is Windows-only; other platforms must skip it."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

COLLAB_DIR = Path(__file__).resolve().parents[1]
if str(COLLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLLAB_DIR))

import watch  # noqa: E402

TIME = "2026-11-29T07:00:00Z"
ENDPOINT = "test-host-claude"
DUTY_BODY = "## 当前在岗大副\n| 会话 ID |\n|---|\n| `local_fm` |\n"


def claude_only_config(data_dir: Path) -> dict:
    return {
        "repository": "example/collab-repo",
        "duty_issue": 1339,
        "managed_label": "新轨",
        "data_dir": str(data_dir),
        "host_name": "test-host",
        "first_mate": {"enabled": False},
        "routes": {"claude": {"endpoint": ENDPOINT, "delivery": "claude_waiter"}},
    }


class ClaudeEngineerCheckPlatformTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        self.inbox = self.root / "claude"
        watch.configure(claude_only_config(self.root))
        dispatch = json.dumps({"version": "v1", "endpoint": ENDPOINT, "first_mate_session_id": "local_fm"})
        binding = json.dumps({"endpoint": ENDPOINT, "session_id": "local_engineer",
                              "confirmed_version": "v1", "status": "进行中"})
        self.issues = [{
            "number": 1355,
            "state": "open",
            "body": '```agent-waker-pointer\n{"version":"v1","comment_id":900}\n```',
            "updated_at": TIME,
            "labels": [{"name": "新轨"}],
        }]
        self.comments = {"1355": [
            {"id": 900, "created_at": TIME, "updated_at": TIME,
             "body": f"派单\n```agent-waker-dispatch\n{dispatch}\n```"},
            {"id": 901, "created_at": TIME, "updated_at": TIME,
             "body": f"工程师｜Claude｜`local_engineer`\n```agent-waker-binding\n{binding}\n```"},
        ], "1339": []}

    def pages(self, url):
        if url.endswith("/issues?state=open&per_page=100"):
            return list(self.issues)
        if url.endswith("/pulls?state=open&per_page=100"):
            return []
        match = re.search(r"/issues/(\d+)/comments\?per_page=100$", url)
        if match:
            return list(self.comments.get(match[1], []))
        raise AssertionError(url)

    def tick(self, os_name):
        with (
            patch.object(watch.os, "name", os_name),
            patch.object(watch, "github_pages", side_effect=self.pages),
            patch.object(watch, "github_issue", return_value={"body": DUTY_BODY}),
            patch.object(watch, "claude_watchdog") as claude_wd,
            patch.object(watch, "post_escalations"),
            patch.object(watch, "engineer_watch", wraps=watch.engineer_watch) as eng_wd,
        ):
            watch.tick(self.path)
        return eng_wd, claude_wd

    def test_non_windows_skips_the_engineer_check_without_error(self):
        with self.assertNoLogs(level="ERROR"):
            eng_wd, claude_wd = self.tick("posix")
        eng_wd.assert_not_called()
        claude_wd.assert_called_once()
        self.assertEqual(claude_wd.call_args.kwargs["target"], "claude")

    def test_non_windows_still_delivers_notices(self):
        self.tick("posix")
        self.comments["1355"].append({"id": 902, "created_at": TIME, "updated_at": TIME, "body": "人类留言"})
        with self.assertNoLogs(level="ERROR"):
            self.tick("posix")
        [notice] = sorted(self.inbox.glob("notice-*.txt"))
        self.assertIn("#1355", notice.read_text(encoding="utf-8"))

    def test_windows_still_runs_the_engineer_check(self):
        with patch.object(watch, "session_statuses", return_value={"local_engineer": "idle"}):
            eng_wd, _ = self.tick("nt")
        eng_wd.assert_called_once()
        self.assertEqual(eng_wd.call_args.kwargs["target"], "claude")


if __name__ == "__main__":
    unittest.main()