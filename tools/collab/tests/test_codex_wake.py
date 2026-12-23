"""Codex queue watchdog and the local, single-use wake claim (#147)."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import watch  # noqa: E402


MANAGER = "11111111-1111-4111-8111-111111111111"
LEAD = "22222222-2222-4222-8222-222222222222"
OTHER = "33333333-3333-4333-8333-333333333333"
START = 1797400000123
MINUTE = 60_000


def project(sid=MANAGER, lead=False):
    return {
        "repository": "example/tools", "duty_issue": 4, "managed_label": "managed",
        "first_mate": {"enabled": lead},
        "routes": {"codex": {"delivery": "codex_queue", "endpoint": "host-codex", "session_id": sid}},
    }


class CodexWakeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cfg = self.root / "config.json"
        self.state = self.root / "state.json"
        self.db = self.root / "queue_1.sqlite"
        self.flag = self.root / f"codex-wake-{MANAGER}.json"
        # Restoring all of os.environ drops empty Git environment values on Windows.
        if "CODEX_HOME" in os.environ:
            self.addCleanup(os.environ.__setitem__, "CODEX_HOME", os.environ["CODEX_HOME"])
        else:
            self.addCleanup(os.environ.pop, "CODEX_HOME")
        os.environ["CODEX_HOME"] = str(self.root)
        self.ms = START + 5 * MINUTE
        self.enterContext(patch("time.time_ns", side_effect=lambda: self.ms * 1_000_000))
        self.enterContext(patch.object(watch, "collect_managers", return_value={}))
        self.fm = self.enterContext(patch.object(watch, "collect_first_mate"))
        self.enterContext(patch.object(watch, "post_escalations"))
        self.configure(project())
        self.sql("CREATE TABLE queued_items(id TEXT PRIMARY KEY, thread_id TEXT, created_at_ms INTEGER)")

    def configure(self, cfg):
        self.cfg.write_text(json.dumps(cfg), encoding="utf-8")
        watch.configure(cfg, base_dir=self.root)

    def sql(self, statement, *params):
        db = sqlite3.connect(self.db)
        try:
            with db:
                return db.execute(statement, params).fetchall()
        finally:
            db.close()

    def put(self, key="a", sid=MANAGER, when=START):
        self.sql("INSERT INTO queued_items VALUES (?, ?, ?)", key, sid, when)

    def tick(self):
        for proj in watch.PROJECTS:
            watch.apply_project_context(proj)
            watch.tick(proj["project_dir"] / "state.json")

    def claim(self, seen=()):
        return watch.claim_codex_wake(self.cfg, list(seen))

    def finish(self, claim, result):
        return watch.finish_codex_wake(self.cfg, claim["attempt_id"], result)

    def test_codex_wake_at_five_minutes(self):
        self.put()
        self.put("newer", when=START + 1)
        self.ms -= 1
        self.tick()
        self.assertFalse(self.flag.exists())
        self.ms += 1
        with self.assertLogs(level="WARNING") as logs:
            self.tick()
        self.assertIn("WAKE_FLAG [codex]", str(logs.output))
        flag = json.loads(self.flag.read_bytes())
        self.assertEqual((flag["session_id"], flag["round"]), (MANAGER, 1))
        self.assertFalse((self.root / "wake-needed.txt").exists())
        self.assertEqual(self.sql("SELECT count(*) FROM queued_items"), [(2,)])
        self.assertIsNone(self.claim([MANAGER]))
        claim = self.claim()
        self.assertEqual(claim["session_id"], MANAGER)
        self.assertIsNone(self.claim())
        self.assertTrue(self.finish(claim, "sent"))
        self.assertFalse(self.flag.exists())
        self.tick()
        self.assertFalse(self.flag.exists())
        self.assertIn("CODEX_WAKE_RESULT", (self.root / "watch.log").read_text(encoding="utf-8"))

    def test_codex_wake_not_due_or_taken(self):
        self.put("other", OTHER)
        self.tick()
        self.assertFalse(self.flag.exists())
        self.put()
        self.tick()
        self.assertTrue(self.flag.exists())
        self.sql("DELETE FROM queued_items WHERE id='a'")
        self.put("young", when=self.ms)
        self.assertIsNone(self.claim())
        self.tick()
        self.assertFalse(self.flag.exists())
        self.ms += 5 * MINUTE
        self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 1)

    def test_unavailable_queue_preserves_marker_and_never_creates_database(self):
        self.put()
        self.tick()
        before = self.flag.read_bytes()
        self.db.unlink()
        with self.assertLogs(level="ERROR"):
            self.tick()
        self.assertIsNone(self.claim())
        self.assertFalse(self.db.exists())
        self.sql("CREATE TABLE queued_items (id TEXT)")
        with self.assertLogs(level="ERROR"):
            self.tick()
        self.assertEqual(self.flag.read_bytes(), before)

    def test_codex_wake_scope(self):
        a = dict(project(), name="a", data_dir=".")
        b = dict(project(OTHER), name="b", repository="example/other")
        c = dict(project(LEAD), name="c", enabled=False)
        self.configure({"projects": [a, b, c]})
        for sid in (MANAGER, OTHER, LEAD):
            self.put(sid, sid)
        self.tick()
        other_flag = f"codex-wake-{OTHER}.json"
        self.assertFalse((self.root / "c").exists())
        self.assertTrue(self.flag.exists())
        # A foreign marker in the parent must never authorize the child session.
        (self.root / "b" / other_flag).replace(self.root / other_flag)
        self.assertEqual(self.claim()["session_id"], MANAGER)
        self.assertIsNone(self.claim())
        rejection = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIn("CODEX_WAKE_REJECTED", rejection)
        self.assertIn(other_flag, rejection)
        self.assertIsNone(self.claim())
        (self.root / other_flag).replace(self.root / "b" / other_flag)
        b["routes"]["codex"]["session_id"] = MANAGER
        self.configure({"projects": [a, b, c]})
        self.assertIsNone(self.claim())
        self.tick()
        self.assertFalse((self.root / "b" / f"codex-wake-{MANAGER}.json").exists())

    def test_recheck_enabled_route_and_exact_marker_before_claim(self):
        self.put()
        self.tick()
        flag = json.loads(self.flag.read_bytes())
        for field, changed in (("project", "other"), ("repository", "example/other"),
                               ("target", "../else"), ("endpoint", "wrong"), ("session_id", OTHER),
                               ("batch", "wrong"), ("round", 2)):
            self.flag.write_text(json.dumps({**flag, field: changed}), encoding="utf-8")
            self.assertIsNone(self.claim(), field)
        self.flag.write_text(json.dumps(flag), encoding="utf-8")
        disabled = project()
        disabled["routes"]["codex"]["enabled"] = False
        self.configure(disabled)
        self.assertIsNone(self.claim())
        self.configure(project(OTHER))
        self.assertIsNone(self.claim())

    def test_broken_marker_cannot_block_next_batch(self):
        self.put()
        self.tick()
        self.flag.write_text("{", encoding="utf-8")
        self.assertIsNone(self.claim())
        self.sql("DELETE FROM queued_items")
        self.put("replacement")
        self.tick()
        self.assertEqual(self.claim()["session_id"], MANAGER)

    def test_first_mate_table_and_handoff(self):
        self.configure(project(lead=True))
        self.put("lead", LEAD)
        self.fm.return_value = {"on_duty": LEAD, "on_duty_label": "host-lead",
                                "on_duty_delivery": "codex_queue", "issues": {}}
        self.tick()
        marker = self.root / f"codex-wake-{LEAD}.json"
        self.assertTrue(marker.exists())
        duty = self.root / "first-mate" / "on-duty.txt"
        original = duty.read_bytes()
        duty.write_text(OTHER + "\nhost-other\n", encoding="utf-8")
        self.assertIsNone(self.claim())
        duty.write_bytes(original)
        self.assertEqual(self.claim()["session_id"], LEAD)
        self.fm.return_value = {"on_duty": OTHER, "on_duty_delivery": "codex_queue", "issues": {}}
        with patch.object(watch, "enqueue_thread", return_value="receipt"):
            self.tick()
        self.assertFalse(marker.exists())

    def test_watchdog_logs_rejected_registration(self):
        uppercase = "ABCDEFAB-1111-4111-8111-111111111111"
        self.configure({"projects": [dict(project(), name="a"), dict(project(), name="b"),
                                     dict(project(uppercase), name="c")]})
        self.put()
        self.put("invalid", uppercase)
        with self.assertLogs(level="WARNING") as logs:
            self.tick()
        for name, reason in (("a", "duplicate"), ("b", "duplicate"), ("c", "UUID")):
            self.assertTrue(any(f"CODEX_WAKE_REJECTED [{name}/codex]" in line and reason in line
                                for line in logs.output), logs.output)
        self.assertFalse(list(self.root.rglob("codex-wake-*.json")))

    def test_watchdog_rejects_on_duty_mismatch_only_for_codex(self):
        self.configure(project(lead=True))
        self.put("lead", LEAD)
        watch.write_first_mate_on_duty(OTHER, "host-other")
        roster = {"on_duty": LEAD, "on_duty_delivery": "codex_queue"}
        state = {"first_mate": {"roster": roster, "observed_on_duty": LEAD, "shift_seq": 0}}
        with self.assertLogs(level="WARNING") as logs:
            watch.codex_watchdog(self.state, state)
        self.assertTrue(any("CODEX_WAKE_REJECTED [first_mate]" in line and "on-duty" in line
                            for line in logs.output), logs.output)
        self.assertFalse((self.root / f"codex-wake-{LEAD}.json").exists())
        for delivery in ("claude_waiter", "antigravity_relay"):
            roster["on_duty_delivery"] = delivery
            with self.assertNoLogs(level="WARNING"):
                watch.codex_watchdog(self.state, state)

    def test_claim_logs_project_errors_and_distinguishes_access_failures(self):
        self.configure({"projects": [dict(project(lead=True), name="a", data_dir="."),
                                     dict(project(OTHER), name="bad", duty_issue=0)]})
        self.put("lead", LEAD)
        self.fm.return_value = {"on_duty": LEAD, "on_duty_delivery": "codex_queue", "issues": {}}
        self.tick()
        self.db.unlink()
        self.assertIsNone(self.claim())
        self.state.unlink()
        self.assertIsNone(self.claim())
        log = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIn("CONFIG_SKIP_PROJECT [bad]", log)
        self.assertEqual(log.count("CODEX_WAKE_FAILED [a/first_mate]"), 2, log)
        self.assertNotIn("CODEX_WAKE_REJECTED", log)

    def test_first_mate_compat_and_backup_priority(self):
        self.configure(project(lead=True))
        self.put("lead", LEAD)
        self.fm.return_value = {"on_duty": LEAD, "issues": {}}
        inbox = self.root / "first-mate"
        inbox.mkdir()
        for name in ("session.txt", "codex-session.txt"):
            (inbox / name).write_text(LEAD, encoding="utf-8")
        self.tick()
        self.assertTrue((self.root / f"codex-wake-{LEAD}.json").exists())
        (inbox / "codex-session.txt").unlink()
        self.assertIsNone(self.claim())
        self.fm.return_value.update(on_duty_delivery="claude_waiter", backups=[
            {"session_id": LEAD, "endpoint": "host-backup", "delivery": "codex_queue"}])
        self.tick()
        self.assertEqual(self.claim()["session_id"], LEAD)

    def test_codex_wake_reflag_and_escalate(self):
        self.put()
        self.put("b")
        self.tick()
        self.ms += 4 * MINUTE
        self.assertTrue(self.finish(self.claim(), "sent"))
        self.sql("DELETE FROM queued_items WHERE id='a'")
        self.put("c", when=self.ms)
        self.configure(project())
        self.ms += 30 * MINUTE - 1
        self.tick()
        self.assertFalse(self.flag.exists())
        self.ms += 1
        self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 2)
        self.ms += 2 * MINUTE
        self.assertTrue(self.finish(self.claim(), "sent"))
        self.ms += 30 * MINUTE - 1
        self.tick()
        self.assertFalse((self.root / "escalate").exists())
        self.ms += 1
        self.tick()
        item, = (self.root / "escalate").glob("*.md")
        item.unlink()
        self.ms += 60 * MINUTE
        self.tick()
        self.assertFalse(list((self.root / "escalate").glob("*.md")))
        self.assertFalse(self.flag.exists())
        self.sql("DELETE FROM queued_items WHERE id='b'")
        self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 1)

    def test_codex_wake_attempt_once(self):
        self.put()
        self.tick()
        first = self.claim()
        self.assertTrue(self.finish(first, "unavailable"))
        self.assertFalse(self.finish(first, "sent"))
        self.assertIn("unavailable", (self.root / "watch.log").read_text(encoding="utf-8"))
        self.assertTrue(self.flag.exists())
        self.ms += 10 * MINUTE
        self.tick()
        self.assertIsNone(self.claim())
        self.ms += 20 * MINUTE
        self.tick()
        second = self.claim()
        self.assertFalse(self.finish(first, "sent"))
        self.assertTrue(self.flag.exists())
        self.assertTrue(self.finish(second, "failed"))
        self.assertIsNone(self.claim())
        self.ms += 30 * MINUTE
        self.tick()
        item, = (self.root / "escalate").glob("*.md")
        self.assertIn("failed", item.read_text(encoding="utf-8"))

    def test_failed_flag_write_does_not_consume_round(self):
        self.put()
        self.tick()
        self.ms += 30 * MINUTE
        self.configure(project(lead=True))
        self.put("lead", LEAD)
        self.fm.return_value = {"on_duty": LEAD, "on_duty_delivery": "codex_queue", "issues": {}}
        write = watch._write_atomic_text

        def fail_one(path, text):
            if path == self.flag:
                raise PermissionError("busy")
            write(path, text)

        with patch.object(watch, "_write_atomic_text", side_effect=fail_one), self.assertLogs(level="ERROR"):
            self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 1)
        self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 2)

    def test_prompt_claim_and_finish_in_separate_processes(self):
        # Exercise the published invocation with the real OS lock and a synthetic queue.
        readme = Path(watch.__file__).with_name("README.md").read_text(encoding="utf-8")
        prompt = readme.split("### 5.3 Codex 队列唤醒", 1)[1].split("````text", 1)[1].split("````", 1)[0]
        script = prompt[prompt.index("import importlib.util"):].split("\n\n", 1)[0]
        self.assertEqual(prompt.count("send_message_to_thread"), 1)
        self.assertIn("不重试", prompt)

        def run(data):
            result = subprocess.run(
                [sys.executable, "-B", "-I", "-c", script, watch.__file__, str(self.cfg)],
                input=json.dumps(data).encode(), capture_output=True, cwd=self.root, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        with (self.root / "watch.lock").open("a+b") as lock:
            watch._acquire_lock(lock)
            self.assertIsNone(run({"seen": []}))
        self.put(when=1)
        self.tick()
        claim = run({"seen": []})
        self.assertEqual(claim["session_id"], MANAGER)
        self.assertIsNone(run({"seen": []}))
        self.assertTrue(run({"attempt_id": claim["attempt_id"], "result": "sent"}))
        self.assertFalse(self.flag.exists())
        self.assertEqual(self.sql("SELECT count(*) FROM queued_items"), [(1,)])

    def claim_first_project(self):
        self.configure({"projects": [dict(project(), name="a", data_dir="."),
                                     dict(project(OTHER), name="b", repository="example/other")]})
        self.put()
        self.put("b", OTHER)
        self.tick()
        first = self.claim()
        self.assertEqual(first["session_id"], MANAGER)
        return first

    def test_busy_finish_does_not_block_watcher_baseline_save(self):
        first = self.claim_first_project()
        state = json.loads(self.state.read_bytes())
        state["codex"]["baseline"] = {"revision": 2}
        original_open, replace = Path.open, os.replace
        handles = []

        def track_open(path, *args, **kwargs):
            stream = original_open(path, *args, **kwargs)
            if path.name == "state.json":
                # Keep any handle from the lock loser alive across the real replace.
                handles.append(os.dup(stream.fileno()))
            return stream

        def finish_during_save(src, dst):
            if dst == self.state:
                with (patch.object(Path, "open", track_open), patch("time.sleep"),
                      patch.object(watch, "save", side_effect=AssertionError("unlocked state write"))):
                    self.assertTrue(self.finish(first, "sent"))
            replace(src, dst)

        with (self.root / "watch.lock").open("a+b") as lock, patch("os.replace", finish_during_save):
            watch._acquire_lock(lock)
            try:
                watch.save(self.state, state)
            finally:
                for fd in handles:
                    os.close(fd)
        self.assertEqual(handles, [])  # POSIX permits replacement despite an open reader.
        self.tick()
        self.assertFalse(self.flag.exists())
        self.assertEqual(json.loads(self.state.read_bytes())["codex"]["baseline"], {"revision": 2})

    def test_finish_after_watcher_cleared_batch_continues_other_project(self):
        first = self.claim_first_project()
        self.sql("DELETE FROM queued_items WHERE thread_id=?", MANAGER)
        self.tick()
        self.assertFalse(self.flag.exists())
        self.assertNotIn("codex_wake", json.loads(self.state.read_bytes())["codex"])
        self.assertTrue(self.finish(first, "sent"))
        self.assertFalse(self.finish(first, "failed"))
        second = self.claim([MANAGER])
        self.assertEqual(second["session_id"], OTHER)
        self.assertTrue(self.finish(second, "sent"))
        log = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertEqual(log.count("CODEX_WAKE_RESULT [a/codex]"), 1)
        self.assertIn("result=sent", log)
        self.assertIn(first["attempt_id"], log)

    def test_finish_during_watch_lock_continues_other_project(self):
        first = self.claim_first_project()
        self.ms += MINUTE
        with (self.root / "watch.lock").open("a+b") as lock:
            watch._acquire_lock(lock)
            self.assertTrue(self.finish(first, "failed"))
            log = (self.root / "watch.log").read_text(encoding="utf-8")
            self.assertIn("CODEX_WAKE_RESULT", log)
            self.assertIn(first["attempt_id"], log)
            self.assertIn("result=failed", log)
        second = self.claim([MANAGER])
        self.assertEqual(second["session_id"], OTHER)
        self.assertTrue(self.finish(second, "sent"))
        self.tick()
        last = json.loads(self.state.read_bytes())["codex"]["codex_wake"]["rounds"][-1]
        self.assertEqual((last["result"], last["finished_at"]), ("failed", self.ms))
        self.assertIsNone(self.claim())
        self.ms += 30 * MINUTE - 1
        self.tick()
        self.assertIsNone(self.claim())

    def test_busy_result_is_applied_once_before_next_deadline(self):
        self.put()
        self.tick()
        claim = self.claim()
        self.ms += 9 * MINUTE
        with (self.root / "watch.lock").open("a+b") as lock, patch("time.sleep"):
            watch._acquire_lock(lock)
            self.assertTrue(self.finish(claim, "sent"))
            self.assertFalse(self.finish(claim, "failed"))
            self.assertTrue(self.flag.exists())
        self.ms += 21 * MINUTE
        self.tick()
        self.assertFalse(self.flag.exists())
        self.assertFalse(list(self.root.glob(".codex-result-*.json")))
        self.assertIsNone(self.claim())
        self.ms += 9 * MINUTE
        self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 2)
        self.assertFalse(self.finish(claim, "sent"))
        self.assertTrue(self.flag.exists())

    def test_unrelated_receipt_is_not_deleted(self):
        self.put()
        self.tick()
        claim = self.claim()
        stray = self.root / (".codex-result-" + "0" * 32 + ".json")
        stray.write_text(json.dumps({"result": "sent", "finished_at": self.ms}), encoding="utf-8")
        self.tick()
        self.assertTrue(stray.exists())
        self.assertTrue(self.flag.exists())
        self.assertTrue(self.finish(claim, "failed"))

    def test_follow_up_claim_outwaits_slow_poll_in_same_round(self):
        first = self.claim_first_project()
        start = self.ms
        sent = [first["session_id"]]
        with (self.root / "watch.lock").open("a+b") as lock:
            watch._acquire_lock(lock)

            def advance(seconds):
                self.ms += round(seconds * 1000)
                if self.ms - start >= 52_000:
                    lock.close()  # Two slow GitHub reads in the same poll.

            with patch("time.sleep", side_effect=advance):
                self.assertTrue(self.finish(first, "sent"))
                second = self.claim(sent)
            self.assertIsNotNone(second)
            self.assertTrue(lock.closed)
        sent.append(second["session_id"])
        self.assertTrue(self.finish(second, "sent"))
        self.assertIsNone(self.claim(sent))
        self.assertIsNone(self.claim())
        self.assertEqual(sent, [MANAGER, OTHER])
        self.assertFalse(list(self.root.rglob("codex-wake-*.json")))
        self.assertFalse(list(self.root.rglob(".codex-result-*.json")))

    def test_deferred_result_matches_nested_project_only_under_lock(self):
        self.configure({"projects": [dict(project(), name="a"), dict(project(OTHER), name="b")]})
        self.put()
        self.put("b", OTHER)
        self.tick()
        first = self.claim()
        second = self.claim([MANAGER])
        with (self.root / "watch.lock").open("a+b") as lock, patch("time.sleep"):
            watch._acquire_lock(lock)
            self.assertTrue(self.finish(second, "sent"))
        receipt = self.root / f".codex-result-{second['attempt_id']}.json"
        self.assertTrue(receipt.exists())
        self.tick()
        self.assertFalse(receipt.exists())
        self.assertTrue((self.root / "a" / self.flag.name).exists())
        self.assertFalse((self.root / "b" / f"codex-wake-{OTHER}.json").exists())
        self.assertTrue(self.finish(first, "sent"))

    def test_finish_logs_broken_marker_to_watch_log(self):
        self.put()
        self.tick()
        claim = self.claim()
        self.flag.write_text("{", encoding="utf-8")
        self.assertTrue(self.finish(claim, "sent"))
        self.assertTrue(self.flag.exists())
        log = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIn(f"CODEX_WAKE_REJECTED [codex] invalid marker {self.flag.name}", log)
        self.assertEqual(log.count("CODEX_WAKE_RESULT [codex]"), 1)

    def test_next_claim_waits_for_poll_after_contended_finish(self):
        first = self.claim_first_project()
        with patch.object(watch, "_acquire_lock", side_effect=OSError("busy")), patch("time.sleep"):
            self.assertTrue(self.finish(first, "sent"))
        # A GitHub read can keep the main watcher busy across both commands.
        with (patch.object(watch, "_acquire_lock", side_effect=[OSError("busy")] * 30 + [None]),
              patch("time.sleep")):
            self.assertEqual(self.claim([MANAGER])["session_id"], OTHER)
        self.assertFalse(self.flag.exists())
        self.assertEqual((self.root / "watch.log").read_text(encoding="utf-8").count(
            "CODEX_WAKE_RESULT [a/codex]"), 1)

    def test_finish_after_cleanup_cannot_touch_replacement(self):
        first = self.claim_first_project()
        self.sql("DELETE FROM queued_items WHERE thread_id=?", MANAGER)
        self.put("new")
        self.tick()
        before = self.flag.read_bytes()
        self.assertEqual(json.loads(before)["batch"], "new")
        self.finish(first, "sent")
        self.assertEqual(self.flag.read_bytes(), before)
        self.assertEqual(self.claim()["session_id"], MANAGER)

    def test_next_claim_rechecks_config_after_wait(self):
        first = self.claim_first_project()
        self.assertTrue(self.finish(first, "sent"))
        cfg = json.loads(self.cfg.read_bytes())
        cfg["projects"][1]["enabled"] = False
        with (patch.object(watch, "_acquire_lock", side_effect=[OSError("busy"), None]),
              patch("time.sleep", side_effect=lambda _: self.cfg.write_text(json.dumps(cfg), encoding="utf-8"))):
            self.assertIsNone(self.claim([MANAGER]))

    def test_interrupted_claim_starts_its_own_interval(self):
        self.put()
        self.tick()
        self.ms += 9 * MINUTE
        self.assertIsNotNone(self.claim())
        self.ms += 30 * MINUTE - 1
        self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 1)
        self.ms += 1
        self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 2)

    def test_first_claim_waits_for_busy_lock_with_marker(self):
        self.configure({"projects": [dict(project(OTHER), name="a"), dict(project(), name="b")]})
        self.put()
        self.tick()
        self.assertTrue((self.root / "b" / self.flag.name).is_file())
        # Release the other process only when the first claim actually waits.
        script = """import sys, watch
