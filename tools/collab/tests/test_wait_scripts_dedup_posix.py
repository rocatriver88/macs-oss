"""A live first-mate or Claude POSIX waiter must not be started twice (#1356).

Each run copies the script into a temporary directory with no sibling config.json,
so the waiter state stays next to that copy.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

COLLAB_DIR = Path(__file__).resolve().parents[1]
NOTICE_NAME = "notice-dedup.txt"
NOTICE_BODY = "leave-this-notice\n"
SECOND_START_TIMEOUT_SECONDS = 3


@unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "requires POSIX bash")
class PosixWaitDedupTest(unittest.TestCase):
    _SCRIPTS = (
        ("first-mate-wait.sh", "first-mate", ("local_fm_first",), ("local_fm_second",)),
        ("claude-wait.sh", "claude", (), ()),
    )

    def test_second_start_exits_zero_and_reports_existing_waiter(self):
        """No notice is waiting, so a missing early exit hangs instead of returning 0."""
        for script_name, inbox_name, first_args, second_args in self._SCRIPTS:
            with self.subTest(script=script_name):
                with self._second_start(
                    script_name, inbox_name, first_args, second_args, plant_notice=False,
                ) as run:
                    self._assert_exited_zero(run)
                    self.assertIn("已有等待进程", run.duplicate.stdout)
                    self._assert_pid_unchanged(run)

    def test_second_start_leaves_notice_pid_and_session(self):
        """A waiting notice must stay put, with waiter.pid and the registered session."""
        for script_name, inbox_name, first_args, second_args in self._SCRIPTS:
            with self.subTest(script=script_name):
                with self._second_start(
                    script_name, inbox_name, first_args, second_args, plant_notice=True,
                ) as run:
                    with self.subTest("message"):
                        self.assertIn("已有等待进程", run.duplicate.stdout)
                    with self.subTest("exit code"):
                        self._assert_exited_zero(run)
                    with self.subTest("notice"):
                        self._assert_notice_untaken(run)
                    with self.subTest("waiter.pid"):
                        self._assert_pid_unchanged(run)
                    if script_name == "first-mate-wait.sh":
                        with self.subTest("session"):
                            recorded = (run.inbox / "session.txt").read_text(encoding="utf-8")
                            self.assertEqual(recorded, "local_fm_first")

    def _assert_exited_zero(self, run):
        self.assertFalse(
            run.duplicate.timed_out,
            f"second start did not exit 0 within {SECOND_START_TIMEOUT_SECONDS}s",
        )
        self.assertEqual(run.duplicate.returncode, 0, run.duplicate.stderr)

    def _assert_notice_untaken(self, run):
        notice = run.inbox / NOTICE_NAME
        self.assertTrue(notice.is_file(), "second start removed the notice")
        self.assertEqual(notice.read_text(encoding="utf-8"), NOTICE_BODY)
        self.assertFalse((run.inbox / "delivered" / NOTICE_NAME).exists())
        self.assertNotIn(NOTICE_BODY.strip(), run.duplicate.stdout)

    def _assert_pid_unchanged(self, run):
        self.assertTrue(run.pid_file.is_file(), "second start deleted waiter.pid")
        self.assertEqual(run.pid_file.read_text(encoding="utf-8").strip(), run.first_pid)
        self.assertIsNone(run.waiter.poll(), "first waiter is no longer running")

    @contextmanager
    def _second_start(self, script_name, inbox_name, first_args, second_args, plant_notice):
        bash = shutil.which("bash")
        tmp = tempfile.TemporaryDirectory(prefix="wait-dedup-")
        waiter = None
        try:
            root = Path(tmp.name)
            script = root / script_name
            shutil.copy2(COLLAB_DIR / script_name, script)
            inbox = root / inbox_name
            waiter = self._popen(bash, script, first_args, root)
            pid_file = inbox / "waiter.pid"
            self._wait_for_live_pid(pid_file, waiter)
            if plant_notice:
                self._wait_until_sleeping(waiter.pid)
                (inbox / NOTICE_NAME).write_text(NOTICE_BODY, encoding="utf-8")
            duplicate = self._run_second_start(bash, script, second_args, root)
            yield SimpleNamespace(
                inbox=inbox,
                pid_file=pid_file,
                first_pid=str(waiter.pid),
                duplicate=duplicate,
                waiter=waiter,
            )
        finally:
            try:
                self._stop(waiter)
            finally:
                tmp.cleanup()

    def _popen(self, bash, script, args, root):
        return subprocess.Popen(
            [bash, str(script), *args],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            start_new_session=True,
        )

    def _run_second_start(self, bash, script, args, root):
        duplicate = self._popen(bash, script, args, root)
        try:
            stdout, stderr = duplicate.communicate(timeout=SECOND_START_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            self._stop(duplicate)
            return SimpleNamespace(returncode=None, stdout="", stderr="", timed_out=True)
        return SimpleNamespace(
            returncode=duplicate.returncode, stdout=stdout, stderr=stderr, timed_out=False,
        )

    def _wait_for_live_pid(self, pid_file, waiter):
        expected = str(waiter.pid)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if waiter.poll() is not None:
                err = waiter.stderr.read() if waiter.stderr is not None else ""
                self.fail(f"waiter exited {waiter.returncode} before waiter.pid was ready: {err}")
            if pid_file.is_file() and pid_file.read_text(encoding="utf-8").strip() == expected:
                return
            time.sleep(0.05)
        self.fail("timed out waiting for waiter.pid")

    def _wait_until_sleeping(self, pid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self._waiter_is_sleeping(pid):
                return
            time.sleep(0.05)
        self.fail(f"waiter {pid} did not reach sleep")

    def _waiter_is_sleeping(self, pid):
        result = subprocess.run(
            ["ps", "-ax", "-o", "ppid=,command="],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
        if result.returncode != 0:
            return False
        for line in result.stdout.splitlines():
            ppid, _, command = line.strip().partition(" ")
            if ppid != str(pid) or not command:
                continue
            argv0 = command.split()[0]
            if argv0 == "sleep" or argv0.endswith("/sleep"):
                return True
        return False

    def _stop(self, proc):
        if proc is None:
            return
        if proc.poll() is not None:
            proc.communicate()
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()
