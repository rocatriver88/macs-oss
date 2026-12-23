#!/usr/bin/env python3
"""校验 AGENTS.md、README.md 与 rule/、architecture/、docs/ 下的 Markdown 相对链接与标题锚点。

按 CommonMark 规则（§2.4、§4.7、§6.1、§6.3）做块级与内联状态机解析：
- 忽略围栏代码块与跨行/同行行内代码跨度；
- 正确处理反斜杠转义（如 `rule\\(v2\\).md` -> `rule(v2).md`）、成对括号、尖括号路径与 URL 解码；
- 支持内联链接目标和参考式链接定义在允许的空白/换行处折行；
- 对带 `#anchor` 的同文件与跨文件 Markdown 链接按 GFM 规则核对目标标题锚点是否存在。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote

SCAN_ROOT_FILES = ("AGENTS.md", "README.md")
SCAN_DIRS = ("rule", "architecture", "docs")
FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")
ATX_HEADING_LINE_RE = re.compile(r"^[ \t]{0,3}#{1,6}(?:[ \t]|$)")
SETEXT_UNDERLINE_RE = re.compile(r"^[ \t]{0,3}(?:=+|-+)[ \t]*$")
THEMATIC_BREAK_RE = re.compile(
    r"^[ \t]{0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$"
)
SKIP_PREFIX = ("http://", "https://", "mailto:", "tel:")
ASCII_PUNCT = set(r"""!"#$%&'()*+,-./:;<=>?@[\]^_`{|}~""")


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def iter_md_files(root: Path):
    for name in SCAN_ROOT_FILES:
        path = root / name
        if path.is_file():
            yield path
    for base in SCAN_DIRS:
        base_dir = root / base
        if not base_dir.is_dir():
            continue
        for path in sorted(base_dir.rglob("*.md")):
            if path.is_file():
                yield path