with open(sys.argv[1], "a+b") as lock:
    watch._acquire_lock(lock)
    print("locked", flush=True)
    sys.stdin.read()
"""
        with subprocess.Popen(
            [sys.executable, "-B", "-c", script, str(self.root / "watch.lock")],
            cwd=Path(watch.__file__).parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as holder:
            self.assertEqual(holder.stdout.readline().strip(), "locked")
            original_open = Path.open

            def checked_open(path, *args, **kwargs):
                if path.name in ("state.json", self.flag.name):
                    self.assertEqual(holder.returncode, 0, f"opened {path.name} before lock release")
                return original_open(path, *args, **kwargs)

            with (patch.object(Path, "open", checked_open),
                  patch("time.sleep", side_effect=lambda _: holder.communicate())):
                claim = self.claim()
        log = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIsNotNone(claim, log)
        self.assertEqual(claim["session_id"], MANAGER)
        self.assertIn("CODEX_WAKE_CLAIM [b/codex]", log)
        self.assertIsNone(self.claim())

    def test_first_claim_skips_busy_lock_without_marker(self):
        self.configure({"projects": [dict(project(), name="a", data_dir="."),
                                     dict(project(OTHER), name="b", enabled=False)]})
        self.flag.mkdir()  # A matching directory is not a marker file.
        (self.root / "b").mkdir()
        (self.root / "b" / self.flag.name).touch()
        with (self.root / "watch.lock").open("a+b") as lock, patch("time.sleep", side_effect=AssertionError):
            watch._acquire_lock(lock)
            self.assertIsNone(self.claim())
        log = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIn("CODEX_WAKE_FAILED claim watch.lock busy", log)

    def test_interrupted_claim_cannot_be_replayed(self):
        self.put()
        self.tick()
        first = self.claim()
        self.assertIsNotNone(first)
        self.assertIsNone(self.claim())
        self.ms += 30 * MINUTE
        self.tick()
        self.assertFalse(self.finish(first, "sent"))
        self.assertTrue(self.finish(self.claim(), "unknown"))
        self.assertIsNone(self.claim())

    def test_codex_wake_without_consumer(self):
        self.put()
        self.tick()
        self.ms += 30 * MINUTE
        self.tick()
        self.assertEqual(json.loads(self.flag.read_bytes())["round"], 2)
        self.ms += 30 * MINUTE
        self.tick()
        item, = (self.root / "escalate").glob("*.md")
        self.assertIn("未认领", item.read_text(encoding="utf-8"))
        self.assertTrue(self.flag.exists())
        self.assertTrue(self.finish(self.claim(), "sent"))
        self.tick()
        self.assertIsNone(self.claim())
        self.assertFalse(self.flag.exists())
