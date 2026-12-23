"""TDD tests for #1359 S1b (M3 / D1 / D5): all 10 wait scripts preserve literal DataDir/data_dir and coexist with multi-project relay."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import unittest

COLLAB_DIR = Path(__file__).resolve().parents[1]
RELAY_MAIN = COLLAB_DIR / "antigravity-sidecar" / "sidecars" / "collab_relay" / "main.mjs"

PS1_SCRIPTS = (
    ("first-mate-wait.ps1", "first-mate", ["-SessionId", "local_fm_datadir"]),
    ("claude-wait.ps1", "claude", ["-SessionId", "local_disp_datadir"]),
    ("claude-wait.ps1", "claude", []),
    ("deepseek-wait.ps1", "deepseek", []),
    ("qoder-wait.ps1", "qoder", []),
    ("qodercn-wait.ps1", "qodercn", []),
)

SH_SCRIPTS = (
    ("first-mate-wait.sh", "first-mate", ["local_fm_datadir"], "after"),
    ("claude-wait.sh", "claude", ["--session-id", "local_disp_datadir"], "after"),
    ("claude-wait.sh", "claude", [], "only"),
    ("deepseek-wait.sh", "deepseek", [], "only"),
    ("qoder-wait.sh", "qoder", [], "only"),
    ("qodercn-wait.sh", "qodercn", [], "only"),
)


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "requires Windows pwsh")
class PowerShellWaitRestartDataDirTest(unittest.TestCase):
    def _run_ps1(self, script_name: str, inbox_sub: str, extra_args: list[str], *, explicit_dir: bool, dir_name: str = "project $beta dir"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            install_dir = root / "install"
            install_dir.mkdir()
            script_copy = install_dir / script_name
            shutil.copy2(COLLAB_DIR / script_name, script_copy)

            data_dir = root / dir_name
            inbox = data_dir / inbox_sub
            inbox.mkdir(parents=True)
            notice_text = (
                "收件大副：local_fm_datadir\n测试通知\n"
                if script_name == "first-mate-wait.ps1"
                else "测试通知\n"
            )
            (inbox / "notice-m3.txt").write_text(notice_text, encoding="utf-8")

            cmd = ["pwsh", "-NoProfile", "-File", str(script_copy), *extra_args]
            if explicit_dir:
                cmd.extend(["-DataDir", str(data_dir)])
            else:
                (install_dir / "config.json").write_text(
                    json.dumps({"data_dir": str(data_dir)}), encoding="utf-8"
                )
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=20)
            self.assertEqual(res.returncode, 0, res.stderr)
            return res.stdout, str(data_dir)

    def test_explicit_datadir_is_preserved_literally_and_reparses_in_pwsh_and_omitted_stays_clean(self):
        # D5: cover spaces, literal $beta, ASCII ', AND PowerShell curly single quotes (’ U+2019, ‘ U+2018)
        tricky_dir = "Project\u2019s \u2018$beta's dir"
        for script_name, inbox_sub, extra_args in PS1_SCRIPTS:
            with self.subTest(script=script_name, extra_args=extra_args):
                out_explicit, data_dir_str = self._run_ps1(
                    script_name, inbox_sub, extra_args, explicit_dir=True, dir_name=tricky_dir
                )
                # Extract the actual printed restart command after '重新运行：' / '运行 ' and parse via PowerShell AST
                restart_line = [ln for ln in out_explicit.splitlines() if "（监听程序通知；" in ln][-1]
                cmd_match = re.search(r"(?:重新运行：|运行 )(.+)）\s*$", restart_line)
                self.assertIsNotNone(cmd_match, f"could not locate restart command in: {restart_line}")
                printed_cmd = cmd_match.group(1)
                ast_probe = (
                    "[Console]::InputEncoding = [Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                    "$cmd = [Console]::In.ReadToEnd(); "
                    "$tokens = $null; $errs = $null; "
                    "$ast = [Management.Automation.Language.Parser]::ParseInput($cmd, [ref]$tokens, [ref]$errs); "
                    "if ($errs.Count -gt 0) { throw ('PARSE_ERR: ' + ($errs | ForEach-Object Message) -join '; ') }; "
                    "$cmdAst = $ast.Find({ param($n) $n -is [Management.Automation.Language.CommandAst] }, $true); "
                    "$elems = $cmdAst.CommandElements; "
                    "$idx = -1; "
                    "for ($i = 0; $i -lt $elems.Count; $i++) { "
                    "  if ($elems[$i] -is [Management.Automation.Language.CommandParameterAst] -and $elems[$i].ParameterName -eq 'DataDir') { $idx = $i + 1; break } "
                    "}; "
                    "if ($idx -lt 0 -or $idx -ge $elems.Count) { throw 'NO_DATADIR_ARG' }; "
                    "$beta = 'EXPANDED'; "
                    "Write-Output (Invoke-Expression $elems[$idx].Extent.Text)"
                )
                eval_res = subprocess.run(
                    ["pwsh", "-NoProfile", "-Command", ast_probe],
                    input=printed_cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=15,
                )
                self.assertEqual(eval_res.returncode, 0, f"{printed_cmd}\n{eval_res.stderr}")
                self.assertEqual(eval_res.stdout.strip(), data_dir_str)

                out_default, _ = self._run_ps1(
                    script_name, inbox_sub, extra_args, explicit_dir=False
                )
                self.assertNotIn("-DataDir", out_default)

    @unittest.skipUnless(shutil.which("node"), "requires node")
    def test_claude_first_mate_wait_coexists_with_live_multiproject_relay_sidecar(self):
        """D1 (P1): live MACS_RELAY_CONFIG sidecar writes first-mate/relay.pid and never blocks first-mate-wait.ps1."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cfg = {
                "data_dir": str(root),
                "host_name": "test-host",
                "projects": [
                    {
                        "name": "alpha",
                        "data_dir": ".",
                        "repository": "example/repo-alpha",
                        "duty_issue": 10,
                        "managed_label": "新轨",
                        "first_mate": {"enabled": True},
                        "routes": {
                            "antigravity": {
                                "endpoint": "test-host-antigravity",
                                "delivery": "antigravity_relay",
                                "session_id": "11111111-aaaa-4aaa-8aaa-111111111111",
                            }
                        },
                    }
                ],
            }
            cfg_file = root / "config.json"
            cfg_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

            env = {**os.environ, "MACS_RELAY_CONFIG": str(cfg_file)}
            env.pop("MACS_NOTICE_INBOX", None)
            sidecar = subprocess.Popen(
                ["node", str(RELAY_MAIN)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                env=env,
            )
            try:
                relay_pid = root / "first-mate" / "relay.pid"
                disp_pid = root / "antigravity" / "waiter.pid"
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and not (relay_pid.is_file() and disp_pid.is_file()):
                    if sidecar.poll() is not None:
                        _, err = sidecar.communicate(timeout=5)
                        self.fail(f"sidecar exited early ({sidecar.returncode}): {err}")
                    time.sleep(0.05)
                self.assertTrue(relay_pid.is_file(), "sidecar must write first-mate/relay.pid")
                self.assertEqual(relay_pid.read_text(encoding="utf-8").strip(), str(sidecar.pid))
                self.assertFalse((root / "first-mate" / "waiter.pid").exists(), "sidecar must not write first-mate/waiter.pid")

                # Plant a Claude first-mate notice (antigravity-session.txt absent) and run first-mate-wait.ps1
                fm_inbox = root / "first-mate"
                notice = fm_inbox / "notice-coexist.txt"
                notice.write_text("收件大副：local_fm_coexist\n共存测试通知\n", encoding="utf-8")

                wait_res = subprocess.run(
                    [
                        "pwsh", "-NoProfile", "-File", str(COLLAB_DIR / "first-mate-wait.ps1"),
                        "-SessionId", "local_fm_coexist",
                        "-DataDir", str(root),
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=20,
                )
                self.assertEqual(wait_res.returncode, 0, wait_res.stderr)
                self.assertNotIn("已有等待进程", wait_res.stdout)
                self.assertIn("共存测试通知", wait_res.stdout)
                self.assertTrue((fm_inbox / "delivered" / notice.name).is_file())
                self.assertEqual((fm_inbox / "session.txt").read_text(encoding="utf-8").strip(), "local_fm_coexist")
                self.assertTrue(relay_pid.is_file(), "first-mate-wait.ps1 must leave first-mate/relay.pid intact")
            finally:
                if sidecar.poll() is None:
                    sidecar.terminate()
                try:
                    sidecar.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    sidecar.kill()
                    sidecar.communicate(timeout=5)


class ShellWaitRestartDataDirTest(unittest.TestCase):
    def test_all_shell_scripts_lf_and_syntax(self):
        bash = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            if git_bash.is_file():
                bash = str(git_bash)
        for name in ("first-mate-wait.sh", "claude-wait.sh", "deepseek-wait.sh", "qoder-wait.sh", "qodercn-wait.sh"):
            with self.subTest(script=name):
                path = COLLAB_DIR / name
                raw = path.read_bytes()
                self.assertNotIn(b"\r\n", raw, f"{name} must use LF line endings")
                if bash:
                    res = subprocess.run([bash, "-n", str(path)], capture_output=True, text=True, timeout=15)
                    self.assertEqual(res.returncode, 0, res.stderr)

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "requires POSIX bash")
    def test_explicit_data_dir_is_preserved_in_shell_restart_command(self):
        bash = shutil.which("bash")
        for script_name, inbox_sub, extra_args, mode in SH_SCRIPTS:
            with self.subTest(script=script_name, extra_args=extra_args):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp).resolve()
                    install_dir = root / "install"
                    install_dir.mkdir()
                    script_copy = install_dir / script_name
                    shutil.copy2(COLLAB_DIR / script_name, script_copy)

                    data_dir = root / "project beta"
                    inbox = data_dir / inbox_sub
                    inbox.mkdir(parents=True)
                    notice_text = (
                        "收件大副：local_fm_datadir\n测试通知\n"
                        if script_name == "first-mate-wait.sh"
                        else "测试通知\n"
                    )
                    (inbox / "notice-m3.txt").write_text(notice_text, encoding="utf-8")

                    explicit_cmd = [bash, str(script_copy), *extra_args, str(data_dir)]
                    res_explicit = subprocess.run(
                        explicit_cmd, capture_output=True, text=True, encoding="utf-8", timeout=20
                    )
                    self.assertEqual(res_explicit.returncode, 0, res_explicit.stderr)
                    self.assertIn("project\\ beta", res_explicit.stdout)

                    # Default (via sibling config.json, no explicit data_dir) leaves restart line unchanged
                    (install_dir / "config.json").write_text(
                        json.dumps({"data_dir": str(data_dir)}), encoding="utf-8"
                    )
                    (inbox / "notice-m3-default.txt").write_text(notice_text, encoding="utf-8")
                    default_cmd = [bash, str(script_copy), *extra_args]
                    res_default = subprocess.run(
                        default_cmd, capture_output=True, text=True, encoding="utf-8", timeout=20
                    )
                    self.assertEqual(res_default.returncode, 0, res_default.stderr)
                    self.assertNotIn("project", res_default.stdout)


if __name__ == "__main__":
    unittest.main()
