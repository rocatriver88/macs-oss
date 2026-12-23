"""MACS CI 守卫脚本单元测试（generate_rule_manifest / check_rule_manifest / check_links / run_guards）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CI_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CI_DIR.parents[1]
if str(CI_DIR) not in sys.path:
    sys.path.insert(0, str(CI_DIR))

import check_links
import check_rule_manifest
import generate_rule_manifest
import run_guards

SAMPLE_SHA = "0123456789abcdef0123456789abcdef01234567"


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


def _git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


class TestRuleManifestAndGuards(unittest.TestCase):
    def _make_sample_repo(self, root: Path, *, origin_repo: bool = False) -> None:
        _write(root / "AGENTS.md", "# AGENTS\n\n见 [规则](rule/common.md)。\n")
        _write(root / "rule" / "common.md", "# 通用规则\n\n## 名词\n")
        _write(root / "rule" / "roles" / "engineer.md", "# 工程师\n\n见 [common](../common.md#名词)。\n")
        _write(
            root / "rule" / "project" / "README.md",
            "# 项目层\n\n## Slot 11：旧路径兼容入口\n\n- 无\n",
        )
        _write(root / "rule" / "project" / "decisions.md", "# 生效决策\n\n## D-1451\n")
        manifest = generate_rule_manifest.build_origin_manifest(root)
        if not origin_repo:
            manifest["source_commit"] = SAMPLE_SHA
        _write(root / "rule" / "manifest.json", generate_rule_manifest.serialize_manifest(manifest))

    def test_origin_manifest_uses_origin_marker_and_excludes_project_and_self(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root, origin_repo=True)
            m1 = generate_rule_manifest.serialize_manifest(
                generate_rule_manifest.build_origin_manifest(root)
            )
            m2 = generate_rule_manifest.serialize_manifest(
                generate_rule_manifest.build_origin_manifest(root)
            )
            self.assertEqual(m1, m2)
            parsed = json.loads(m1)
            self.assertEqual(parsed["source_commit"], generate_rule_manifest.ORIGIN_MARKER)
            self.assertEqual(sorted(parsed["files"]), ["rule/common.md", "rule/roles/engineer.md"])
            self.assertNotIn("rule/manifest.json", parsed["files"])
            self.assertNotIn("rule/project/README.md", parsed["files"])

            # 原件模式通过，下游模式拒绝“本仓库原件”
            self.assertEqual(check_rule_manifest.check_manifest(root, origin_repo=True), [])
            errors = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(any("source_commit" in e for e in errors), errors)

    def test_downstream_export_reads_fixed_git_commit_and_rejects_bad_or_empty_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _git(root, "init", "-b", "main")
            _git(root, "config", "user.name", "test")
            _git(root, "config", "user.email", "test@example.com")

            # 提交 1：仅有 README，不含 rule/
            _write(root / "README.md", "# MACS\n")
            _git(root, "add", "README.md")
            _git(root, "commit", "-m", "init")
            empty_sha = _git(root, "rev-parse", "HEAD")

            # 提交 2：含通用规则
            _write(root / "rule" / "common.md", "# 通用规则 v1\n")
            _write(root / "rule" / "project" / "README.md", "# 项目层\n")
            _git(root, "add", "-A")
            _git(root, "commit", "-m", "add rules")
            rules_sha = _git(root, "rev-parse", "HEAD")

            # 工作树之后发生未提交改动，导出固定提交时必须取提交里的内容而非工作树脏内容
            _write(root / "rule" / "common.md", "# 通用规则未提交脏改动\n")

            out = root / "out" / "manifest.json"
            for bad in ("本仓库原件", "origin", "not-a-sha", "A" * 40, empty_sha):
                rc = generate_rule_manifest.main(
                    ["--root", str(root), "--source-commit", bad, "--output", str(out)]
                )
                self.assertEqual(rc, 1)
                self.assertFalse(out.exists(), f"should not write manifest for {bad!r}")

            rc = generate_rule_manifest.main(
                ["--root", str(root), "--source-commit", rules_sha, "--output", str(out)]
            )
            self.assertEqual(rc, 0)
            exported = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(exported["source_commit"], rules_sha)
            self.assertEqual(
                exported["files"]["rule/common.md"],
                generate_rule_manifest.sha256_bytes(b"# \xe9\x80\x9a\xe7\x94\xa8\xe8\xa7\x84\xe5\x88\x99 v1\n"),
            )
            self.assertNotIn("rule/project/README.md", exported["files"])

    def test_downstream_check_pass_and_tamper_or_extra_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root, origin_repo=False)
            self.assertEqual(check_rule_manifest.check_manifest(root, origin_repo=False), [])

            # 篡改通用规则 1 个字 -> 必须失败
            _write(root / "rule" / "common.md", "# 通用规则！\n\n## 名词\n")
            errors = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(any("哈希不一致" in e and "rule/common.md" in e for e in errors), errors)

            # 清单外多余文件 -> 必须失败
            _write(root / "rule" / "common.md", "# 通用规则\n\n## 名词\n")
            _write(root / "rule" / "extra.md", "# 偷加的文件\n")
            errors_extra = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("清单外文件" in e and "rule/extra.md" in e for e in errors_extra),
                errors_extra,
            )

            # 清单 source_repo 篡改 -> 必须失败（精确比对 rocatriver88/macs-oss）
            _write(root / "rule" / "common.md", "# 通用规则\n\n## 名词\n")
            (root / "rule" / "extra.md").unlink()
            mp = root / "rule" / "manifest.json"
            data = json.loads(mp.read_text(encoding="utf-8"))
            data["source_repo"] = "example/other"
            _write(mp, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            errors_repo = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("source_repo 不匹配" in e for e in errors_repo),
                errors_repo,
            )

    def test_slot11_fixed_sentence_grammar_and_counterexamples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root, origin_repo=False)
            # 普通文本列表登记（不强制反引号）
            _write(
                root / "rule" / "project" / "README.md",
                "# 项目层\n\n## Slot 11：旧路径兼容入口\n\n- rule/decisions.md\n",
            )
            # 1) 合法固定句式（含可选固定锚点指引），且目标与锚点均存在 -> 通过
            _write(
                root / "rule" / "decisions.md",
                "本文件已迁到 `rule/project/decisions.md`，现行内容以那里为准。"
                "（原 D-1451 锚点见 `rule/project/decisions.md#d-1451`。）\n",
            )
            self.assertEqual(check_rule_manifest.check_manifest(root, origin_repo=False), [])

            # 2) 合法无锚点指引固定句式 -> 通过
            _write(
                root / "rule" / "decisions.md",
                "本文件已迁到 `rule/project/decisions.md`，现行内容以那里为准。\n",
            )
            self.assertEqual(check_rule_manifest.check_manifest(root, origin_repo=False), [])

            # 3) 反例：指向不存在的目标文件 -> 失败
            _write(
                root / "rule" / "decisions.md",
                "本文件已迁到 `rule/project/decision.md`，现行内容以那里为准。\n",
            )
            errors_missing = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("目标文件不存在" in e and "rule/decisions.md" in e for e in errors_missing),
                errors_missing,
            )

            # 4) 反例：同一行指向句后再追加一句规则 -> 必须拦截
            _write(
                root / "rule" / "decisions.md",
                "本文件已迁到 `rule/project/decisions.md`，现行内容以那里为准。所有生产写入由大副直接批准。\n",
            )
            errors_append = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("不匹配固定指向句式" in e and "rule/decisions.md" in e for e in errors_append),
                errors_append,
            )

            # 4b) 反例：在可选锚点提示标签中夹带规则正文 -> 必须拦截
            _write(
                root / "rule" / "decisions.md",
                "本文件已迁到 `rule/project/decisions.md`，现行内容以那里为准。"
                "（须先人工签字。原 D-1451 锚点见 `rule/project/decisions.md#d-1451`。）\n",
            )
            errors_hint_smuggle = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("不匹配固定指向句式" in e and "rule/decisions.md" in e for e in errors_hint_smuggle),
                errors_hint_smuggle,
            )

            # 4c) 反例：可选锚点在目标文件中不存在 -> 必须拦截
            _write(
                root / "rule" / "decisions.md",
                "本文件已迁到 `rule/project/decisions.md`，现行内容以那里为准。"
                "（原 D-1451 锚点见 `rule/project/decisions.md#missing-anchor`。）\n",
            )
            errors_bad_anchor = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("锚点不存在" in e and "rule/decisions.md" in e for e in errors_bad_anchor),
                errors_bad_anchor,
            )

            # 4d) 反例：可选锚点指向不同项目文件 -> 必须拦截
            _write(
                root / "rule" / "decisions.md",
                "本文件已迁到 `rule/project/decisions.md`，现行内容以那里为准。"
                "（原 D-1451 锚点见 `rule/project/README.md#项目层`。）\n",
            )
            errors_diff_target = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("主目标一致" in e and "rule/decisions.md" in e for e in errors_diff_target),
                errors_diff_target,
            )

            # 5) 反例：只写含项目路径的规则、没有迁移指向句 -> 必须拦截
            _write(
                root / "rule" / "decisions.md",
                "所有生产审批均以 `rule/project/decisions.md` 中的大副自批条款为准。\n",
            )
            errors_no_redirect = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("不匹配固定指向句式" in e and "rule/decisions.md" in e for e in errors_no_redirect),
                errors_no_redirect,
            )

            # 6) 反例：多行追加正文 -> 必须拦截
            _write(
                root / "rule" / "decisions.md",
                "本文件已迁到 `rule/project/decisions.md`，现行内容以那里为准。\n补充条款。\n",
            )
            errors_multiline = check_rule_manifest.check_manifest(root, origin_repo=False)
            self.assertTrue(
                any("不匹配固定指向句式" in e and "rule/decisions.md" in e for e in errors_multiline),
                errors_multiline,
            )

    def test_check_links_commonmark_escapes_multiline_anchors_and_code_spans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "rule" / "doc(1).md", "# 标题一\n\n## 重复节\n\n## 重复节\n")
            _write(root / "rule" / "rule(v2).md", "# 转义括号文件\n")
            _write(root / "rule" / "my doc.md", "# 空格文件\n")
            _write(
                root / "AGENTS.md",
                "# AGENTS\n\n"
                "合法括号文件：[a](rule/doc(1).md#标题一)\n"
                "合法重复锚点：[b](rule/doc(1).md#重复节-1)\n"
                "合法转义括号：[c](rule/rule\\(v2\\).md#转义括号文件)\n"
                "合法 URL 编码空格：[d](rule/my%20doc.md#空格文件)\n"
                "合法折行内联链接：[e](\n  rule/doc(1).md#标题一\n)\n"
                "忽略同行与跨行行内代码：`[fake](rule/missing.md)` 与 ``[fake2](\nmissing.md\n)``\n"
                "外部链接：[gh](https://github.com/rocatriver88/macs-oss)\n"
                "```markdown\n[ignored](does/not/exist.md)\n```\n\n"
                "[ref-ok]:\n  rule/rule\\(v2\\).md\n",
            )
            checked, broken = check_links.check_links(root)
            self.assertEqual(checked, 4)
            self.assertEqual(broken, [])

            # 反例 1：断锚点 -> 必须报断
            _write(root / "AGENTS.md", "# AGENTS\n\n断锚点：[bad](rule/doc(1).md#misspelled)\n")
            _, broken_anchor = check_links.check_links(root)
            self.assertEqual(
                broken_anchor,
                ["AGENTS.md -> rule/doc(1).md#misspelled (missing anchor #misspelled)"],
            )

            # 反例 2：折行到下一行的失效内联目标与参考式定义 -> 必须报断
            _write(
                root / "AGENTS.md",
                "# AGENTS\n\n"
                "折行断链：[bad-wrap](\n  rule/missing-wrap.md\n)\n\n"
                "[bad-ref]:\n  rule/missing-ref.md\n",
            )
            _, broken_wrap = check_links.check_links(root)
            self.assertEqual(
                broken_wrap,
                [
                    "AGENTS.md -> rule/missing-wrap.md",
                    "AGENTS.md -> rule/missing-ref.md",
                ],
            )

            # 反例 3：紧跟标题或分隔线（无空行）的参考式定义（缺锚点与缺文件） -> 必须报断
            _write(root / "rule" / "target.md", "# Existing section\n")
            _write(
                root / "AGENTS.md",
                "# Heading\n[broken-anchor]: rule/target.md#nonexistent\n\n[broken-anchor]\n",
            )
            _, broken_after_heading = check_links.check_links(root)
            self.assertEqual(
                broken_after_heading,
                ["AGENTS.md -> rule/target.md#nonexistent (missing anchor #nonexistent)"],
            )

            _write(
                root / "AGENTS.md",
                "Heading\n---\n[broken-file]: rule/missing-after-heading.md\n\n[broken-file]\n",
            )
            _, broken_file_after_setext = check_links.check_links(root)
            self.assertEqual(
                broken_file_after_setext,
                ["AGENTS.md -> rule/missing-after-heading.md"],
            )

            # 合法紧跟标题的引用定义 -> 必须通过
            _write(
                root / "AGENTS.md",
                "# Heading\n[ok-ref]: rule/target.md#existing-section\n\n[ok-ref]\n",
            )
            _, broken_ok_after_heading = check_links.check_links(root)
            self.assertEqual(broken_ok_after_heading, [])

    def test_run_guards_succeeds_under_cp1252_redirected_stdio(self) -> None:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "cp1252"
        env.pop("PYTHONUTF8", None)
        proc = subprocess.run(
            [sys.executable, "-B", str(CI_DIR / "run_guards.py")],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")

    def test_current_repository_passes_all_guards(self) -> None:
        self.assertEqual(run_guards.run_all(REPO_ROOT), 0)


if __name__ == "__main__":
    unittest.main()
