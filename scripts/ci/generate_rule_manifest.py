#!/usr/bin/env python3
"""从 rule/ 通用规则原件确定性产出 rule/manifest.json（I5）。

用法：
  原件仓库（rocatriver88/macs-oss）内更新清单：
    python -B scripts/ci/generate_rule_manifest.py --origin-repo [--check]

  为下游接入项目导出带 40 位原件提交号的清单（从实际含规则的固定 Git 提交读取）：
    python -B scripts/ci/generate_rule_manifest.py --source-commit <40位小写SHA> --output <路径>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

SCHEMA_VERSION = "macs-rule-manifest/v1"
DEFAULT_SOURCE_REPO = "rocatriver88/macs-oss"
ORIGIN_MARKER = "本仓库原件"
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
MANIFEST_REL = "rule/manifest.json"
PROJECT_PREFIX = "rule/project/"


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def validate_downstream_commit(source_commit: str) -> str:
    if not isinstance(source_commit, str) or not SHA40_RE.fullmatch(source_commit):
        raise ValueError(
            f"invalid source_commit {source_commit!r}: downstream export requires a 40-char lowercase hex SHA"
        )
    return source_commit


def _validate_source_repo(source_repo: str) -> None:
    if not isinstance(source_repo, str) or "/" not in source_repo or not source_repo.strip():
        raise ValueError(f"invalid source_repo {source_repo!r}: must be 'owner/repo'")


def _is_universal_rule_rel(rel: str, excluded_slot11: set[str]) -> bool:
    if not rel.startswith("rule/"):
        return False
    if rel == MANIFEST_REL or rel.startswith(PROJECT_PREFIX) or rel in excluded_slot11:
        return False
    return True


def collect_universal_rule_files(root: Path, slot11_paths: set[str] | None = None) -> list[str]:
    """收集工作树 rule/ 下所有受通用清单管理的相对路径（POSIX 格式，升序）。"""
    rule_dir = root / "rule"
    if not rule_dir.is_dir():
        raise FileNotFoundError(f"missing rule directory: {rule_dir}")
    excluded_slot11 = slot11_paths or set()
    collected: list[str] = []
    for path in sorted(rule_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if _is_universal_rule_rel(rel, excluded_slot11):
            collected.append(rel)
    return sorted(collected)


def build_origin_manifest(
    root: Path,
    *,
    source_repo: str = DEFAULT_SOURCE_REPO,
    slot11_paths: set[str] | None = None,
) -> dict:
    """原件仓库模式：从当前工作树产出清单，source_commit 固定标为“本仓库原件”。"""
    _validate_source_repo(source_repo)
    files = {}
    for rel in collect_universal_rule_files(root, slot11_paths=slot11_paths):
        files[rel] = sha256_file(root / rel)
    if not files:
        raise ValueError(f"no universal rule files found under {root / 'rule'}")
    return {
        "schema_version": SCHEMA_VERSION,
        "source_repo": source_repo,
        "source_commit": ORIGIN_MARKER,
        "files": files,
    }


def build_manifest_from_commit(
    root: Path,
    *,
    source_commit: str,
    source_repo: str = DEFAULT_SOURCE_REPO,
    slot11_paths: set[str] | None = None,
) -> dict:
    """下游导出模式：先校验 40 位 SHA，再直接从该固定 Git 提交读取 rule/ 树并计算哈希。"""
    validate_downstream_commit(source_commit)
    _validate_source_repo(source_repo)
    excluded_slot11 = slot11_paths or set()

    verify = subprocess.run(
        ["git", "-C", str(root), "cat-file", "-e", f"{source_commit}^{{commit}}"],
        capture_output=True,
    )
    if verify.returncode != 0:
        raise ValueError(f"git commit not found in {root}: {source_commit}")

    ls_tree = subprocess.run(
        ["git", "-C", str(root), "ls-tree", "-r", "-z", source_commit, "--", "rule"],
        capture_output=True,
        check=True,
    )
    entries: list[tuple[str, str]] = []
    for raw_entry in ls_tree.stdout.split(b"\x00"):
        if not raw_entry:
            continue
        meta, path_bytes = raw_entry.split(b"\t", 1)
        meta_parts = meta.decode("ascii").split()
        if len(meta_parts) < 3 or meta_parts[1] != "blob":
            continue
        blob_sha = meta_parts[2]
        rel = path_bytes.decode("utf-8")
        if _is_universal_rule_rel(rel, excluded_slot11):
            entries.append((rel, blob_sha))

    if not entries:
        raise ValueError(f"commit {source_commit} contains no universal rule files under rule/")

    files: dict[str, str] = {}
    for rel, blob_sha in sorted(entries):
        blob = subprocess.run(
            ["git", "-C", str(root), "cat-file", "blob", blob_sha],
            capture_output=True,
            check=True,
        )
        files[rel] = sha256_bytes(blob.stdout)

    return {
        "schema_version": SCHEMA_VERSION,
        "source_repo": source_repo,
        "source_commit": source_commit,
        "files": files,
    }


def serialize_manifest(manifest: dict) -> str:
    return json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="仓库根目录（默认自动定位）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="输出清单路径（默认 <root>/rule/manifest.json）",
    )
    parser.add_argument(
        "--source-repo",
        default=DEFAULT_SOURCE_REPO,
        help="原件仓库名（默认 rocatriver88/macs-oss）",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--origin-repo",
        action="store_true",
        help="原件仓库模式：从工作树产出，source_commit 标为“本仓库原件”",
    )
    group.add_argument(
        "--source-commit",
        help="下游导出模式：40 位小写十六进制提交号，直接从该固定 Git 提交读取 rule/ 树",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="只检查现有输出文件是否与重新生成结果一致，不写入文件",
    )
    args = parser.parse_args(argv)

    root = args.root.resolve()
    output = (args.output or (root / MANIFEST_REL)).resolve()

    try:
        if args.origin_repo:
            manifest = build_origin_manifest(root, source_repo=args.source_repo)
        else:
            manifest = build_manifest_from_commit(
                root,
                source_commit=args.source_commit,
                source_repo=args.source_repo,
            )
    except (FileNotFoundError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"[generate_rule_manifest] ERROR: {exc}", file=sys.stderr)
        return 1

    rendered = serialize_manifest(manifest)
    if args.check:
        if not output.is_file():
            print(f"[generate_rule_manifest] MISSING: {output}", file=sys.stderr)
            return 1
        current = output.read_text(encoding="utf-8")
        if current != rendered:
            print(f"[generate_rule_manifest] DRIFT: {output} is out of date", file=sys.stderr)
            return 1
        print(f"[generate_rule_manifest] OK ({len(manifest['files'])} files)")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"[generate_rule_manifest] WROTE {output} ({len(manifest['files'])} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
