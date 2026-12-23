"""Validate first-mate comments and prepare a minimal issue-body edit."""

import json
import re

from watch import DISPATCH, POINTER


SIGNATURE = re.compile(r"大副｜[^｜\s][^｜\r\n]*｜`([A-Za-z0-9_-]+)`")
MACHINE = re.compile(r"^[ \t]*(?:`{3,}|~{3,})[ \t]*agent-waker-([\w-]*)", re.M)
LINK = "> 唯一当前派单："


def _header(message):
    lines = message.splitlines()
    signature = SIGNATURE.fullmatch(lines[0]) if lines else None
    if not signature or len(lines) < 3 or not re.fullmatch(r"【大副 · \S.*】", lines[1]):
        raise RuntimeError("请按模板填写大副署名、会话 ID 和第二行标题")
    if not any(line.strip() for line in lines[2:]):
        raise RuntimeError("评论正文为空")
    return signature[1], lines[1]


def check_comment(message):
    _header(message)
    if MACHINE.search(message):
        raise RuntimeError("普通评论不能包含 agent-waker-* 代码块")


def requirement_number(repo, message):
    """Read only the template field, never an issue mentioned in examples or prose."""
    value = None
    fence = None
    for line in message.splitlines():
        if fence:
            if re.fullmatch(rf" {{0,3}}{fence}+[ \t]*", line):
                fence = None
            continue
        opening = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if opening:
            fence = opening[1]
            continue
        match = re.fullmatch(r"需求单\s+(.+)", line)
        if match:
            if value is not None:
                return None
            value = match[1]
    if not value:
        return None

    # Count complete issue references before separating prose. A comment URL is not an issue URL.
    issue = r"https://github\.com/[^/\s]+/[^/\s]+/issues/[1-9][0-9]*"
    plain = rf"#([1-9][0-9]*)，确认版正文\s+({issue})(?![0-9#])"
    markdown = rf"\[#([1-9][0-9]*)\s+确认版\]\(({issue})\)"
    targets = [m for pattern in (plain, markdown) for m in re.finditer(pattern, value)]
    if len(targets) != 1:
        return None

    number, link = targets[0].groups()
    url = f"https://github.com/{repo}/issues/"
    ref, *notes = value.partition("。")[0].strip().split(" · ")
    if targets[0].group() != ref or link != url + number:
        return None
    comment = rf"\[[^]]+\]\({re.escape(url)}[0-9]+#issuecomment-[0-9]+\)"
    if any(not re.fullmatch(comment, note) for note in notes):
        return None
    return int(number)


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise RuntimeError("机读块有重复字段")
    return result


def _record(match):
    if match:
        try:
            value = json.loads(match[1], object_pairs_hook=_unique_keys)
        except ValueError as exc:
            raise RuntimeError("机读块 JSON 损坏") from exc
        if isinstance(value, dict) and re.fullmatch(r"v[1-9][0-9]*", str(value.get("version"))):
            return value
    raise RuntimeError("机读块或版本格式错误")


def _version(message, number):
    session, title = _header(message)
    if MACHINE.findall(message) != ["dispatch"]:
        raise RuntimeError("派单评论应只含一个派单机读块")
    record = _record(DISPATCH.search(message))
    version = record["version"]
    if not re.fullmatch(rf"【大副 · #{number} 派.+任务 {version}：\S.*】", title):
        raise RuntimeError("派单标题、单号或版本不匹配")
    endpoint = record.get("endpoint")
    if not isinstance(endpoint, str) or not endpoint.strip() or record.get("first_mate_session_id") != session:
        raise RuntimeError("派单执行端为空或大副会话不一致")
    return int(version[1:])


def prepare(repo, number, body, comments, message):
    """Return reusable comment ID, whether already current, and a body renderer."""
    version = _version(message, number)
    first, _, rest = (body or "").partition("\n")
    if not SIGNATURE.fullmatch(first.rstrip("\r")) or not rest.strip():
        raise RuntimeError("正文为空或缺少大副署名")
    newline = "\r\n" if first.endswith("\r") else "\n"
    url = f"https://github.com/{repo}/issues/{number}#issuecomment-"
    line = rest.partition("\n")[0].rstrip("\r")
    line_end = len(first) + 1 + len(line)
    block = POINTER.search(body)
    if len(re.findall(r"^[ \t`~]*agent-waker-pointer\b", body, re.M)) != int(bool(block)):
        raise RuntimeError("正文指针重复或围栏残缺")
    pointer = {}
    current = 0
    if block:
        pointer = _record(block)
        cid = pointer.get("comment_id")
        if type(cid) is not int or cid <= 0 or line != LINK + url + str(cid):
            raise RuntimeError("正文链接与指针指向的单号或评论不一致")
        if pointer.get("state") == "等负责人":
            raise RuntimeError("本单已暂停派单")
        if MACHINE.findall(body) != ["pointer"] or body[line_end:block.start()].strip():
            raise RuntimeError("正文顶部指针重复或位置异常")
        current = int(pointer["version"][1:])
    elif MACHINE.search(body) or ("唯一当前派单" in body and not re.fullmatch(rf"{LINK}—(?:（.*）)?", line)):
        raise RuntimeError("正文派单链接或指针残缺")
    if body.count("唯一当前派单") != int(line.startswith(LINK)):
        raise RuntimeError("正文存在多处派单链接")
    if version not in (current, current + 1):
        raise RuntimeError("首派应为 v1，续派应递增一个版本")

    history = {}
    for comment in comments:
        text = comment.get("body") or ""
        if "dispatch" not in MACHINE.findall(text):
            continue
        old = _version(text, number)
        if type(comment.get("id")) is not int or comment["id"] <= 0:
            raise RuntimeError("派单评论 ID 无效")
        if old in history or old > version:
            raise RuntimeError("同版派单重复或已存在更新版本")
        history[old] = comment
    if current and history.get(current, {}).get("id") != pointer["comment_id"]:
        raise RuntimeError("当前指针缺少同单同版派单评论")
    existing = history.get(version)
    if existing and existing["body"] != message:
        raise RuntimeError("同版派单内容冲突，请核对已发评论")

    def render(comment_id):
        target = LINK + url + str(comment_id)
        payload = json.dumps(dict(pointer, version=f"v{version}", comment_id=comment_id),
                             ensure_ascii=False, separators=(",", ":"))
        if block:
            return (first + "\n" + target + body[line_end:block.start(1)]
                    + payload + body[block.end(1):])
        suffix = rest[len(line):] if line.startswith(LINK) else newline + rest
        return first + "\n" + newline.join([target, "", "```agent-waker-pointer", payload, "```"]) + suffix

    return existing["id"] if existing else None, current == version, render
