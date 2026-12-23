#!/usr/bin/env python3
"""MACS 仓库守卫单一入口。

依次运行：
1. 根目录 AGENTS.md 预算检查（<= 100 行且 <= 8192 字节，见 rule/README.md）；
2. 通用规则清单一致性检查（check_rule_manifest.py --origin-repo）；
3. Markdown 相对链接与标题锚点检查（check_links.py）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from check_links import check_links
from check_rule_manifest import check_manifest

MAX_AGENTS_LINES = 100
MAX_AGENTS_BYTES = 8192


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def check_agents_budget(root: Path) -> list[str]:
    agents = root / "AGENTS.md"
    if not agents.is_file():
        return ["缺少根目录 AGENTS.md"]
    raw = agents.read_bytes()
    lines = raw.decode("utf-8").splitlines()
    errors: list[str] = []
    if len(lines) > MAX_AGENTS_LINES:
        errors.append(f"AGENTS.md 行数超预算：{len(lines)} > {MAX_AGENTS_LINES}")
    if len(raw) > MAX_AGENTS_BYTES:
        errors.append(f"AGENTS.md 体积超预算：{len(raw)} > {MAX_AGENTS_BYTES} bytes")
    return errors


def run_all(root: Path) -> int:
    configure_stdio()
    failed = False

    budget_errors = check_agents_budget(root)
    if budget_errors:
        failed = True
        print("[agents_budget] FAILED:", file=sys.stderr)
        for err in budget_errors:
            print(f"  - {err}", file=sys.stderr)
    else:
        raw = (root / "AGENTS.md").read_bytes()
        lines = raw.decode("utf-8").splitlines()
        print(f"[agents_budget] OK: AGENTS.md {len(lines)} lines / {len(raw)} bytes")

    manifest_errors = check_manifest(root, origin_repo=True)
    if manifest_errors:
        failed = True
        print(f"[check_rule_manifest] FAILED ({len(manifest_errors)}):", file=sys.stderr)
        for err in manifest_errors:
            print(f"  - {err}", file=sys.stderr)
    else:
        print("[check_rule_manifest] OK: universal rule manifest and directory boundary valid")

    checked, broken = check_links(root)
    if broken:
        failed = True
        print(f"[check_links] BROKEN ({len(broken)}):", file=sys.stderr)
        for item in broken:
            print(f"  - {item}", file=sys.stderr)
    else:
        print(f"[check_links] OK: all relative links and anchors valid ({checked} md files)")

    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="仓库根目录（默认自动定位）",
    )
    args = parser.parse_args(argv)
    return run_all(args.root.resolve())


if __name__ == "__main__":
    sys.exit(main())
