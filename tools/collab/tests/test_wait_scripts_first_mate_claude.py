"""#1353: live waiter pid, owner.txt, and first-mate SessionId rejection."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

COLLAB_DIR = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "requires Windows pwsh")
class FirstMateAndClaudeWaitBehaviorTest(unittest.TestCase):
    def _wait_command(self, script, data_dir, session_id):
        command = ["pwsh", "-NoProfile", "-File", str(script), "-DataDir", str(data_dir)]
        if session_id is not None:
            command.extend(["-SessionId", session_id])
        return command

    def _wait_until_live_pid(self, pid_file, waiter):
        expected = str(waiter.pid)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if waiter.poll() is not None:
                err = waiter.stderr.read() if waiter.stderr is not None else ""
                self.fail(f"waiter exited {waiter.returncode} before waiter.pid was ready: {err}")
            if pid_file.is_file() and pid_file.read_text(encoding="utf-8").strip() == expected:
                return
            time.sleep(0.05)
        self.fail("timed out waiting for waiter.pid")

    def run_copied_script(self, script_name, data_dir, args, env=None):
        with tempfile.TemporaryDirectory() as install:
            script_copy = Path(install) / script_name
            shutil.copy2(COLLAB_DIR / script_name, script_copy)
            return subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(script_copy), "-DataDir", str(data_dir), *args],
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=20,
            )

    def test_live_waiter_pid_does_not_restart_or_take_notice(self):
        cases = (
            ("first-mate-wait.ps1", "first-mate", "local_fm_first", "local_fm_second"),
            ("claude-wait.ps1", "claude", None, None),
        )
        for script_name, inbox_name, first_session, second_session in cases:
            with self.subTest(script=script_name):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    install = root / "install"
                    install.mkdir()
                    script = install / script_name
                    shutil.copy2(COLLAB_DIR / script_name, script)
                    data_dir = root / "data"
                    inbox = data_dir / inbox_name
                    inbox.mkdir(parents=True)
                    first = subprocess.Popen(
                        self._wait_command(script, data_dir, first_session),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, encoding="utf-8",
                    )
                    try:
                        pid_file = inbox / "waiter.pid"
                        self._wait_until_live_pid(pid_file, first)
                        # The waiter checks once, then sleeps. Wait out that check so the
                        # planted notice is still there when the second start runs.
                        time.sleep(0.5)
                        notice = inbox / "notice-dup.txt"
                        notice.write_text("notice-not-taken\n", encoding="utf-8")
                        try:
                            duplicate = subprocess.run(
                                self._wait_command(script, data_dir, second_session),
                                capture_output=True, text=True, encoding="utf-8", timeout=10,
                            )
                        except subprocess.TimeoutExpired:
                            self.fail("duplicate waiter did not exit while the first waiter was active")

                        self.assertEqual(duplicate.returncode, 0, duplicate.stderr)
                        self.assertIn(f"已有等待进程 pid {first.pid}", duplicate.stdout)
                        self.assertNotIn("notice-not-taken", duplicate.stdout)
                        self.assertTrue(notice.is_file())
                        self.assertEqual(notice.read_text(encoding="utf-8"), "notice-not-taken\n")
                        self.assertFalse((inbox / "delivered" / notice.name).exists())
                        self.assertEqual(pid_file.read_text(encoding="utf-8"), str(first.pid))
                        self.assertIsNone(first.poll())
                        if first_session is not None:
                            self.assertEqual(
                                (inbox / "session.txt").read_bytes(), first_session.encode("utf-8"),
                            )

                        stdout, stderr = first.communicate(timeout=15)
                        self.assertEqual(first.returncode, 0, stderr)
                        self.assertIn("notice-not-taken", stdout)
                        self.assertFalse(notice.exists())
                        self.assertFalse(pid_file.exists())
                    finally:
                        if first.poll() is None:
                            first.kill()
                            first.communicate()

    def test_claude_code_session_id_is_written_to_owner_file(self):
        owner = "local_owner_session"
        env = os.environ.copy()
        env["CLAUDE_CODE_SESSION_ID"] = owner
        cases = (
            ("first-mate-wait.ps1", "first-mate", ["-SessionId", "local_fm_owner"]),
            ("claude-wait.ps1", "claude", []),
        )
        for script_name, inbox_name, args in cases:
            with self.subTest(script=script_name):
                with tempfile.TemporaryDirectory() as tmp:
                    inbox = Path(tmp) / inbox_name
                    inbox.mkdir()
                    (inbox / "notice-owner.txt").write_text("owner-notice\n", encoding="utf-8")

                    result = self.run_copied_script(script_name, Path(tmp), args, env=env)

                    owner_file = inbox / "owner.txt"
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(owner_file.is_file(), "owner.txt was not written")
                    self.assertEqual(owner_file.read_bytes(), owner.encode("utf-8"))

    def test_first_mate_rejects_illegal_session_id_without_writing_session_file(self):
        for session_id in ("local bad", "local+bad"):
            with self.subTest(session_id=session_id):
                with tempfile.TemporaryDirectory() as tmp:
                    inbox = Path(tmp) / "first-mate"
                    inbox.mkdir()
                    (inbox / "notice-bad.txt").write_text("bad-notice\n", encoding="utf-8")

                    result = self.run_copied_script(
                        "first-mate-wait.ps1", Path(tmp), ["-SessionId", session_id],
                    )

                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertFalse((inbox / "session.txt").exists())