def _unescape_cm(text: str) -> str:
    """按 CommonMark §2.4 反转义反斜杠 + ASCII 标点。"""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] in ASCII_PUNCT:
            out.append(text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _iter_non_fence_blocks(text: str) -> list[str]:
    """剔除围栏代码块，并按空行切分为 CommonMark 段落块（保留块内换行以支持折行链接）。"""
    blocks: list[str] = []
    cur: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines():
        if not in_fence:
            fence = FENCE_OPEN_RE.match(line)
            if fence:
                if cur:
                    blocks.append("\n".join(cur))
                    cur = []
                in_fence = True
                fence_char = fence.group(1)[0]
                fence_len = len(fence.group(1))
                continue
            if not line.strip():
                if cur:
                    blocks.append("\n".join(cur))
                    cur = []
            elif ATX_HEADING_LINE_RE.match(line):
                if cur:
                    blocks.append("\n".join(cur))
                    cur = []
                blocks.append(line)
            elif (cur and SETEXT_UNDERLINE_RE.match(line)) or THEMATIC_BREAK_RE.match(line):
                if cur:
                    blocks.append("\n".join(cur))
                    cur = []
            else:
                cur.append(line)
        else:
            stripped = line.strip()
            if len(stripped) >= fence_len and set(stripped) == {fence_char}:
                in_fence = False
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _parse_cm_destination(text: str, pos: int) -> tuple[str | None, int]:
    """解析 CommonMark 链接目标（支持 `<...>` 与裸路径、反斜杠转义、平衡未转义括号）。"""
    n = len(text)
    if pos >= n:
        return None, pos
    if text[pos] == "<":
        i = pos + 1
        while i < n:
            ch = text[i]
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == ">":
                return _unescape_cm(text[pos + 1 : i]), i + 1
            if ch in "<\r\n":
                return None, pos
            i += 1
        return None, pos

    # 裸路径：不允许空白和控制字符；未转义括号须成对平衡；转义括号 \( \) 视为普通字符
    i = pos
    depth = 0
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in ASCII_PUNCT:
            i += 2
            continue
        if ch in " \t\r\n" or ord(ch) < 0x20 or ord(ch) == 0x7F:
            break
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        i += 1
    if depth != 0 or i == pos:
        return None, pos
    return _unescape_cm(text[pos:i]), i


def _skip_cm_title(text: str, pos: int) -> tuple[bool, int]:
    """跳过可选的 CommonMark 链接标题（"..." / '...' / (...)）。"""
    n = len(text)
    if pos >= n:
        return False, pos
    opener = text[pos]
    if opener == '"':
        closer = '"'
    elif opener == "'":
        closer = "'"
    elif opener == "(":
        closer = ")"
    else:
        return False, pos
    i = pos + 1
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in ASCII_PUNCT:
            i += 2
            continue
        if ch == closer:
            return True, i + 1
        if opener == "(" and ch == "(":
            return False, pos
        i += 1
    return False, pos


def _consume_ref_definitions(block: str) -> tuple[list[str], str]:
    """按 CommonMark §4.7 解析块首部的参考式链接定义（支持目标折行到下一行），返回 (dests, 剩余文本)。"""
    dests: list[str] = []
    pos = 0
    n = len(block)
    while pos < n:
        line_start = pos
        # 最多 3 个前导空格
        indent = 0
        while pos < n and block[pos] == " " and indent < 3:
            pos += 1
            indent += 1
        if pos >= n or block[pos] != "[":
            pos = line_start
            break
        # 跳过脚注 [^id]
        if pos + 1 < n and block[pos + 1] == "^":
            pos = line_start
            break
        # 找标签闭合 ]
        i = pos + 1
        while i < n:
            if block[i] == "\\" and i + 1 < n and block[i + 1] in ASCII_PUNCT:
                i += 2
                continue
            if block[i] == "]":
                break
            if block[i] == "[":
                i = n
                break
            i += 1
        if i >= n or i + 1 >= n or block[i + 1] != ":":
            pos = line_start
            break
        j = i + 2
        # 冒号后允许空白及至多一个换行
        newlines = 0
        while j < n and block[j] in " \t\r\n":
            if block[j] == "\n":
                newlines += 1
                if newlines > 1:
                    break
            j += 1
        if newlines > 1:
            pos = line_start
            break
        dest, after_dest = _parse_cm_destination(block, j)
        if dest is None:
            pos = line_start
            break
        k = after_dest
        # 可选标题（同行或下一行）
        ws_start = k
        title_newlines = 0
        while k < n and block[k] in " \t\r\n":
            if block[k] == "\n":
                title_newlines += 1
                if title_newlines > 1:
                    break
            k += 1
        if k > ws_start and title_newlines <= 1:
            ok_title, after_title = _skip_cm_title(block, k)
            if ok_title:
                # 标题后须到行尾
                t = after_title
                while t < n and block[t] in " \t\r":
                    t += 1
                if t == n or block[t] == "\n":
                    k = t + 1 if (t < n and block[t] == "\n") else t
                    dests.append(dest)
                    pos = k
                    continue
        # 无标题：目标后须到行尾
        t = after_dest
        while t < n and block[t] in " \t\r":
            t += 1
        if t == n or block[t] == "\n":
            dests.append(dest)
            pos = t + 1 if (t < n and block[t] == "\n") else t
            continue
        pos = line_start
        break
    return dests, block[pos:]


def _skip_code_span(text: str, pos: int) -> int | None:
    """CommonMark §6.1 行内代码跨度（可跨行）：匹配成功返回闭合后的索引，否则 None。"""
    n = len(text)
    j = pos
    while j < n and text[j] == "`":
        j += 1
    ticks = j - pos
    i = j
    while i < n:
        if text[i] == "`":
            k = i
            while k < n and text[k] == "`":
                k += 1
            if k - i == ticks:
                return k
            i = k
        else:
            i += 1
    return None


def _parse_inline_links(block: str) -> list[str]:
    """按 CommonMark §6.3 状态机提取块内全部内联链接目标（支持跨行、转义与嵌套括号）。"""
    dests: list[str] = []
    n = len(block)
    i = 0
    while i < n:
        ch = block[i]
        if ch == "\\" and i + 1 < n and block[i + 1] in ASCII_PUNCT:
            i += 2
            continue
        if ch == "`":
            after = _skip_code_span(block, i)
            if after is not None:
                i = after
                continue
            while i < n and block[i] == "`":
                i += 1
            continue
        if ch == "]" and i + 1 < n and block[i + 1] == "(":
            j = i + 2
            while j < n and block[j] in " \t\r\n":
                j += 1
            if j < n and block[j] == ")":
                i = j + 1
                continue
            dest, after_dest = _parse_cm_destination(block, j)
            if dest is not None:
                k = after_dest
                ws_before = k
                while k < n and block[k] in " \t\r\n":
                    k += 1
                if k < n and block[k] == ")":
                    dests.append(dest)
                    i = k + 1
                    continue
                if k > ws_before:
                    ok_title, after_title = _skip_cm_title(block, k)
                    if ok_title:
                        t = after_title
                        while t < n and block[t] in " \t\r\n":
                            t += 1
                        if t < n and block[t] == ")":
                            dests.append(dest)
                            i = t + 1
                            continue
        i += 1
    return dests


def extract_links(text: str) -> list[str]:
    links: list[str] = []
    for block in _iter_non_fence_blocks(text):
        ref_dests, rest = _consume_ref_definitions(block)
        links.extend(ref_dests)
        if rest:
            links.extend(_parse_inline_links(rest))
    return links


def _strip_heading_markdown(raw: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", raw)
    text = text.replace("`", "")
    text = re.sub(r"[*_~]", "", text)
    return text.strip()


def gfm_slug(heading_text: str) -> str:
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


def collect_heading_anchors(md_path: Path) -> set[str]:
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
            m = HEADING_RE.match(line)
            if m:
                base = gfm_slug(m.group(2))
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


def check_links(root: Path) -> tuple[int, list[str]]:
    broken: list[str] = []
    checked = 0
    anchor_cache: dict[Path, set[str]] = {}

    def get_anchors(path: Path) -> set[str]:
        resolved = path.resolve()
        if resolved not in anchor_cache:
            anchor_cache[resolved] = collect_heading_anchors(resolved)
        return anchor_cache[resolved]

    for md in iter_md_files(root):
        checked += 1
        rel_md = md.relative_to(root).as_posix()
        text = md.read_text(encoding="utf-8")
        for raw in extract_links(text):
            if not raw or raw.startswith(SKIP_PREFIX) or raw.startswith("/"):
                continue
            if "#" in raw:
                path_part, anchor_part = raw.split("#", 1)
            else:
                path_part, anchor_part = raw, ""

            decoded_path = unquote(path_part.strip())
            decoded_anchor = unquote(anchor_part.strip()).lower()

            if not decoded_path:
                target = md
            else:
                target = Path(os.path.normpath(os.path.join(str(md.parent), decoded_path)))
                if not target.exists():
                    broken.append(f"{rel_md} -> {raw}")
                    continue

            if decoded_anchor and target.is_file() and target.suffix.lower() == ".md":
                if decoded_anchor not in get_anchors(target):
                    broken.append(f"{rel_md} -> {raw} (missing anchor #{decoded_anchor})")
    return checked, broken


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
    checked, broken = check_links(args.root.resolve())
    if broken:
        print(f"[check_links] BROKEN ({len(broken)}):", file=sys.stderr)
        for item in broken:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(f"[check_links] OK: all relative links and anchors valid ({checked} md files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
