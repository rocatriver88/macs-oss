#!/usr/bin/env python3
"""离线校验 rule/ 通用规则与 rule/manifest.json 一致性（I5 / M6）。

校验内容：
1. rule/manifest.json 存在、JSON 合法且字段完整：
   - schema_version 必须为 "macs-rule-manifest/v1"，source_repo 必须为 "rocatriver88/macs-oss"；
   - 默认（下游副本模式）：source_commit 强制为 40 位小写十六进制 SHA，拒绝“本仓库原件”；
   - --origin-repo（原件仓库模式）：source_commit 必须为“本仓库原件”；
2. 清单内列出的每个通用规则文件均存在且逐文件 SHA-256 完全匹配；
   rule/manifest.json 本身作为校验输入，不参与自身逐文件哈希计算；
3. 登记在 Slot 11 的旧路径兼容入口文件（支持普通文本或反引号登记）不纳入通用清单，只允许位于 rule/ 下，
   全文必须整句匹配固定句式：
     本文件已迁到 `rule/project/<文件>`，现行内容以那里为准。[（原 <编号> 锚点见 `rule/project/<文件>#<锚点>`。）]
   且目标文件必须真实存在于 rule/project/ 下，可选锚点指引必须与主目标同文件且锚点真实存在于目标文件标题中；
4. 除 rule/manifest.json、rule/project/** 与 Slot 11 登记文件外，rule/ 目录内不得出现任何清单外文件。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote

SCHEMA_VERSION = "macs-rule-manifest/v1"
EXPECTED_SOURCE_REPO = "rocatriver88/macs-oss"
ORIGIN_MARKER = "本仓库原件"
MANIFEST_REL = "rule/manifest.json"
PROJECT_PREFIX = "rule/project/"
PROJECT_README_REL = "rule/project/README.md"
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SLOT11_HEADING_RE = re.compile(r"^##\s+Slot\s*11\b")
NEXT_H2_RE = re.compile(r"^##\s+")
FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")
RULE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])(rule/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)(?![A-Za-z0-9_./-])"
)
SLOT11_SENTENCE_RE = re.compile(
    r"^本文件已迁到 `(?P<target>rule/project/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`，现行内容以那里为准。"
    r"(?:（原 (?P<anchor_id>[A-Za-z0-9][A-Za-z0-9._-]{0,31}) 锚点见 "
    r"`(?P<hint_target>rule/project/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)#(?P<hint_anchor>[^\s`（）\r\n#]+)`。）)?$"
)


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _strip_heading_markdown(raw: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", raw)
    text = text.replace("`", "")
    text = re.sub(r"[*_~]", "", text)
    return text.strip()


def _gfm_slug(heading_text: str) -> str:
    cleaned = _strip_heading_markdown(heading_text).lower()
    chars: list[str] = []
    for ch in cleaned:
        if ch == " " or ch == "-":
            chars.append("-")
            continue
        if ch == "_":
            chars.append("_")
            continue
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N"):
            chars.append(ch)
    return "".join(chars)


def _collect_heading_anchors(md_path: Path) -> set[str]:
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in md_path.read_text(encoding="utf-8").splitlines():
        if not in_fence:
            fence = FENCE_OPEN_RE.match(line)
            if fence:
                in_fence = True
                fence_char = fence.group(1)[0]
                fence_len = len(fence.group(1))
                continue
            match = HEADING_RE.match(line)
            if match:
                base = _gfm_slug(match.group(2))
                if not base:
                    continue
                idx = counts.get(base, 0)
                counts[base] = idx + 1
                slug = base if idx == 0 else f"{base}-{idx}"
                anchors.add(slug)
        else:
            stripped = line.strip()
            if len(stripped) >= fence_len and set(stripped) == {fence_char}:
                in_fence = False
    return anchors


def parse_slot11_entries(project_readme: Path) -> list[str]:
    """从 rule/project/README.md 的 `## Slot 11` 节解析登记的旧路径兼容入口（支持普通文本与反引号）。"""
    if not project_readme.is_file():
        return []
    lines = project_readme.read_text(encoding="utf-8").splitlines()
    in_slot11 = False
    section_lines: list[str] = []
    for line in lines:
        if SLOT11_HEADING_RE.match(line):
            in_slot11 = True
            continue
        if in_slot11 and NEXT_H2_RE.match(line):
            break
        if in_slot11:
            section_lines.append(line)

    entries: list[str] = []
    for line in section_lines:
        for match in RULE_PATH_RE.finditer(line):
            rel = match.group(1)
            if rel == MANIFEST_REL or rel.startswith(PROJECT_PREFIX):
                continue
            if rel not in entries:
                entries.append(rel)
    return entries


def _resolve_project_target(root: Path, raw_target: str) -> Path | None:
    project_root = (root / "rule" / "project").resolve()
    candidate = (root / raw_target).resolve()
    try:
        candidate.relative_to(project_root)
    except ValueError:
        return None
    return candidate


def validate_slot11_file(root: Path, rel: str) -> list[str]:
    if not rel.startswith("rule/") or rel == MANIFEST_REL or rel.startswith(PROJECT_PREFIX):
        return [f"Slot 11 非法登记路径（只准列 rule/ 下非 project 文件）：{rel}"]
    path = root / rel
    if not path.is_file():
        return [f"Slot 11 登记的兼容入口文件不存在：{rel}"]

    content = path.read_text(encoding="utf-8").strip()
    if not content:
        return [f"Slot 11 兼容入口为空：{rel}"]

    match = SLOT11_SENTENCE_RE.fullmatch(content)
    if match is None:
        return [
            f"Slot 11 兼容入口不匹配固定指向句式（不得追加规则或改写句式）：{rel}"
        ]

    errors: list[str] = []
    raw_target = match.group("target")
    resolved_target = _resolve_project_target(root, raw_target)
    if resolved_target is None or not resolved_target.is_file():
        errors.append(f"Slot 11 兼容入口指向的目标文件不存在或越界：{rel} -> {raw_target}")

    raw_hint_target = match.group("hint_target")
    raw_hint_anchor = match.group("hint_anchor")
    if raw_hint_target:
        if raw_hint_target != raw_target:
            errors.append(
                f"Slot 11 兼容入口锚点指引目标必须与主目标一致：{rel} -> {raw_hint_target} != {raw_target}"
            )
        elif resolved_target is not None and resolved_target.is_file() and raw_hint_anchor:
            decoded_anchor = unquote(raw_hint_anchor.strip()).lower()
            if decoded_anchor not in _collect_heading_anchors(resolved_target):
                errors.append(
                    f"Slot 11 兼容入口指向的锚点不存在：{rel} -> {raw_hint_target}#{decoded_anchor}"
                )
    return errors


def check_manifest(
    root: Path,
    *,
    origin_repo: bool = False,
    slot11_override: list[str] | None = None,
) -> list[str]:
    errors: list[str] = []
    rule_dir = root / "rule"
    manifest_path = root / MANIFEST_REL

    if not rule_dir.is_dir():
        return [f"缺少通用规则目录：{rule_dir}"]
    if not manifest_path.is_file():
        return [f"缺少清单文件：{MANIFEST_REL}"]

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"{MANIFEST_REL} 不是合法 JSON：{exc}"]

    if not isinstance(manifest, dict):
        return [f"{MANIFEST_REL} 顶层必须是 JSON 对象"]

    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(
            f"{MANIFEST_REL} schema_version 不匹配：期望 {SCHEMA_VERSION!r}，实际 {manifest.get('schema_version')!r}"
        )
    source_repo = manifest.get("source_repo")
    if source_repo != EXPECTED_SOURCE_REPO:
        errors.append(
            f"{MANIFEST_REL} source_repo 不匹配：期望 {EXPECTED_SOURCE_REPO!r}，实际 {source_repo!r}"
        )

    source_commit = manifest.get("source_commit")
    if origin_repo:
        if source_commit != ORIGIN_MARKER:
            errors.append(
                f"{MANIFEST_REL} 原件仓库模式 source_commit 必须为 {ORIGIN_MARKER!r}，实际 {source_commit!r}"
            )
    else:
        if not isinstance(source_commit, str) or not SHA40_RE.fullmatch(source_commit):
            errors.append(
                f"{MANIFEST_REL} 下游副本模式 source_commit 必须为 40 位小写十六进制 SHA，实际 {source_commit!r}"
            )

    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        errors.append(f"{MANIFEST_REL} files 必须是非空对象")
        return errors

    slot11_list = (
        list(slot11_override)
        if slot11_override is not None
        else parse_slot11_entries(root / PROJECT_README_REL)
    )
    slot11_set = set(slot11_list)

    for rel in slot11_list:
        if rel in files:
            errors.append(f"Slot 11 兼容入口不得同时出现在 {MANIFEST_REL} 通用清单中：{rel}")
        errors.extend(validate_slot11_file(root, rel))

    manifest_rels: set[str] = set()
    for rel, expected_hash in files.items():
        if not isinstance(rel, str) or not rel.startswith("rule/"):
            errors.append(f"{MANIFEST_REL} 条目路径必须位于 rule/ 下：{rel!r}")
            continue
        if rel == MANIFEST_REL:
            errors.append(f"{MANIFEST_REL} 不得包含自身哈希条目")
            continue
        if rel.startswith(PROJECT_PREFIX):
            errors.append(f"{MANIFEST_REL} 不得包含项目层路径：{rel}")
            continue
        if not isinstance(expected_hash, str) or not SHA256_RE.fullmatch(expected_hash):
            errors.append(f"{MANIFEST_REL} 条目哈希格式无效：{rel} -> {expected_hash!r}")
            continue
        manifest_rels.add(rel)
        target = root / rel
        if not target.is_file():
            errors.append(f"通用规则文件缺失：{rel}")
            continue
        actual_hash = sha256_file(target)
        if actual_hash != expected_hash:
            errors.append(
                f"通用规则文件哈希不一致（已被修改或未同步清单）：{rel} "
                f"(expected={expected_hash[:12]}, actual={actual_hash[:12]})"
            )

    for path in sorted(rule_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if rel == MANIFEST_REL or rel.startswith(PROJECT_PREFIX) or rel in slot11_set:
            continue
        if rel not in manifest_rels:
            errors.append(f"通用规则目录存在清单外文件：{rel}")

    return errors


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
        "--origin-repo",
        action="store_true",
        help="原件仓库模式（要求 source_commit 为“本仓库原件”）",
    )
    parser.add_argument(
        "--slot11",
        action="append",
        default=None,
        help="显式指定 Slot 11 旧路径兼容入口（可重复传入；不传则自动从 rule/project/README.md 读取）",
    )
    args = parser.parse_args(argv)

    root = args.root.resolve()
    errors = check_manifest(root, origin_repo=args.origin_repo, slot11_override=args.slot11)
    if errors:
        print(f"[check_rule_manifest] FAILED ({len(errors)}):", file=sys.stderr)
        for item in errors:
            print(f"  - {item}", file=sys.stderr)
        return 1

    manifest = json.loads((root / MANIFEST_REL).read_text(encoding="utf-8"))
    print(f"[check_rule_manifest] OK: {len(manifest['files'])} files match manifest")
    return 0


if __name__ == "__main__":
    sys.exit(main())
