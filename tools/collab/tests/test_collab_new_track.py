"""New-track specific unit tests for tools/collab (config validation, live tick, hygiene, scripts)."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

COLLAB_DIR = Path(__file__).resolve().parents[1]
if str(COLLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLLAB_DIR))

import watch  # noqa: E402

TIME = "2026-11-28T07:00:00Z"


def make_config(data_dir: Path, routes=None, **overrides):
    if routes is None:
        routes = {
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
        }
    cfg = {
        "repository": "example/collab-repo",
        "duty_issue": 1339,
        "managed_label": "新轨",
        "data_dir": str(data_dir),
        "host_name": "test-host",
        "first_mate": {"enabled": True},
        "routes": routes,
    }
    cfg.update(overrides)
    return cfg


class ConfiguredBase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "state.json"
        self.cfg = make_config(self.root)
        watch.configure(self.cfg)


class ConfigValidationTest(ConfiguredBase):
    """F3 & F7: strict external config validation, placeholder rejection, legacy value rejection."""

    def test_load_config_and_swap_changes_runtime_targets(self):
        cfg_file = self.root / "config.json"
        cfg = make_config(
            self.root / "custom-data",
            repository="org/other-repo",
            duty_issue=2999,
            managed_label="新轨二",
            host_name="mac-mini",
            routes={
                "antigravity": {
                    "endpoint": "mac-mini-antigravity",
                    "delivery": "antigravity_relay",
                    "session_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                },
                "claude": {
                    "endpoint": "mac-mini-claude",
                    "delivery": "claude_waiter",
                    "enabled": False,
                },
            },
        )
        cfg_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        watch.configure(watch.load_config(cfg_file), base_dir=cfg_file.parent)

        self.assertEqual(watch.ESCALATE_REPO, "org/other-repo")
        self.assertEqual(watch.REPO, "repos/org/other-repo")
        self.assertEqual(watch.DUTY_ISSUE, "2999")
        self.assertEqual(watch.MANAGED_LABEL, "新轨二")
        self.assertEqual(watch.HOST_NAME, "mac-mini")
        self.assertEqual(watch.DATA_DIR, (self.root / "custom-data").resolve())
        self.assertEqual(list(watch.MANAGER_ROUTES.keys()), ["antigravity"])
        self.assertNotIn("claude", watch.MANAGER_ROUTES)
        self.assertEqual(watch.FILE_WAITERS, ())

    def test_rejects_template_placeholders(self):
        cases = [
            ("placeholder repo", make_config(self.root, repository="owner/repository")),
            ("angle repo", make_config(self.root, repository="<owner>/repo")),
            ("placeholder host", make_config(self.root, host_name="your-computer-name")),
            ("angle data_dir", {**make_config(self.root), "data_dir": "C:\\Users\\<user>\\MACS"}),
            (
                "placeholder endpoint",
                make_config(
                    self.root,
                    routes={
                        "antigravity": {
                            "endpoint": "your-computer-antigravity",
                            "delivery": "antigravity_relay",
                            "session_id": "22222222-2222-2222-2222-222222222222",
                        }
                    },
                ),
            ),
            (
                "zero uuid antigravity",
                make_config(
                    self.root,
                    routes={
                        "antigravity": {
                            "endpoint": "host-antigravity",
                            "delivery": "antigravity_relay",
                            "session_id": "00000000-0000-0000-0000-000000000000",
                        }
                    },
                ),
            ),
            (
                "missing antigravity session_id",
                make_config(
                    self.root,
                    routes={
                        "antigravity": {
                            "endpoint": "host-antigravity",
                            "delivery": "antigravity_relay",
                            "session_id": "",
                        }
                    },
                ),
            ),
            (
                "zero uuid codex",
                make_config(
                    self.root,
                    routes={
                        "codex": {
                            "endpoint": "host-codex",
                            "delivery": "codex_queue",
                            "session_id": "00000000-0000-0000-0000-000000000000",
                        }
                    },
                ),
            ),
        ]
        for label, bad_cfg in cases:
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    watch.configure(bad_cfg)

    def test_rejects_unknown_keys_non_bool_enabled_duplicates_reserved_values(self):
        cases = [
            ("unknown top key", {**make_config(self.root), "route": {}}),
            ("unknown first_mate key", make_config(self.root, first_mate={"enabled": True, "extra": 1})),
            ("first_mate enabled string", make_config(self.root, first_mate={"enabled": "false"})),
            ("first_mate enabled int", make_config(self.root, first_mate={"enabled": 0})),
            ("duty_issue zero", make_config(self.root, duty_issue=0)),
            ("duty_issue bool", make_config(self.root, duty_issue=True)),
            (
                "reserved route key first_mate",
                make_config(
                    self.root,
                    routes={"first_mate": {"endpoint": "ep-1", "delivery": "claude_waiter"}},
                ),
            ),
            (
                "unknown route key",
                make_config(
                    self.root,
                    routes={"claude": {"endpoint": "ep-1", "delivery": "claude_waiter", "foo": "bar"}},
                ),
            ),
            (
                "route enabled string",
                make_config(
                    self.root,
                    routes={"claude": {"endpoint": "ep-1", "delivery": "claude_waiter", "enabled": "false"}},
                ),
            ),
            (
                "route enabled int",
                make_config(
                    self.root,
                    routes={"claude": {"endpoint": "ep-1", "delivery": "claude_waiter", "enabled": 0}},
                ),
            ),
            (
                "duplicate endpoints",
                make_config(
                    self.root,
                    routes={
                        "a": {"endpoint": "same-ep", "delivery": "claude_waiter"},
                        "b": {"endpoint": "same-ep", "delivery": "file_waiter", "software": "Qoder"},
                    },
                ),
            ),
            (
                "invalid delivery",
                make_config(
                    self.root,
                    routes={"x": {"endpoint": "ep-x", "delivery": "magic"}},
                ),
            ),
        ]
        for label, bad_cfg in cases:
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    watch.configure(bad_cfg)

    def test_accepts_arbitrary_positive_duty_issue_label_and_dir_names_without_legacy_hardguards(self):
        """D22: MACS removes hardcoded legacy duty/label/dir rejections; general validation applies."""
        cfg = make_config(self.root / "custom-watch-dir", duty_issue=1303, managed_label="新流程纳管")
        watch.configure(cfg)
        self.assertEqual(watch.DUTY_ISSUE, "1303")
        self.assertEqual(watch.MANAGED_LABEL, "新流程纳管")


class StartupErrorLoggingTest(ConfiguredBase):
    """F2: config errors write to watch.log even under pythonw (sys.stderr is None)."""

    def test_missing_or_invalid_config_logs_to_watch_log_when_stderr_is_none(self):
        for name, content in (("missing", None), ("bad-json", "{not json"), ("invalid-duty", '{"repository":"a/b","duty_issue":0,"managed_label":"新轨"}')):
            with self.subTest(case=name):
                sub = self.root / name
                sub.mkdir()
                cfg_path = sub / "config.json"
                if content is not None:
                    cfg_path.write_text(content, encoding="utf-8")
                with patch.object(sys, "stderr", None):
                    with self.assertRaises(SystemExit) as cm:
                        watch.main(["--config", str(cfg_path)])
                self.assertEqual(cm.exception.code, 1)
                log_file = sub / "watch.log"
                self.assertTrue(log_file.exists(), "watch.log must record config error under pythonw")
                text = log_file.read_text(encoding="utf-8")
                self.assertIn("ERROR Config error", text)
                self.assertIn(str(cfg_path.resolve()), text)


class LiveTickBranchTest(ConfiguredBase):
    """F5: cover tick() live branch: enabled-only routes, watchdogs, first_mate disabled, failures."""

    def test_live_tick_runs_only_configured_routes_and_watchdogs(self):
        watch.configure(
            make_config(
                self.root,
                routes={
                    "antigravity": {
                        "endpoint": "test-host-antigravity",
                        "delivery": "antigravity_relay",
                        "session_id": "22222222-2222-2222-2222-222222222222",
                    }
                },
            )
        )
        issues = [
            {
                "number": 2001,
                "state": "open",
                "body": '```agent-waker-pointer\n{"version":"v1","comment_id":10}\n```',
                "updated_at": TIME,
                "labels": [{"name": "新轨"}],
            },
            {
                "number": 2002,
                "state": "open",
                "body": '```agent-waker-pointer\n{"version":"v1","comment_id":20}\n```',
                "updated_at": TIME,
                "labels": [{"name": "新轨"}],
            },
            {
                "number": 2003,
                "state": "open",
                "body": '```agent-waker-pointer\n{"version":"v1","comment_id":30}\n```',
                "updated_at": TIME,
                "labels": [{"name": "新流程纳管"}],
            },
        ]
        comments = {
            "2001": [
                {
                    "id": 10,
                    "created_at": TIME,
                    "updated_at": TIME,
                    "body": '```agent-waker-dispatch\n{"version":"v1","endpoint":"test-host-antigravity","first_mate_session_id":"local_fm"}\n```',
                }
            ],
            "2002": [
                {
                    "id": 20,
                    "created_at": TIME,
                    "updated_at": TIME,
                    "body": '```agent-waker-dispatch\n{"version":"v1","endpoint":"test-host-claude","first_mate_session_id":"local_fm"}\n```',
                }
            ],
            "2003": [
                {
                    "id": 30,
                    "created_at": TIME,
                    "updated_at": TIME,
                    "body": '```agent-waker-dispatch\n{"version":"v1","endpoint":"test-host-antigravity","first_mate_session_id":"local_fm"}\n```',
                }
            ],
            "1339": [],
        }

        def fake_pages(url):
            if "/issues?state=open" in url:
                return issues
            if "/pulls?state=open" in url:
                return []
            m = re.search(r"/issues/(\d+)/comments", url)
            return comments[m[1]]

        duty_body = "## 当前在岗大副\n| 会话 ID |\n|---|\n| `local_fm` |\n"
        with (
            patch.object(watch, "github_pages", side_effect=fake_pages),
            patch.object(watch, "github_issue", return_value={"body": duty_body}),
            patch.object(watch, "claude_watchdog") as claude_wd,
            patch.object(watch, "file_waiter_watchdog") as file_wd,
            patch.object(watch, "antigravity_watch") as agy_wd,
            patch.object(watch, "engineer_watch") as eng_wd,
            patch.object(watch, "post_escalations") as post_esc,
        ):
            watch.tick(self.path)

        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(sorted(state.keys()), ["antigravity", "first_mate"])
        self.assertEqual(list(state["antigravity"]["baseline"]["issues"]), ["2001"])
        self.assertEqual(sorted(state["first_mate"]["baseline"]["issues"]), ["1339", "2001", "2002"])
        claude_wd.assert_not_called()
        file_wd.assert_not_called()
        eng_wd.assert_not_called()
        agy_wd.assert_called_once()
        self.assertEqual(agy_wd.call_args.kwargs["target"], "antigravity")
        post_esc.assert_called_once_with()

    def test_live_tick_skips_first_mate_when_disabled_in_config(self):
        watch.configure(
            make_config(
                self.root,
                first_mate={"enabled": False},
                routes={
                    "antigravity": {
                        "endpoint": "test-host-antigravity",
                        "delivery": "antigravity_relay",
                        "session_id": "22222222-2222-2222-2222-222222222222",
                    }
                },
            )
        )
        with (
            patch.object(watch, "github_pages", return_value=[]),
            patch.object(watch, "collect_first_mate") as collect_fm,
            patch.object(watch, "claude_watchdog") as claude_wd,
            patch.object(watch, "antigravity_watch") as agy_wd,
            patch.object(watch, "post_escalations") as post_esc,
        ):
            watch.tick(self.path)

        collect_fm.assert_not_called()
        claude_wd.assert_not_called()
        agy_wd.assert_called_once()
        self.assertEqual(agy_wd.call_args.kwargs["target"], "antigravity")
        post_esc.assert_called_once_with()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn("first_mate", state)

    def test_live_tick_duty_parse_failure_preserves_state_and_still_updates_managers(self):
        watch.configure(
            make_config(
                self.root,
                routes={
                    "antigravity": {
                        "endpoint": "test-host-antigravity",
                        "delivery": "antigravity_relay",
                        "session_id": "22222222-2222-2222-2222-222222222222",
                    }
                },
            )
        )
        with (
            patch.object(watch, "github_pages", return_value=[]),
            patch.object(watch, "github_issue", return_value={"body": "## 当前在岗技术负责人\n| `old` |\n"}),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "post_escalations") as post_esc,
            self.assertLogs(level="ERROR") as logs,
        ):
            with self.assertRaisesRegex(ValueError, "当前在岗大副"):
                watch.tick(self.path)
        self.assertTrue(any("FAILED [first_mate]" in line for line in logs.output))
        post_esc.assert_called_once_with()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertIn("antigravity", state)
        self.assertNotIn("first_mate", state)


class NewTrackNamesAndSignatureTest(ConfiguredBase):
    """P3 & F9: new-track names only, old names rejected, Codex/Antigravity signature matches session ID only."""

    def test_on_duty_session_rejects_old_heading(self):
        with self.assertRaises(ValueError):
            watch.on_duty_session("## 当前在岗技术负责人\n| 会话 ID |\n|---|\n| `local_old` |\n")

    def test_codex_and_antigravity_signatures_match_session_id_only(self):
        _, codex_sig = watch.MANAGER_ROUTES["codex"]
        _, agy_sig = watch.MANAGER_ROUTES["antigravity"]

        self.assertIsNotNone(codex_sig.search("组长｜Codex｜`11111111-1111-1111-1111-111111111111`"))
        self.assertIsNone(codex_sig.search("组长｜Codex｜`99999999-9999-9999-9999-999999999999`"))

        self.assertIsNotNone(agy_sig.search("组长｜Antigravity｜`22222222-2222-2222-2222-222222222222`"))
        self.assertIsNone(agy_sig.search("组长｜Antigravity｜`99999999-9999-9999-9999-999999999999`"))

    def test_codex_manager_record_recognizes_new_track_first_line_without_endpoint(self):
        endpoint, codex_sig = watch.MANAGER_ROUTES["codex"]
        own_comment = {
            "id": 101,
            "created_at": TIME,
            "body": (
                "组长｜Codex｜`11111111-1111-1111-1111-111111111111`\n"
                "【组长 · #1350 已建工程师会话】\n"
                "\n"
                "工程师会话 ID：`aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa`"
            ),
        }
        other_comment = {
            "id": 102,
            "created_at": TIME,
            "body": (
                "组长｜Codex｜`99999999-9999-9999-9999-999999999999`\n"
                "【组长 · #1350 已建工程师会话】\n"
                "\n"
                "工程师会话 ID：`bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb`"
            ),
        }

        self.assertEqual(
            watch.manager_record([own_comment], endpoint, codex_sig),
            [["工程师会话", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"]],
        )
        self.assertEqual(
            watch.manager_record([other_comment], endpoint, codex_sig),
            [],
        )

    def test_reviewer_new_comment_wakes_first_mate_and_old_roles_not_recognized(self):
        own = re.compile(r"^大副｜[^｜]*｜\s*`?" + re.escape("local_fm") + r"(?![A-Za-z0-9_-])")
        rev = watch.first_mate_entry(
            {"id": 1, "created_at": TIME, "updated_at": TIME, "body": "评审者｜Claude｜`rev1`\n【评审者 · #2001 已交】"},
            own, True, "test-host-antigravity",
        )
        self.assertEqual(rev, [TIME, True, None, True])

        old_fm = watch.first_mate_entry(
            {"id": 2, "created_at": TIME, "updated_at": TIME, "body": "技术负责人｜Claude｜`local_fm`\n【技术负责人 · #2001】"},
            own, True, "test-host-antigravity",
        )
        self.assertFalse(old_fm[1])
        self.assertFalse(watch.addressed_to("test-host-antigravity", "技术负责人｜Claude｜`fm`\n【技术负责人 · 致 test-host-antigravity】"))


class MissedCheckQueryScriptTest(ConfiguredBase):
    def test_lf_endings_syntax_and_config_driven_execution(self):
        script = COLLAB_DIR / "missed-check-query.sh"
        raw = script.read_bytes()
        self.assertNotIn(b"\r\n", raw, "missed-check-query.sh must use LF line endings")
        text = raw.decode("utf-8")
        self.assertIn('startswith("组长｜")', text)
        self.assertIn('startswith("工程师｜")', text)
        self.assertIn('startswith("评审者｜")', text)
        self.assertIn('startswith("【大副")', text)

        bash = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            if git_bash.is_file():
                bash = str(git_bash)
        if not bash:
            self.skipTest("bash not available")
        res = subprocess.run([bash, "-n", str(script)], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, res.stderr)

        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps(self.cfg, ensure_ascii=False), encoding="utf-8")
        fake_gh = self.root / "fake-gh.sh"
        fake_gh.write_text("#!/usr/bin/env bash\nprintf '%s\\n' \"$@\"\n", encoding="utf-8", newline="\n")
        os.chmod(fake_gh, 0o755)
        env = {**os.environ, "MACS_CONFIG": str(cfg_file), "MACS_GH": str(fake_gh)}
        run_main = subprocess.run([bash, str(script)], capture_output=True, text=True, encoding="utf-8", env=env, timeout=20)
        self.assertEqual(run_main.returncode, 0, run_main.stderr)
        self.assertIn("owner=example", run_main.stdout)
        self.assertIn("name=collab-repo", run_main.stdout)
        self.assertIn("label=新轨", run_main.stdout)

        run_comment = subprocess.run([bash, str(script), "12345"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=20)
        self.assertEqual(run_comment.returncode, 0, run_comment.stderr)
        self.assertIn("repos/example/collab-repo/issues/comments/12345", run_comment.stdout)


class GenericHygieneTest(unittest.TestCase):
    """F12: generic regex checks (no hardcoded real UUIDs, no concrete user paths, no old-track tokens in code)."""

    UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
    WIN_USER_PATH_RE = re.compile(r"[A-Za-z]:\\+Users\\+(?!<user>)[A-Za-z0-9._-]+", re.I)
    MAC_USER_PATH_RE = re.compile(r"/Users/(?!<user>)[A-Za-z0-9._-]+")

    def test_no_non_zero_uuids_or_concrete_user_paths_in_product_files_and_readme(self):
        targets = [
            COLLAB_DIR / "watch.py",
            COLLAB_DIR / "missed-check-query.sh",
            COLLAB_DIR / "config.example.json",
            COLLAB_DIR / "README.md",
            *sorted(COLLAB_DIR.glob("*-wait.ps1")),
            *sorted(COLLAB_DIR.glob("*-wait.sh")),
            COLLAB_DIR / "antigravity-sidecar" / "plugin.json",
            COLLAB_DIR / "antigravity-sidecar" / "sidecars" / "collab_relay" / "main.mjs",
            COLLAB_DIR / "antigravity-sidecar" / "sidecars" / "collab_relay" / "relay.mjs",
            COLLAB_DIR / "antigravity-sidecar" / "sidecars" / "collab_relay" / "sidecar.json.example",
        ]
        for path in targets:
            text = path.read_text(encoding="utf-8")
            non_zero_uuids = [u for u in self.UUID_RE.findall(text) if u != watch.ZERO_UUID]
            self.assertEqual(non_zero_uuids, [], f"Non-zero UUID in {path.name}: {non_zero_uuids}")
            self.assertEqual(self.WIN_USER_PATH_RE.findall(text), [], f"Concrete Windows user path in {path.name}")
            self.assertEqual(self.MAC_USER_PATH_RE.findall(text), [], f"Concrete macOS user path in {path.name}")

    def test_no_concrete_user_paths_in_tests(self):
        for path in sorted((COLLAB_DIR / "tests").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(self.WIN_USER_PATH_RE.findall(text), [], f"Concrete Windows user path in {path.name}")
            self.assertEqual(self.MAC_USER_PATH_RE.findall(text), [], f"Concrete macOS user path in {path.name}")

    def test_no_hardcoded_install_dir_or_legacy_names_in_code_and_scripts(self):
        code_files = [
            COLLAB_DIR / "watch.py",
            COLLAB_DIR / "missed-check-query.sh",
            *sorted(COLLAB_DIR.glob("*-wait.ps1")),
            *sorted(COLLAB_DIR.glob("*-wait.sh")),
            COLLAB_DIR / "antigravity-sidecar" / "sidecars" / "collab_relay" / "main.mjs",
            COLLAB_DIR / "antigravity-sidecar" / "sidecars" / "collab_relay" / "relay.mjs",
        ]
        # Neither watch.py nor any script/sidecar may contain hardcoded default install dirs or legacy track tokens.
        for path in code_files:
            text = path.read_text(encoding="utf-8")
            for forbidden in ("%USERPROFILE%\\MACS", ".local/share/macs", "新流程纳管", "1407", "技术负责人", "研发组长", "研发工程师", "等技术负责人", "lead_session_id"):
                self.assertNotIn(forbidden, text, f"Forbidden token {forbidden!r} in {path.name}")

    def test_posix_wait_scripts_keep_git_executable_mode(self):
        """G2: all five *-wait.sh scripts must keep Git mode 100755 (and POSIX +x when checked out on POSIX)."""
        expected_scripts = {
            "tools/collab/claude-wait.sh",
            "tools/collab/deepseek-wait.sh",
            "tools/collab/first-mate-wait.sh",
            "tools/collab/qoder-wait.sh",
            "tools/collab/qodercn-wait.sh",
        }
        repo_root = COLLAB_DIR.parents[1]
        if (repo_root / ".git").exists():
            res = subprocess.run(
                ["git", "-C", str(repo_root), "ls-files", "--stage", "--", "tools/collab/*-wait.sh"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            modes: dict[str, str] = {}
            for line in res.stdout.splitlines():
                if not line.strip():
                    continue
                meta, path_str = line.split("\t", 1)
                modes[path_str] = meta.split()[0]
            self.assertEqual(set(modes.keys()), expected_scripts)
            for path_str, mode in sorted(modes.items()):
                self.assertEqual(mode, "100755", f"{path_str} must have Git executable mode 100755 (got {mode})")
        if os.name != "nt":
            for rel in sorted(expected_scripts):
                script_path = repo_root / rel
                self.assertTrue(os.access(script_path, os.X_OK), f"{rel} must be executable on POSIX")


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "requires Windows pwsh")
class WaitScriptConfigResolutionTest(unittest.TestCase):
    """F4: wait scripts resolve default DataDir from sibling config.json or $PSScriptRoot without hardcoded install dir."""

    def test_first_mate_and_claude_wait_scripts_follow_sibling_config_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp) / "install-custom"
            data_dir = Path(tmp) / "data-custom"
            install_dir.mkdir()
            (install_dir / "config.json").write_text(
                json.dumps({"data_dir": str(data_dir)}), encoding="utf-8"
            )

            # Copy first-mate-wait.ps1 and claude-wait.ps1 into install_dir
            for script_name, subdir, extra_args in (
                ("first-mate-wait.ps1", "first-mate", ["-SessionId", "local_fm_cfg"]),
                ("claude-wait.ps1", "claude", []),
            ):
                script_copy = install_dir / script_name
                shutil.copy2(COLLAB_DIR / script_name, script_copy)
                inbox = data_dir / subdir
                inbox.mkdir(parents=True, exist_ok=True)
                (inbox / "notice-custom1.txt").write_text(f"通知-{subdir}\n", encoding="utf-8")

                res = subprocess.run(
                    ["pwsh", "-NoProfile", "-File", str(script_copy), *extra_args],
                    capture_output=True, text=True, encoding="utf-8", timeout=20,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn(f"通知-{subdir}", res.stdout)
                self.assertTrue((inbox / "delivered" / "notice-custom1.txt").exists())

            self.assertEqual((data_dir / "first-mate" / "session.txt").read_text(encoding="utf-8-sig").strip(), "local_fm_cfg")

    def test_wait_script_falls_back_to_script_directory_when_no_config_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp) / "standalone-dir"
            install_dir.mkdir()
            script_copy = install_dir / "claude-wait.ps1"
            shutil.copy2(COLLAB_DIR / "claude-wait.ps1", script_copy)
            inbox = install_dir / "claude"
            inbox.mkdir(parents=True)
            (inbox / "notice-local1.txt").write_text("同目录通知\n", encoding="utf-8")

            res = subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(script_copy)],
                capture_output=True, text=True, encoding="utf-8", timeout=20,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("同目录通知", res.stdout)
            self.assertTrue((inbox / "delivered" / "notice-local1.txt").exists())


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "requires Windows pwsh")
class PowerShellWaitScriptsTest(unittest.TestCase):
    ROUTES = ("deepseek", "qoder", "qodercn")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.install_dir = root / "install-custom"
        self.data_dir = root / "data-custom"
        self.install_dir.mkdir()
        (self.install_dir / "config.json").write_text(
            json.dumps({"data_dir": str(self.data_dir)}), encoding="utf-8"
        )

    def _prepare_waiter(self, route):
        script = self.install_dir / f"{route}-wait.ps1"
        shutil.copy2(COLLAB_DIR / script.name, script)
        inbox = self.data_dir / route
        inbox.mkdir(parents=True)
        return ["pwsh", "-NoProfile", "-File", str(script)], inbox

    def test_config_data_dir_notice_delivery_and_start_marker(self):
        for route in self.ROUTES:
            with self.subTest(script=route):
                command, inbox = self._prepare_waiter(route)
                notice = inbox / "notice-custom.txt"
                content = f"通知-{route}\n"
                notice.write_text(content, encoding="utf-8")
                fallback_notice = self.install_dir / route / notice.name
                fallback_notice.parent.mkdir()
                fallback_notice.write_text("默认目录通知\n", encoding="utf-8")

                result = subprocess.run(
                    command, capture_output=True, text=True, encoding="utf-8", timeout=20,
                )

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(fallback_notice.is_file(), "waiter consumed the fallback inbox notice")
                receipt = inbox / "delivered" / notice.name
                self.assertTrue(receipt.is_file(), "notice did not move to delivered")
                self.assertEqual(receipt.read_text(encoding="utf-8"), content)
                self.assertFalse(notice.exists())
                self.assertIn(content.strip(), result.stdout)
                self.assertTrue((inbox / "waiter-started.txt").is_file())
                self.assertFalse((inbox / "waiter.pid").exists())

    def test_duplicate_waiter_leaves_running_waiter_in_place(self):
        for route in self.ROUTES:
            with self.subTest(script=route):
                command, inbox = self._prepare_waiter(route)
                pid_file = inbox / "waiter.pid"
                started = inbox / "waiter-started.txt"
                with subprocess.Popen(
                    command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8",
                ) as first:
                    try:
                        # The start marker is written after the PID and before any notice can arrive.
                        deadline = time.monotonic() + 10
                        while not started.is_file() and first.poll() is None and time.monotonic() < deadline:
                            time.sleep(0.05)
                        self.assertTrue(started.is_file(), "first waiter did not start")
                        self.assertEqual(pid_file.read_text(encoding="utf-8"), str(first.pid))

                        try:
                            duplicate = subprocess.run(
                                command, capture_output=True, text=True, encoding="utf-8", timeout=10,
                            )
                        except subprocess.TimeoutExpired:
                            self.fail("duplicate waiter did not exit while the first waiter was active")
                        self.assertEqual(duplicate.returncode, 0, duplicate.stderr)
                        self.assertIn(f"已有等待进程 pid {first.pid}", duplicate.stdout)
                        self.assertIsNone(first.poll())
                        self.assertEqual(pid_file.read_text(encoding="utf-8"), str(first.pid))

                        pending = inbox / ".notice-wake.txt.tmp"
                        pending.write_text("唤醒内容\n", encoding="utf-8")
                        pending.replace(inbox / "notice-wake.txt")
                        stdout, stderr = first.communicate(timeout=10)
                        self.assertEqual(first.returncode, 0, stderr)
                        self.assertIn("唤醒内容", stdout)
                        self.assertFalse(pid_file.exists())
                    finally:
                        if first.poll() is None:
                            first.kill()
                            first.communicate()


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "requires Windows pwsh")
class ClaudeWaitSessionIdTest(unittest.TestCase):
    """#1348 / #1349 A1: claude-wait.ps1 registers the dispatcher session ID only when -SessionId is given."""

    def run_claude_wait(self, tmp, extra_args):
        data_dir = Path(tmp) / "data"
        inbox = data_dir / "claude"
        inbox.mkdir(parents=True)
        (inbox / "notice-sid1.txt").write_text("组长通知\n", encoding="utf-8")
        res = subprocess.run(
            ["pwsh", "-NoProfile", "-File", str(COLLAB_DIR / "claude-wait.ps1"), "-DataDir", str(data_dir), *extra_args],
            capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("组长通知", res.stdout)
        self.assertTrue((inbox / "delivered" / "notice-sid1.txt").exists())
        self.assertFalse((inbox / "waiter.pid").exists())
        return inbox, res

    def test_session_id_given_writes_session_txt_without_bom_or_newline(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox, res = self.run_claude_wait(tmp, ["-SessionId", "local_dispatcher_sid"])
            self.assertTrue((inbox / "session.txt").exists(), "session.txt not written")
            self.assertEqual((inbox / "session.txt").read_bytes(), b"local_dispatcher_sid")
            self.assertIn("claude-wait.ps1\" -SessionId local_dispatcher_sid", res.stdout)

    def test_session_id_omitted_does_not_create_session_txt(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox, res = self.run_claude_wait(tmp, [])
            self.assertFalse((inbox / "session.txt").exists())
            self.assertNotIn("-SessionId", res.stdout)


class SecondLineParsingTest(ConfiguredBase):
    """#1341 / #1342 A1: second line skips blank lines and strips leading whitespace across all three sites."""

    def test_first_mate_reply_recognizes_blank_lines_and_leading_whitespace(self):
        endpoint = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        _, sig = watch.MANAGER_ROUTES["antigravity"]
        dispatch = {"version": "v1", "endpoint": endpoint, "first_mate_session_id": "local_fm"}
        source = {
            "id": 900,
            "created_at": TIME,
            "updated_at": TIME,
            "body": f"大副｜Claude｜`local_fm`\n\n【大副 · #1342 派单】\n```agent-waker-dispatch\n{json.dumps(dispatch)}\n```",
        }
        binding_body = (
            "工程师｜Antigravity｜`eng-1`\n"
            '```agent-waker-binding\n'
            f'{json.dumps({"endpoint": endpoint, "session_id": "eng-1", "confirmed_version": "v1", "status": "等大副"})}\n'
            '```'
        )
        cases = [
            ("blank_line_lf", "大副｜Claude｜`local_fm`\n\n【大副 · #1342 可以开工】"),
            ("multi_blank_and_spaces", "大副｜Claude｜`local_fm`\n\n   \n\t\n【大副 · #1342 可以开工】"),
            ("blank_line_crlf", "大副｜Claude｜`local_fm`\r\n\r\n【大副 · #1342 可以开工】"),
            ("leading_spaces", "大副｜Claude｜`local_fm`\n   【大副 · #1342 可以开工】"),
            ("leading_tab", "大副｜Claude｜`local_fm`\n\t【大副 · #1342 可以开工】"),
            ("blank_and_leading_spaces", "大副｜Claude｜`local_fm`\r\n  \r\n  【大副 · #1342 可以开工】"),
        ]
        for label, body in cases:
            with self.subTest(case=label):
                comments = [
                    source,
                    {"id": 901, "created_at": "2026-11-28T07:01:00Z", "updated_at": "2026-11-28T07:01:00Z", "body": binding_body},
                    {"id": 902, "created_at": "2026-11-28T07:02:00Z", "updated_at": "2026-11-28T07:02:00Z", "body": body},
                ]
                snap = watch.manager_issue(comments, source, dispatch, endpoint, sig, "2026-11-28T07:03:00Z")
                self.assertIn("902", snap["replies"], f"reply not recognized for {label}: {body!r}")
                self.assertNotIn("900", snap["replies"], "dispatch comment must remain excluded from replies")

        # Non-matching controls: third line after non-empty second line, or first line only.
        for label, body in (
            ("third_line_after_prose", "大副｜Claude｜`local_fm`\n普通说明\n【大副 · #1342 引用】"),
            ("first_line_only", "【大副 · #1342 无首行】"),
            ("only_blank_lines_after_first", "大副｜Claude｜`local_fm`\n\n   \n"),
        ):
            with self.subTest(control=label):
                comments = [
                    source,
                    {"id": 901, "created_at": "2026-11-28T07:01:00Z", "updated_at": "2026-11-28T07:01:00Z", "body": binding_body},
                    {"id": 903, "created_at": "2026-11-28T07:02:00Z", "updated_at": "2026-11-28T07:02:00Z", "body": body},
                ]
                snap = watch.manager_issue(comments, source, dispatch, endpoint, sig, "2026-11-28T07:03:00Z")
                self.assertNotIn("903", snap["replies"], f"unexpected reply match for {label}")

    def test_defer_close_recognizes_blank_lines_and_leading_whitespace(self):
        endpoint = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        binding_comment = {
            "id": 901,
            "created_at": "2026-11-28T07:00:00Z",
            "updated_at": "2026-11-28T07:00:00Z",
            "body": (
                "工程师｜Antigravity｜`eng-1`\n"
                "```agent-waker-binding\n"
                f'{json.dumps({"endpoint": endpoint, "session_id": "eng-1", "confirmed_version": "v1", "status": "已交付"})}\n'
                "```"
            ),
        }
        cases = [
            ("blank_line_lf", "大副｜Claude｜`local_fm`\n\n【大副 · #1342 暂不关单：等本机实测】"),
            ("multi_blank_and_spaces", "大副｜Claude｜`local_fm`\n   \n\n【大副 · #1342 暂不关单：等本机实测】"),
            ("blank_line_crlf", "大副｜Claude｜`local_fm`\r\n\r\n【大副 · #1342 暂不关单：等本机实测】"),
            ("leading_spaces", "大副｜Claude｜`local_fm`\n  【大副 · #1342 暂不关单：等本机实测】"),
            ("leading_tab", "大副｜Claude｜`local_fm`\n\t【大副 · #1342 暂不关单：等本机实测】"),
        ]
        for label, body in cases:
            with self.subTest(case=label):
                defer_comment = {
                    "id": 902,
                    "created_at": "2026-11-28T08:00:00Z",
                    "updated_at": "2026-11-28T08:00:00Z",
                    "body": body,
                }
                self.assertIsNone(
                    watch.delivered_binding_at([binding_comment, defer_comment], endpoint, "1342", "v1"),
                    f"defer-close not recognized for {label}: {body!r}",
                )

        # Control: non-empty second line before defer text must not suppress reminder.
        non_matching = {
            "id": 903,
            "created_at": "2026-11-28T08:00:00Z",
            "updated_at": "2026-11-28T08:00:00Z",
            "body": "大副｜Claude｜`local_fm`\n说明\n【大副 · #1342 暂不关单：仅引用】",
        }
        self.assertEqual(
            watch.delivered_binding_at([binding_comment, non_matching], endpoint, "1342", "v1"),
            "2026-11-28T07:00:00Z",
        )

    def test_addressed_to_recognizes_blank_lines_and_leading_whitespace(self):
        endpoint = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        cases = [
            ("blank_line_lf", f"大副｜Claude｜`local_fm`\n\n【大副 · 致 {endpoint} 组长：查单】"),
            ("multi_blank_and_spaces", f"大副｜Claude｜`local_fm`\n  \n\n【大副 · 致 {endpoint} 组长：查单】"),
            ("blank_line_crlf", f"大副｜Claude｜`local_fm`\r\n\r\n【大副 · 致 {endpoint} 组长：查单】"),
            ("leading_spaces", f"大副｜Claude｜`local_fm`\n   【大副 · 致 {endpoint} 组长：查单】"),
            ("leading_tab", f"大副｜Claude｜`local_fm`\n\t【大副 · 致 {endpoint} 组长：查单】"),
        ]
        for label, body in cases:
            with self.subTest(case=label):
                self.assertTrue(
                    watch.addressed_to(endpoint, body),
                    f"addressed_to failed for {label}: {body!r}",
                )

        for label, body in (
            ("third_line_after_prose", f"大副｜Claude｜`local_fm`\n普通第二行\n【大副 · 致 {endpoint}】"),
            ("first_line_only", f"【大副 · 致 {endpoint}】"),
            ("none_body", None),
        ):
            with self.subTest(control=label):
                self.assertFalse(watch.addressed_to(endpoint, body), f"unexpected match for {label}")


class RemainingSecondLineSitesTest(ConfiguredBase):
    """#1345 / #1346 A1: the two remaining fixed-line sites (first_mate_entry wake title,
    directive_text body) use the same second-line recognition as second_line()."""

    def test_first_mate_entry_wake_title_skips_blank_lines_and_leading_whitespace(self):
        own = re.compile(r"^大副｜[^｜]*｜\s*`?local_fm(?![A-Za-z0-9_-])")
        endpoint = watch.ROUTE_CONFIGS["qodercn"]["endpoint"]
        cases = [
            ("blank_line_lf", "组长｜QoderCN｜`lead-1`\n\n【组长 · #1339 唤醒异常：等待程序停机】"),
            ("whitespace_only_line", "组长｜QoderCN｜`lead-1`\n   \n【组长 · #1339 唤醒异常：等待程序停机】"),
            ("multi_blank_and_spaces", "组长｜QoderCN｜`lead-1`\n\n   \n\t\n【组长 · #1339 唤醒异常：等待程序停机】"),
            ("blank_line_crlf", "组长｜QoderCN｜`lead-1`\r\n\r\n【组长 · #1339 唤醒异常：等待程序停机】"),
            ("blank_and_leading_spaces", "组长｜QoderCN｜`lead-1`\r\n  \r\n  【组长 · #1339 唤醒异常：等待程序停机】"),
            ("leading_spaces", "组长｜QoderCN｜`lead-1`\n   【组长 · #1339 唤醒异常：等待程序停机】"),
            ("leading_tab", "组长｜QoderCN｜`lead-1`\n\t【组长 · #1339 唤醒异常：等待程序停机】"),
        ]
        for label, body in cases:
            with self.subTest(case=label):
                comment = {"id": 900, "created_at": TIME, "updated_at": TIME, "body": body}
                entry = watch.first_mate_entry(comment, own, True, endpoint)
                self.assertFalse(entry[1], f"wake title not recognized for {label}: {body!r}")

        for label, body in (
            ("plain_second_line", "组长｜QoderCN｜`lead-1`\n【组长 · #1339 唤醒异常：等待程序停机】"),
            ("wake_mark_in_first_three_lines", "组长｜QoderCN｜`lead-1`\n【唤醒异常】\n等待程序停机"),
        ):
            with self.subTest(control=label):
                comment = {"id": 900, "created_at": TIME, "updated_at": TIME, "body": body}
                self.assertFalse(watch.first_mate_entry(comment, own, True, endpoint)[1], label)

        for label, body in (
            ("quiet_dispatcher_title", "组长｜QoderCN｜`lead-1`\n\n【组长 · #1339 已建工程师会话】"),
            ("third_line_after_prose", "组长｜QoderCN｜`lead-1`\n普通第二行\n【组长 · #1339 唤醒异常：仅引用】"),
            ("wake_mark_beyond_third_line", "组长｜QoderCN｜`lead-1`\n普通第二行\n\n【唤醒异常】"),
        ):
            with self.subTest(control=label):
                comment = {"id": 900, "created_at": TIME, "updated_at": TIME, "body": body}
                self.assertTrue(watch.first_mate_entry(comment, own, True, endpoint)[1], label)

    def test_directive_text_starts_after_the_recognized_second_line(self):
        title = "【大副 · 致 test-host-qodercn 组长】"
        body_text = "请只读核对 #1346 的绑定。"
        cases = [
            ("blank_line_lf", f"大副｜Claude｜`local_fm`\n\n{title}\n{body_text}"),
            ("whitespace_only_line", f"大副｜Claude｜`local_fm`\n   \n{title}\n{body_text}"),
            ("multi_blank_and_spaces", f"大副｜Claude｜`local_fm`\n\n   \n\t\n{title}\n{body_text}"),
            ("blank_line_crlf", f"大副｜Claude｜`local_fm`\r\n\r\n{title}\r\n{body_text}"),
            ("blank_and_leading_spaces", f"大副｜Claude｜`local_fm`\r\n  \r\n  {title}\r\n{body_text}"),
        ]
        for label, body in cases:
            with self.subTest(case=label):
                comment = {"id": 901, "created_at": TIME, "updated_at": TIME, "body": body}
                self.assertEqual(watch.directive_text(comment), body_text, f"{label}: {body!r}")

        for label, body in (
            ("plain_second_line", f"大副｜Claude｜`local_fm`\n{title}\n{body_text}"),
            ("leading_spaces", f"大副｜Claude｜`local_fm`\n   {title}\n{body_text}"),
            ("leading_tab", f"大副｜Claude｜`local_fm`\n\t{title}\n{body_text}"),
        ):
            with self.subTest(control=label):
                comment = {"id": 901, "created_at": TIME, "updated_at": TIME, "body": body}
                self.assertEqual(watch.directive_text(comment), body_text, f"{label}: {body!r}")

        truncated = {
            "id": 902, "created_at": TIME, "updated_at": TIME,
            "body": f"大副｜Claude｜`local_fm`\n\n{title}\n" + "甲" * 601,
        }
        self.assertEqual(watch.directive_text(truncated), "甲" * 600 + "…（未完，见评论 902）")

        for label, body in (
            ("no_second_line", "大副｜Claude｜`local_fm`\n\n   \n"),
            ("first_line_only", "大副｜Claude｜`local_fm`"),
            ("none_body", None),
        ):
            with self.subTest(control=label):
                comment = {"id": 903, "created_at": TIME, "updated_at": TIME, "body": body}
                self.assertEqual(watch.directive_text(comment), "", label)


class MalformedBindingNotificationTest(ConfiguredBase):
    """#1343 / #1344 A1–A6: malformed binding alerts first mate, suppresses manager false positives,
    deduplicates/re-alerts/recovers, preserves reassignment/first-bind/cold-start/legacy-state boundaries,
    and isolates single-issue parse failures."""

    FM_SESSION = "local_fm_1344"

    def setUp(self):
        super().setUp()
        self.fm_inbox = self.root / "first-mate"
        self.fm_inbox.mkdir(parents=True, exist_ok=True)
        (self.fm_inbox / "session.txt").write_text(self.FM_SESSION, encoding="utf-8")
        self.agy_inbox = self.root / "antigravity"
        self.agy_inbox.mkdir(parents=True, exist_ok=True)
        self.claude_inbox = self.root / "claude"
        self.claude_inbox.mkdir(parents=True, exist_ok=True)
        self.issues = []
        self.comments = {"1339": []}
        self.duty_body = f"## 当前在岗大副\n| 会话 ID |\n|---|\n| `{self.FM_SESSION}` |\n"

    def add_issue(self, number, endpoint=None, version="v1", labels=("新轨",), dispatch_id=None, when=TIME):
        endpoint = endpoint or watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        dispatch_id = dispatch_id or (number * 10)
        pointer = json.dumps({"version": version, "comment_id": dispatch_id})
        self.issues.append({
            "number": number,
            "state": "open",
            "body": f"正文\n```agent-waker-pointer\n{pointer}\n```",
            "updated_at": when,
            "labels": [{"name": name} for name in labels],
        })
        dispatch = json.dumps({"version": version, "endpoint": endpoint, "first_mate_session_id": self.FM_SESSION})
        self.comments[str(number)] = [{
            "id": dispatch_id,
            "created_at": when,
            "updated_at": when,
            "body": f"大副｜Claude｜`{self.FM_SESSION}`\n【大副 · #{number} 派单 {version}】\n```agent-waker-dispatch\n{dispatch}\n```",
        }]

    def reassign_issue(self, number, new_endpoint, version="v2", dispatch_id=None, when="2026-11-28T07:10:00Z"):
        dispatch_id = dispatch_id or (number * 100 + 2)
        pointer = json.dumps({"version": version, "comment_id": dispatch_id})
        for issue in self.issues:
            if issue["number"] == number:
                issue["body"] = f"正文\n```agent-waker-pointer\n{pointer}\n```"
                issue["updated_at"] = when
                break
        dispatch = json.dumps({"version": version, "endpoint": new_endpoint, "first_mate_session_id": self.FM_SESSION})
        self.comments[str(number)].append({
            "id": dispatch_id,
            "created_at": when,
            "updated_at": when,
            "body": f"大副｜Claude｜`{self.FM_SESSION}`\n【大副 · #{number} 改派 {version}】\n```agent-waker-dispatch\n{dispatch}\n```",
        })

    def add_comment(self, number, cid, body, when=TIME):
        self.comments.setdefault(str(number), []).append({
            "id": cid,
            "created_at": when,
            "updated_at": when,
            "body": body,
        })

    def edit_comment(self, number, cid, body, when):
        for comment in self.comments[str(number)]:
            if comment["id"] == cid:
                comment["body"] = body
                comment["updated_at"] = when
                return
        raise AssertionError(f"comment {cid} not found on #{number}")

    def valid_binding(self, endpoint=None, status="进行中", version="v1", session_id="eng-1344"):
        endpoint = endpoint or watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        payload = json.dumps(
            {"endpoint": endpoint, "session_id": session_id, "confirmed_version": version, "status": status},
            ensure_ascii=False,
        )
        return (
            f"工程师｜Antigravity｜`{session_id}`\n"
            f"【工程师 · 绑定 {version}】\n\n"
            f"```agent-waker-binding\n{payload}\n```"
        )

    def fake_pages(self, url):
        if "/issues?state=open" in url:
            return [dict(i) for i in self.issues]
        if "/pulls?state=open" in url:
            return []
        m = re.search(r"/issues/(\d+)/comments", url)
        if m:
            return [dict(c) for c in self.comments.get(m[1], [])]
        raise AssertionError(f"unexpected URL: {url}")

    def run_tick(self, now=TIME):
        with (
            patch.object(watch, "utc_now", return_value=now),
            patch.object(watch, "github_pages", side_effect=self.fake_pages),
            patch.object(watch, "github_issue", return_value={"body": self.duty_body}),
            patch.object(watch, "claude_watchdog"),
            patch.object(watch, "file_waiter_watchdog"),
            patch.object(watch, "antigravity_watch"),
            patch.object(watch, "engineer_watch"),
            patch.object(watch, "post_escalations"),
        ):
            watch.tick(self.path)

    def take_notices(self, inbox: Path):
        texts = []
        delivered = inbox / "delivered"
        delivered.mkdir(parents=True, exist_ok=True)
        for notice in sorted(inbox.glob("notice-*.txt")):
            target = delivered / notice.name
            notice.replace(target)
            texts.append(target.read_text(encoding="utf-8"))
        return texts

    def test_notifies_first_mate_on_three_parse_failure_kinds(self):
        """A1 + 定 1: fence broken, missing block/empty body, malformed JSON each notify first mate with
        issue number, comment ID, and reason; valid JSON with unknown status or missing non-endpoint field does not."""
        ep = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        failure_cases = [
            (
                "escaped_fence_1340",
                "工程师｜Antigravity｜`eng-1344`\n【工程师 · 绑定】\n\x07gent-waker-binding\n"
                f'{{"endpoint":"{ep}","session_id":"eng-1344","confirmed_version":"v1","status":"等大副"}}',
                "围栏",
            ),
            (
                "unclosed_fence",
                "工程师｜Antigravity｜`eng-1344`\n```agent-waker-binding\n"
                f'{{"endpoint":"{ep}","session_id":"eng-1344","confirmed_version":"v1","status":"等大副"}}',
                "围栏",
            ),
            (
                "missing_block_prose",
                "工程师｜Antigravity｜`eng-1344`\n【工程师 · 绑定】\n不小心覆盖掉了代码块",
                "缺失",
            ),
            (
                "empty_body",
                "",
                "缺失",
            ),
            (
                "malformed_json",
                "工程师｜Antigravity｜`eng-1344`\n```agent-waker-binding\n"
                f'{{"endpoint":"{ep}", bad json}}\n```',
                "JSON",
            ),
            (
                "non_object_json",
                "工程师｜Antigravity｜`eng-1344`\n```agent-waker-binding\n[1, 2, 3]\n```",
                "JSON",
            ),
        ]
        for idx, (label, broken_body, expected_reason_token) in enumerate(failure_cases, start=1):
            with self.subTest(case=label):
                self.path.unlink(missing_ok=True)
                self.take_notices(self.fm_inbox)
                self.take_notices(self.agy_inbox)
                self.issues = []
                self.comments = {"1339": []}
                issue_no = 2100 + idx
                cid = 900000 + idx
                self.add_issue(issue_no, endpoint=ep, when="2026-11-28T07:00:00Z")
                self.add_comment(issue_no, cid, self.valid_binding(ep, status="进行中"), when="2026-11-28T07:01:00Z")
                self.run_tick("2026-11-28T07:02:00Z")
                self.assertEqual(self.take_notices(self.fm_inbox), [])

                self.edit_comment(issue_no, cid, broken_body, when="2026-11-28T07:05:00Z")
                self.run_tick("2026-11-28T07:06:00Z")
                notices = self.take_notices(self.fm_inbox)
                self.assertEqual(len(notices), 1, f"{label}: expected 1 first-mate notice")
                text = notices[0]
                self.assertIn(f"#{issue_no}", text)
                self.assertIn(str(cid), text)
                self.assertIn(expected_reason_token, text)
                self.assertIn("绑定损坏", text)

        # Control (定 1): valid JSON for same endpoint with unknown status or missing fields is NOT parse failure.
        for label, payload in (
            ("unknown_status", {"endpoint": ep, "session_id": "eng-1344", "confirmed_version": "v1", "status": "乱写状态"}),
            ("missing_fields", {"endpoint": ep}),
        ):
            with self.subTest(control=label):
                self.path.unlink(missing_ok=True)
                self.take_notices(self.fm_inbox)
                self.issues = []
                self.comments = {"1339": []}
                self.add_issue(2199, endpoint=ep, when="2026-11-28T07:00:00Z")
                self.add_comment(2199, 900001, self.valid_binding(ep, status="进行中"), when="2026-11-28T07:01:00Z")
                self.run_tick("2026-11-28T07:02:00Z")
                body = f"工程师｜Antigravity｜`eng-1344`\n```agent-waker-binding\n{json.dumps(payload, ensure_ascii=False)}\n```"
                self.edit_comment(2199, 900001, body, when="2026-11-28T07:05:00Z")
                self.run_tick("2026-11-28T07:06:00Z")
                self.assertEqual(self.take_notices(self.fm_inbox), [])

    def test_suppresses_manager_unbound_and_reminder_when_binding_broken(self):
        """A2: once bound, breaking the binding comment suppresses manager '新单', '未绑定提醒' (>30m),
        and false human-comment wake even when the body becomes empty."""
        ep = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        for label, broken_body in (
            ("fence_broken", "工程师｜Antigravity｜`eng-1344`\n\x07gent-waker-binding\n{}"),
            ("empty_body", ""),
            ("bad_json", "工程师｜Antigravity｜`eng-1344`\n```agent-waker-binding\n{bad\n```"),
        ):
            with self.subTest(case=label):
                self.path.unlink(missing_ok=True)
                self.take_notices(self.fm_inbox)
                self.take_notices(self.agy_inbox)
                self.issues = []
                self.comments = {"1339": []}
                self.add_issue(2201, endpoint=ep, when="2026-11-28T07:00:00Z")
                self.add_comment(
                    2201,
                    22011,
                    "组长｜Antigravity｜`22222222-2222-2222-2222-222222222222`\n"
                    "【组长 · #2201 已建工程师会话】\n执行端：test-host-antigravity",
                    when="2026-11-28T07:01:00Z",
                )
                self.add_comment(2201, 22012, self.valid_binding(ep, status="进行中"), when="2026-11-28T07:02:00Z")
                self.run_tick("2026-11-28T07:03:00Z")
                self.assertEqual(self.take_notices(self.agy_inbox), [])

                self.edit_comment(2201, 22012, broken_body, when="2026-11-28T07:40:00Z")
                self.run_tick("2026-11-28T07:41:00Z")
                self.assertEqual(self.take_notices(self.agy_inbox), [], f"{label}: manager must not receive 新单/未绑定提醒")
                # Advance another 35 minutes while still broken: still 0 manager notices.
                self.take_notices(self.fm_inbox)
                self.run_tick("2026-11-28T08:16:00Z")
                self.assertEqual(self.take_notices(self.agy_inbox), [], f"{label}: manager must stay silent after >30m")

    def test_dedup_re_alert_recovery_and_rebreak_lifecycle(self):
        """A3 + 定 3: valid -> broken (1 alert) -> 2 unchanged ticks (0) -> re-edited still broken (1 alert)
        -> fixed to 等大副 (clears broken + 1 normal wake) -> broken again (1 alert)."""
        ep = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        self.add_issue(2301, endpoint=ep, when="2026-11-28T07:00:00Z")
        self.add_comment(2301, 900002, self.valid_binding(ep, status="进行中"), when="2026-11-28T07:01:00Z")
        self.run_tick("2026-11-28T07:02:00Z")
        self.assertEqual(self.take_notices(self.fm_inbox), [])

        # 1. Break at 07:05 -> 1 malformed-binding alert
        self.edit_comment(
            2301, 900002,
            "工程师｜Antigravity｜`eng-1344`\n\x07gent-waker-binding\n{}",
            when="2026-11-28T07:05:00Z",
        )
        self.run_tick("2026-11-28T07:06:00Z")
        notices = self.take_notices(self.fm_inbox)
        self.assertEqual(len(notices), 1)
        self.assertIn("绑定损坏", notices[0])
        self.assertIn("900002", notices[0])

        # 2. Unchanged for 2 consecutive ticks -> 0 alerts
        self.run_tick("2026-11-28T07:09:00Z")
        self.assertEqual(self.take_notices(self.fm_inbox), [])
        self.run_tick("2026-11-28T07:12:00Z")
        self.assertEqual(self.take_notices(self.fm_inbox), [])

        # 3. Edited again at 07:15 but still broken (bad JSON) -> 1 more alert
        self.edit_comment(
            2301, 900002,
            "工程师｜Antigravity｜`eng-1344`\n```agent-waker-binding\n{still_bad\n```",
            when="2026-11-28T07:15:00Z",
        )
        self.run_tick("2026-11-28T07:16:00Z")
        notices = self.take_notices(self.fm_inbox)
        self.assertEqual(len(notices), 1)
        self.assertIn("绑定损坏", notices[0])
        self.assertIn("JSON", notices[0])

        # 4. Fixed at 07:20 with status=等大副 -> clears broken state & wakes first mate normally
        self.edit_comment(
            2301, 900002,
            self.valid_binding(ep, status="等大副"),
            when="2026-11-28T07:20:00Z",
        )
        self.run_tick("2026-11-28T07:21:00Z")
        notices = self.take_notices(self.fm_inbox)
        self.assertEqual(len(notices), 1)
        self.assertIn("#2301", notices[0])
        self.assertIn("评论修改", notices[0])
        self.assertNotIn("绑定损坏（", notices[0])

        # 5. Broken again at 07:25 -> alerts again
        self.edit_comment(
            2301, 900002,
            "工程师｜Antigravity｜`eng-1344`\n正文无绑定块",
            when="2026-11-28T07:25:00Z",
        )
        self.run_tick("2026-11-28T07:26:00Z")
        notices = self.take_notices(self.fm_inbox)
        self.assertEqual(len(notices), 1)
        self.assertIn("绑定损坏", notices[0])
        self.assertIn("900002", notices[0])
        self.assertEqual(self.take_notices(self.agy_inbox), [])

    def test_new_unbound_and_reassignment_and_cold_start_boundaries(self):
        """A4 + R5 + R6 + R8 + legacy state.json compatibility."""
        ep_a = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        ep_b = watch.ROUTE_CONFIGS["claude"]["endpoint"]

        # Scenario 4.1: Brand-new unbound issue -> new endpoint gets 新单
        self.run_tick("2026-11-28T07:00:00Z")
        self.add_issue(2401, endpoint=ep_b, when="2026-11-28T07:01:00Z")
        self.run_tick("2026-11-28T07:02:00Z")
        notices_b = self.take_notices(self.claude_inbox)
        self.assertEqual(len(notices_b), 1)
        self.assertIn("新单", notices_b[0])
        self.assertIn("#2401", notices_b[0])

        # Scenario 4.2: Endpoint A has healthy binding -> reassigned to unbound Endpoint B -> B gets 新单
        self.path.unlink(missing_ok=True)
        self.take_notices(self.fm_inbox)
        self.take_notices(self.agy_inbox)
        self.take_notices(self.claude_inbox)
        self.issues = []
        self.comments = {"1339": []}
        self.add_issue(2402, endpoint=ep_a, when="2026-11-28T07:00:00Z")
        self.add_comment(2402, 24021, self.valid_binding(ep_a, status="进行中"), when="2026-11-28T07:01:00Z")
        self.run_tick("2026-11-28T07:02:00Z")
        self.reassign_issue(2402, ep_b, version="v2", when="2026-11-28T07:05:00Z")
        self.run_tick("2026-11-28T07:06:00Z")
        notices_b = self.take_notices(self.claude_inbox)
        self.assertEqual(len(notices_b), 1)
        self.assertIn("新单", notices_b[0])
        self.assertIn("#2402", notices_b[0])

        # Scenario 4.3: Endpoint A binding is BROKEN -> reassigned to unbound Endpoint B -> B gets 新单, no FM broken alert for B
        self.path.unlink(missing_ok=True)
        self.take_notices(self.fm_inbox)
        self.take_notices(self.agy_inbox)
        self.take_notices(self.claude_inbox)
        self.issues = []
        self.comments = {"1339": []}
        self.add_issue(2403, endpoint=ep_a, when="2026-11-28T07:00:00Z")
        self.add_comment(2403, 24031, self.valid_binding(ep_a, status="进行中"), when="2026-11-28T07:01:00Z")
        self.run_tick("2026-11-28T07:02:00Z")
        self.edit_comment(2403, 24031, "工程师｜Antigravity｜`eng-1344`\n\x07gent-waker-binding\n{}", when="2026-11-28T07:03:00Z")
        self.run_tick("2026-11-28T07:04:00Z")
        self.assertEqual(len(self.take_notices(self.fm_inbox)), 1)
        self.reassign_issue(2403, ep_b, version="v2", when="2026-11-28T07:05:00Z")
        self.run_tick("2026-11-28T07:06:00Z")
        notices_b = self.take_notices(self.claude_inbox)
        self.assertEqual(len(notices_b), 1)
        self.assertIn("新单", notices_b[0])
        self.assertIn("#2403", notices_b[0])
        self.assertEqual(self.take_notices(self.fm_inbox), [])

        # Scenario R6: Never had valid binding, first binding written malformed -> manager gets 未绑定提醒, FM gets no 绑定损坏
        self.path.unlink(missing_ok=True)
        self.take_notices(self.fm_inbox)
        self.take_notices(self.agy_inbox)
        self.issues = []
        self.comments = {"1339": []}
        self.add_issue(2404, endpoint=ep_a, when="2026-11-28T07:00:00Z")
        self.add_comment(
            2404, 24041,
            "组长｜Antigravity｜`22222222-2222-2222-2222-222222222222`\n【组长 · #2404 已建工程师会话】",
            when="2026-11-28T07:01:00Z",
        )
        self.run_tick("2026-11-28T07:02:00Z")
        self.add_comment(2404, 24042, "工程师｜Antigravity｜`eng-new`\n```agent-waker-binding\n{broken\n```", when="2026-11-28T07:03:00Z")
        self.run_tick("2026-11-28T07:35:00Z")
        fm_notices = self.take_notices(self.fm_inbox)
        self.assertTrue(all("绑定损坏（" not in n for n in fm_notices))
        agy_notices = self.take_notices(self.agy_inbox)
        self.assertEqual(len(agy_notices), 1)
        self.assertIn("未绑定提醒", agy_notices[0])

        # Scenario R8 + legacy state.json: upgrading from old state.json without bound/binding_comment fields
        # does not error, falls back to unbound reminder when already broken, and tracks breakage once bound.
        self.take_notices(self.fm_inbox)
        self.take_notices(self.agy_inbox)
        self.issues = []
        self.comments = {"1339": []}
        self.add_issue(2405, endpoint=ep_a, when="2026-11-28T07:00:00Z")
        self.add_comment(
            2405, 24051,
            "组长｜Antigravity｜`22222222-2222-2222-2222-222222222222`\n【组长 · #2405 已建工程师会话】",
            when="2026-11-28T07:01:00Z",
        )
        self.add_comment(2405, 24052, "工程师｜Antigravity｜`eng-old`\n```agent-waker-binding\n{broken\n```", when="2026-11-28T07:02:00Z")
        legacy_state = {
            "first_mate": {
                "baseline": {
                    "on_duty": self.FM_SESSION,
                    "issues": {
                        "1339": {"comments": {}, "last_comment_at": "", "running_session": None},
                        "2405": {
                            "comments": {
                                "24050": ["2026-11-28T07:00:00Z", True, None],
                                "24051": ["2026-11-28T07:01:00Z", True, None, False],
                                "24052": ["2026-11-28T07:02:00Z", True, None, True],
                            },
                            "last_comment_at": "2026-11-28T07:02:00Z",
                            "running_session": None,
                        },
                    },
                }
            },
            "antigravity": {
                "baseline": {
                    "format": watch.MANAGER_FORMAT,
                    "issues": {
                        "2405": {
                            "triggers": {"unbound:v1": ["2026-11-28T07:00:00Z", "新单（派单 v1，没有本执行端的绑定）"]},
                            "others": {},
                            "replies": {},
                            "info": {"version": "v1", "status": None, "session": None, "record": []},
                            "running_session": None,
                            "last_comment_at": "2026-11-28T07:02:00Z",
                        }
                    },
                    "duty_comments": {},
                    "left": {},
                }
            },
        }
        self.path.write_text(json.dumps(legacy_state, ensure_ascii=False), encoding="utf-8")
        self.run_tick("2026-11-28T07:35:00Z")
        self.assertEqual(self.take_notices(self.fm_inbox), [])
        agy_notices = self.take_notices(self.agy_inbox)
        self.assertEqual(len(agy_notices), 1)
        self.assertIn("未绑定提醒", agy_notices[0])

        # Once the legacy-upgraded issue gets a valid binding and later breaks, alerts & suppression activate.
        self.edit_comment(2405, 24052, self.valid_binding(ep_a, status="进行中"), when="2026-11-28T07:36:00Z")
        self.run_tick("2026-11-28T07:37:00Z")
        self.take_notices(self.fm_inbox)
        self.take_notices(self.agy_inbox)
        self.edit_comment(2405, 24052, "工程师｜Antigravity｜`eng-old`\n```agent-waker-binding\n{broken_again\n```", when="2026-11-28T07:40:00Z")
        self.run_tick("2026-11-28T07:41:00Z")
        fm_after = self.take_notices(self.fm_inbox)
        self.assertEqual(len(fm_after), 1)
        self.assertIn("绑定损坏（评论 24052", fm_after[0])
        self.assertEqual(self.take_notices(self.agy_inbox), [])

    def test_malformed_issue_is_isolated_from_other_issues_and_routes(self):
        """A5 + R7: broken binding on one issue does not affect normal comments or other routes in the same tick."""
        ep_a = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        ep_b = watch.ROUTE_CONFIGS["claude"]["endpoint"]
        self.add_issue(2501, endpoint=ep_a, when="2026-11-28T07:00:00Z")
        self.add_comment(2501, 25011, self.valid_binding(ep_a, status="进行中"), when="2026-11-28T07:01:00Z")
        self.add_issue(2502, endpoint=ep_b, when="2026-11-28T07:00:00Z")
        self.add_comment(2502, 25021, self.valid_binding(ep_b, status="进行中"), when="2026-11-28T07:01:00Z")
        self.run_tick("2026-11-28T07:02:00Z")
        self.take_notices(self.fm_inbox)
        self.take_notices(self.agy_inbox)
        self.take_notices(self.claude_inbox)

        # Same tick: #2501 binding breaks (malformed JSON), #2502 gets a new engineer comment & human comment.
        self.edit_comment(2501, 25011, "工程师｜Antigravity｜`eng-1344`\n```agent-waker-binding\n{broken\n```", when="2026-11-28T07:05:00Z")
        self.add_comment(2502, 25022, "工程师｜Claude｜`eng-b`\n【工程师 · #2502 进展】完成", when="2026-11-28T07:05:00Z")
        self.add_comment(2502, 25023, "负责人补充一条说明", when="2026-11-28T07:05:30Z")
        self.run_tick("2026-11-28T07:06:00Z")

        [fm_text] = self.take_notices(self.fm_inbox)
        self.assertIn("#2501", fm_text)
        self.assertIn("绑定损坏", fm_text)
        self.assertIn("25011", fm_text)
        self.assertIn("#2502", fm_text)
        self.assertIn("新评论", fm_text)
        self.assertEqual(self.take_notices(self.agy_inbox), [])
        [claude_text] = self.take_notices(self.claude_inbox)
        self.assertIn("#2502", claude_text)

    def test_legacy_track_label_isolated_with_malformed_binding(self):
        """A6: old-track issues (新流程纳管) never enter new-track snapshots even if binding is malformed."""
        ep = watch.ROUTE_CONFIGS["antigravity"]["endpoint"]
        self.add_issue(2601, endpoint=ep, labels=("新流程纳管",), when="2026-11-28T07:00:00Z")
        self.add_comment(2601, 26011, "工程师｜Antigravity｜`eng`\n```agent-waker-binding\n{broken\n```", when="2026-11-28T07:01:00Z")
        self.run_tick("2026-11-28T07:02:00Z")
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn("2601", state["first_mate"]["baseline"]["issues"])
        self.assertNotIn("2601", state["antigravity"]["baseline"]["issues"])


class MacPlatformSupportTest(ConfiguredBase):
    """#1347 P1/P2/P4: macOS desktop Codex discovery, POSIX gh fallback, PID guard, and flock."""

    def test_resolve_desktop_codex_macos_candidates_and_errors(self):
        primary = self.root / "ChatGPT.app" / "Contents" / "Resources" / "codex-cli" / "bin" / "codex"
        secondary = self.root / "Codex.app" / "Contents" / "Resources" / "codex"
        candidates = (primary, secondary)

        with self.assertRaisesRegex(RuntimeError, r"desktop codex"):
            watch.resolve_desktop_codex(os_name="posix", platform="darwin", macos_candidates=candidates)

        secondary.parent.mkdir(parents=True)
        secondary.write_text("#!/bin/sh\n", encoding="utf-8")
        self.assertEqual(
            watch.resolve_desktop_codex(os_name="posix", platform="darwin", macos_candidates=candidates),
            secondary,
        )

        primary.parent.mkdir(parents=True)
        primary.write_text("#!/bin/sh\n", encoding="utf-8")
        self.assertEqual(
            watch.resolve_desktop_codex(os_name="posix", platform="darwin", macos_candidates=candidates),
            primary,
        )

        with self.assertRaisesRegex(RuntimeError, r"desktop codex\.exe"):
            watch.resolve_desktop_codex(os_name="posix", platform="linux")

    def test_default_gh_posix_checks_homebrew_fallbacks(self):
        fake_brew_gh = self.root / "homebrew-gh"
        fake_brew_gh.write_text("#!/bin/sh\n", encoding="utf-8")
        missing_gh = self.root / "missing-gh"
        with (
            patch.object(watch.shutil, "which", return_value=None),
            patch.object(watch, "POSIX_GH_CANDIDATES", (missing_gh, fake_brew_gh)),
        ):
            self.assertEqual(watch.default_gh(os_name="posix"), fake_brew_gh)
        with (
            patch.object(watch.shutil, "which", return_value=None),
            patch.object(watch, "POSIX_GH_CANDIDATES", (missing_gh,)),
        ):
            self.assertEqual(watch.default_gh(os_name="posix"), "gh")

    @unittest.skipIf(os.name == "nt", "POSIX-only PID and flock behavior")
    def test_posix_waiter_alive_rejects_non_positive_and_dead_pids(self):
        inbox = self.root / "posix-waiter"
        inbox.mkdir()
        self.assertFalse(watch.claude_waiter_alive(inbox))

        (inbox / "waiter.pid").write_text(str(os.getpid()), encoding="utf-8")
        self.assertTrue(watch.claude_waiter_alive(inbox))

        for bad in ("0", "-1", "-999", "not-a-pid", ""):
            with self.subTest(pid=bad):
                (inbox / "waiter.pid").write_text(bad, encoding="utf-8")
                self.assertFalse(watch.claude_waiter_alive(inbox))

        # Spawn a short-lived process, reap it, and verify its PID is reported dead.
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        dead_pid = proc.pid
        proc.wait(timeout=10)
        (inbox / "waiter.pid").write_text(str(dead_pid), encoding="utf-8")
        self.assertFalse(watch.claude_waiter_alive(inbox))

    @unittest.skipIf(os.name == "nt", "POSIX-only flock behavior")
    def test_posix_file_lock_blocks_concurrent_watcher_cleanly(self):
        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps(self.cfg, ensure_ascii=False), encoding="utf-8")
        lock_path = self.root.resolve() / "watch.lock"
        with lock_path.open("a+b") as holder:
            watch._acquire_lock(holder)
            with lock_path.open("a+b") as contender:
                with self.assertRaises(OSError):
                    watch._acquire_lock(contender)
            with patch.object(watch, "tick") as tick_mock:
                watch.main(["--config", str(cfg_file)])
            tick_mock.assert_not_called()

    def test_missed_check_query_expands_tilde_in_gh_path(self):
        script = COLLAB_DIR / "missed-check-query.sh"
        bash = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            if git_bash.is_file():
                bash = str(git_bash)
        if not bash:
            self.skipTest("bash not available")
        fake_home = self.root / "fake-home"
        fake_bin = fake_home / "bin"
        fake_bin.mkdir(parents=True)
        fake_gh = fake_bin / "gh"
        fake_gh.write_text("#!/usr/bin/env bash\nprintf 'TILDE_GH:%s\\n' \"$1\"\n", encoding="utf-8", newline="\n")
        os.chmod(fake_gh, 0o755)
        cfg_file = self.root / "config-tilde.json"
        cfg_file.write_text(
            json.dumps({**self.cfg, "gh_path": "~/bin/gh"}, ensure_ascii=False),
            encoding="utf-8",
        )
        env = {**os.environ, "HOME": str(fake_home), "USERPROFILE": str(fake_home), "MACS_CONFIG": str(cfg_file)}
        env.pop("MACS_GH", None)
        res = subprocess.run([bash, str(script), "42"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=20)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("TILDE_GH:api", res.stdout)


class LockSkipLoggingTest(ConfiguredBase):
    """#1351 A1: a round skipped because another round holds watch.lock leaves a log line and stdout."""

    def run_main(self):
        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps(self.cfg, ensure_ascii=False), encoding="utf-8")
        with patch.object(watch, "tick") as tick_mock, patch("sys.stdout", new_callable=io.StringIO) as stdout:
            result = watch.main(["--config", str(cfg_file)])
        return result, tick_mock, stdout.getvalue()

    def test_busy_lock_skips_round_with_log_and_stdout(self):
        lock_path = self.root.resolve() / "watch.lock"
        with lock_path.open("a+b") as holder:
            watch._acquire_lock(holder)
            result, tick_mock, stdout = self.run_main()
        self.assertIsNone(result)
        tick_mock.assert_not_called()
        log_text = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertIn("跳过", log_text)
        self.assertIn("watcher is busy; this round was skipped", stdout)

    def test_busy_lock_skips_round_with_non_utf8_stdout(self):
        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps(self.cfg, ensure_ascii=False), encoding="utf-8")
        lock_path = self.root.resolve() / "watch.lock"
        with lock_path.open("a+b") as holder:
            watch._acquire_lock(holder)
            buffer = io.BytesIO()
            stream = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict")
            with patch.object(watch, "tick") as tick_mock, patch("sys.stdout", stream):
                result = watch.main(["--config", str(cfg_file)])
            stream.flush()
        self.assertIsNone(result)
        tick_mock.assert_not_called()
        self.assertIn(b"watcher is busy; this round was skipped", buffer.getvalue())

    def test_free_lock_runs_tick_without_skip_log(self):
        result, tick_mock, stdout = self.run_main()
        self.assertIsNone(result)
        tick_mock.assert_called_once()
        log_text = (self.root / "watch.log").read_text(encoding="utf-8")
        self.assertNotIn("跳过", log_text)
        self.assertEqual(stdout, "")


class IdleRoundLoggingTest(ConfiguredBase):
    """#1354 A1: a round with no enabled route and first_mate off still leaves one log line."""

    def all_routes_off(self):
        return {key: {**cfg, "enabled": False} for key, cfg in make_config(self.root)["routes"].items()}

    def run_main(self, cfg):
        cfg_file = self.root / "config.json"
        cfg_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        with patch.object(watch, "tick", wraps=watch.tick) as tick_mock:
            result = watch.main(["--config", str(cfg_file)])
        log = self.root / "watch.log"
        return result, tick_mock, log.read_text(encoding="utf-8") if log.exists() else ""

    def test_idle_round_logs_one_line_and_exits_zero(self):
        cfg = make_config(self.root, first_mate={"enabled": False}, routes=self.all_routes_off())
        result, tick_mock, log_text = self.run_main(cfg)
        self.assertIsNone(result)
        tick_mock.assert_called_once()
        self.assertIn("IDLE 没有启用的路线，大副通知也关着，这一轮什么都没检查", log_text)
        self.assertNotIn("ERROR", log_text)

    def test_enabled_route_round_has_no_idle_line(self):
        cfg = make_config(
            self.root,
            first_mate={"enabled": False},
            routes={"qoder": {"endpoint": "test-host-qoder", "delivery": "file_waiter", "software": "Qoder"}},
        )
        with (
            patch.object(watch, "github_pages", return_value=[]),
            patch.object(watch, "file_waiter_watchdog"),
            patch.object(watch, "post_escalations"),
        ):
            result, tick_mock, log_text = self.run_main(cfg)
        self.assertIsNone(result)
        tick_mock.assert_called_once()
        self.assertIn("BASELINE [qoder]", log_text)
        self.assertNotIn("IDLE", log_text)

    def test_first_mate_enabled_round_has_no_idle_line(self):
        cfg = make_config(self.root, routes=self.all_routes_off())
        duty_body = "## 当前在岗大副\n| 会话 ID |\n|---|\n| `local_fm` |\n"
        with (
            patch.object(watch, "github_pages", return_value=[]),
            patch.object(watch, "github_issue", return_value={"body": duty_body}),
            patch.object(watch, "post_escalations"),
        ):
            result, tick_mock, log_text = self.run_main(cfg)
        self.assertIsNone(result)
        tick_mock.assert_called_once()
        self.assertIn("[first_mate]", log_text)
        self.assertNotIn("IDLE", log_text)


class ShellWaitScriptsTest(unittest.TestCase):
    """#1347 P2/P4: shell wait scripts for Mac (LF endings, syntax, config data_dir, markers, dedup)."""

    EXPECTED_SCRIPTS = (
        "claude-wait.sh",
        "deepseek-wait.sh",
        "first-mate-wait.sh",
        "qoder-wait.sh",
        "qodercn-wait.sh",
    )

    def test_all_shell_wait_scripts_exist_with_lf_endings_and_valid_bash_syntax(self):
        bash = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            if git_bash.is_file():
                bash = str(git_bash)
        for name in self.EXPECTED_SCRIPTS:
            with self.subTest(script=name):
                path = COLLAB_DIR / name
                self.assertTrue(path.is_file(), f"missing {name}")
                raw = path.read_bytes()
                self.assertNotIn(b"\r\n", raw, f"{name} must use LF line endings")
                if bash:
                    res = subprocess.run([bash, "-n", str(path)], capture_output=True, text=True, timeout=15)
                    self.assertEqual(res.returncode, 0, f"{name}: {res.stderr}")

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "requires POSIX bash")
    def test_shell_wait_scripts_config_resolution_delivery_markers_and_dedup(self):
        bash = shutil.which("bash")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            install_dir = root / "install-custom"
            data_dir = root / "data-custom"
            install_dir.mkdir()
            (install_dir / "config.json").write_text(
                json.dumps({"data_dir": str(data_dir)}), encoding="utf-8"
            )

            # 1) first-mate-wait.sh rejects missing or invalid session ID
            fm_copy = install_dir / "first-mate-wait.sh"
            shutil.copy2(COLLAB_DIR / "first-mate-wait.sh", fm_copy)
            for bad_args in ([], ["bad session!"]):
                bad_res = subprocess.run([bash, str(fm_copy), *bad_args], capture_output=True, text=True, timeout=15)
                self.assertEqual(bad_res.returncode, 2, bad_res.stderr)

            # 2) first-mate-wait.sh and claude-wait.sh follow sibling config.json data_dir & write markers
            for script_name, subdir, extra_args in (
                ("first-mate-wait.sh", "first-mate", ["local_fm_mac"]),
                ("claude-wait.sh", "claude", []),
            ):
                script_copy = install_dir / script_name
                shutil.copy2(COLLAB_DIR / script_name, script_copy)
                inbox = data_dir / subdir
                inbox.mkdir(parents=True, exist_ok=True)
                (inbox / "notice-mac1.txt").write_text(f"通知-{subdir}\n", encoding="utf-8")
                env = {**os.environ, "CLAUDE_CODE_SESSION_ID": f"owner-{subdir}"}
                res = subprocess.run(
                    [bash, str(script_copy), *extra_args],
                    capture_output=True, text=True, encoding="utf-8", env=env, timeout=20,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn(f"通知-{subdir}", res.stdout)
                self.assertTrue((inbox / "delivered" / "notice-mac1.txt").exists())
                self.assertFalse((inbox / "waiter.pid").exists())
                self.assertEqual((inbox / "owner.txt").read_text(encoding="utf-8").strip(), f"owner-{subdir}")

            self.assertEqual((data_dir / "first-mate" / "session.txt").read_text(encoding="utf-8").strip(), "local_fm_mac")

            # 3) file_waiter scripts write waiter-started.txt and deliver notices
            for script_name, subdir in (
                ("deepseek-wait.sh", "deepseek"),
                ("qoder-wait.sh", "qoder"),
                ("qodercn-wait.sh", "qodercn"),
            ):
                script_copy = install_dir / script_name
                shutil.copy2(COLLAB_DIR / script_name, script_copy)
                inbox = data_dir / subdir
                inbox.mkdir(parents=True, exist_ok=True)
                (inbox / "notice-mac2.txt").write_text(f"通知-{subdir}\n", encoding="utf-8")
                res = subprocess.run(
                    [bash, str(script_copy)],
                    capture_output=True, text=True, encoding="utf-8", timeout=20,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn(f"通知-{subdir}", res.stdout)
                self.assertIn("run_in_background=true", res.stdout)
                self.assertTrue((inbox / "delivered" / "notice-mac2.txt").exists())
                self.assertTrue((inbox / "waiter-started.txt").exists())
                self.assertFalse((inbox / "waiter.pid").exists())

            # 4) Fallback to script directory when no sibling config.json exists
            standalone = root / "standalone-dir"
            standalone.mkdir()
            standalone_script = standalone / "claude-wait.sh"
            shutil.copy2(COLLAB_DIR / "claude-wait.sh", standalone_script)
            standalone_inbox = standalone / "claude"
            standalone_inbox.mkdir(parents=True)
            (standalone_inbox / "notice-local1.txt").write_text("同目录通知\n", encoding="utf-8")
            res = subprocess.run(
                [bash, str(standalone_script)],
                capture_output=True, text=True, encoding="utf-8", timeout=20,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("同目录通知", res.stdout)
            self.assertTrue((standalone_inbox / "delivered" / "notice-local1.txt").exists())

            # 5) Duplicate running waiter exits 0 without removing the live waiter's waiter.pid
            dedup_dir = root / "dedup-dir"
            dedup_dir.mkdir()
            dedup_script = dedup_dir / "qoder-wait.sh"
            shutil.copy2(COLLAB_DIR / "qoder-wait.sh", dedup_script)
            dedup_inbox = dedup_dir / "qoder"
            proc = subprocess.Popen(
                [bash, str(dedup_script)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            )
            try:
                pid_file = dedup_inbox / "waiter.pid"
                import time
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not pid_file.exists():
                    time.sleep(0.05)
                self.assertTrue(pid_file.exists(), "first waiter did not write waiter.pid")
                first_pid = pid_file.read_text(encoding="utf-8").strip()
                self.assertEqual(first_pid, str(proc.pid))

                dup = subprocess.run(
                    [bash, str(dedup_script)],
                    capture_output=True, text=True, encoding="utf-8",
                    env={**os.environ, "COLUMNS": "10"}, timeout=10,
                )
                self.assertEqual(dup.returncode, 0, dup.stderr)
                self.assertIn("已有等待进程", dup.stdout)
                self.assertTrue(pid_file.exists(), "duplicate exit must not remove active waiter.pid")
                self.assertEqual(pid_file.read_text(encoding="utf-8").strip(), first_pid)

                # Drop a notice atomically (.tmp -> rename) to wake and finish the first waiter cleanly
                tmp_notice = dedup_inbox / ".notice-wake.txt.tmp"
                tmp_notice.write_text("唤醒内容\n", encoding="utf-8")
                os.replace(tmp_notice, dedup_inbox / "notice-wake.txt")
                out, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, err)
                self.assertIn("唤醒内容", out)
                self.assertTrue((dedup_inbox / "delivered" / "notice-wake.txt").exists())
                self.assertFalse(pid_file.exists())
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)

            # 6) F7: first-mate-wait.sh empty session.txt prints '-' without quotes on duplicate exit
            fm_dedup_dir = root / "fm-dedup-dir"
            fm_dedup_dir.mkdir()
            fm_dedup_script = fm_dedup_dir / "first-mate-wait.sh"
            shutil.copy2(COLLAB_DIR / "first-mate-wait.sh", fm_dedup_script)
            fm_inbox = fm_dedup_dir / "first-mate"
            fm_proc = subprocess.Popen(
                [bash, str(fm_dedup_script), "local_fm_live"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            )
            try:
                fm_pid_file = fm_inbox / "waiter.pid"
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not fm_pid_file.exists():
                    time.sleep(0.05)
                self.assertTrue(fm_pid_file.exists())
                (fm_inbox / "session.txt").write_text("", encoding="utf-8")
                fm_dup = subprocess.run(
                    [bash, str(fm_dedup_script), "local_fm_other"],
                    capture_output=True, text=True, encoding="utf-8",
                    env={**os.environ, "COLUMNS": "10"}, timeout=10,
                )
                self.assertEqual(fm_dup.returncode, 0, fm_dup.stderr)
                self.assertIn("登记会话 -）", fm_dup.stdout)
                self.assertNotIn("'-'", fm_dup.stdout)
                # F4: if waiter.pid was overwritten by another PID before exit, exiting waiter keeps it
                fm_pid_file.write_text("999999", encoding="utf-8")
                tmp_fm = fm_inbox / ".notice-fm-wake.txt.tmp"
                tmp_fm.write_text("大副唤醒\n", encoding="utf-8")
                os.replace(tmp_fm, fm_inbox / "notice-fm-wake.txt")
                _, fm_err = fm_proc.communicate(timeout=10)
                self.assertEqual(fm_proc.returncode, 0, fm_err)
                self.assertEqual(fm_pid_file.read_text(encoding="utf-8").strip(), "999999")
            finally:
                if fm_proc.poll() is None:
                    fm_proc.terminate()
                    fm_proc.wait(timeout=5)


@unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "requires POSIX bash")
class ClaudeShellWaitSessionIdTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.script = self.root / "claude-wait.sh"
        shutil.copy2(COLLAB_DIR / self.script.name, self.script)
        self.data_dir = self.root / "test data"
        self.inbox = self.data_dir / "claude"
        self.inbox.mkdir(parents=True)
        self.session_file = self.inbox / "session.txt"

    def run_waiter(self, *args):
        notice = self.inbox / "notice-session.txt"
        notice.write_text("组长通知\n", encoding="utf-8")
        result = subprocess.run(
            [shutil.which("bash"), str(self.script), *args],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=10,
            env={**os.environ, "CLAUDE_CODE_SESSION_ID": "owner-claude"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("组长通知", result.stdout)
        self.assertTrue((self.inbox / "delivered" / notice.name).is_file())
        self.assertFalse((self.inbox / "waiter.pid").exists())
        self.assertEqual((self.inbox / "owner.txt").read_bytes(), b"owner-claude")
        return result.stdout

    def test_session_id_after_data_dir(self):
        output = self.run_waiter(str(self.data_dir), "--session-id", "local_dispatcher")
        self.assertTrue(self.session_file.is_file(), "session.txt not written")
        self.assertEqual(self.session_file.read_bytes(), b"local_dispatcher")
        self.assertIn("--session-id local_dispatcher", output)

    def test_session_id_before_data_dir(self):
        self.run_waiter("--session-id", "local_dispatcher", str(self.data_dir))
        self.assertEqual(self.session_file.read_bytes(), b"local_dispatcher")

    def test_session_id_with_default_data_dir(self):
        (self.root / "config.json").write_text(
            json.dumps({"data_dir": str(self.data_dir)}), encoding="utf-8"
        )
        self.run_waiter("--session-id", "local_dispatcher")
        self.assertEqual(self.session_file.read_bytes(), b"local_dispatcher")

    def test_omitted_session_id_leaves_registration_alone(self):
        output = self.run_waiter(str(self.data_dir))
        self.assertFalse(self.session_file.exists())
        self.assertNotIn("--session-id", output)

        self.session_file.write_bytes(b"local_previous_dispatcher")
        self.run_waiter(str(self.data_dir))
        self.assertEqual(self.session_file.read_bytes(), b"local_previous_dispatcher")

    def test_missing_or_invalid_session_id_exits(self):
        for args in (["--session-id"], [str(self.data_dir), "--session-id", "bad id"]):
            with self.subTest(args=args):
                result = subprocess.run(
                    [shutil.which("bash"), str(self.script), *args],
                    cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("session_id", result.stderr)
                self.assertFalse(self.session_file.exists())


if __name__ == "__main__":
    unittest.main()
