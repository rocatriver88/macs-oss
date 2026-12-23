"""Explicit first-mate operations on one configured GitHub repository."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import quote

if __name__ == "__main__":
    sys.dont_write_bytecode = True

from first_mate_board import Board
from first_mate_dispatch import check_comment, prepare, requirement_number


class Api:
    def __init__(self, dry_run):
        self.dry_run = dry_run

    def get(self, path):
        return self._request("GET", path, None, True)

    def write(self, method, path, data):
        return self._request(method, path, data, False)

    def graphql(self, query, **variables):
        read = query.lstrip().startswith(("query", "{"))
        result = self._request("POST", "graphql", {"query": query, "variables": variables}, read)
        if result.get("errors") or not isinstance(result.get("data"), dict):
            raise RuntimeError("GraphQL 返回错误，请核对项目、字段和访问权限")
        return result["data"]

    def _request(self, method, path, data, read):
        if self.dry_run and not read:
            raise RuntimeError("dry-run 阻止写请求")
        cmd = ["gh", "api", path, "--hostname", "github.com", "--method", method]
        payload = None
        if data is not None:
            cmd.extend(["--input", "-"])
            payload = json.dumps(data, ensure_ascii=False).encode()
        for attempt in range(3):
            try:
                proc = subprocess.run(cmd, input=payload, capture_output=True, timeout=30)
                if proc.returncode == 0:
                    return json.loads(proc.stdout)
                error = proc.stderr.decode(errors="replace")
                status = re.search(r"HTTP (\d{3})", error)
                if not re.search(r"HTTP (502|503|504)|timeout|timed out|connection reset|"
                                 r"connection refused|EOF|TLS handshake|no such host", error, re.I):
                    code = status[0] if status else "gh api"
                    raise RuntimeError(f"{path} 请求失败 ({code})，请核对输入和权限")
            except (subprocess.TimeoutExpired, json.JSONDecodeError):
                pass
            if not read or attempt == 2:
                raise TimeoutError(f"{path} 请求超时、网络异常或响应不完整")
            time.sleep(2 ** attempt)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def load_config(path, dispatch=False):
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or not nonempty(config.get("repo")) or not re.fullmatch(
            r"[A-Za-z0-9-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*", config["repo"]):
        raise RuntimeError("配置 repo 应为 owner/repo")
    if not nonempty(config.get("label")) or "board" not in config:
        raise RuntimeError("配置需要 label 和 board")
    board = config["board"]
    if board is not None:
        if (not isinstance(board, dict) or board.get("owner_kind") not in ("user", "organization")
                or not nonempty(board.get("owner")) or type(board.get("number")) is not int
                or board["number"] < 1):
            raise RuntimeError("看板需要 owner_kind、owner 和正整数 number")
        keys = ["create", "close"]
        if dispatch and "dispatch" in board:
            keys.append("dispatch")
        for key in keys:
            fields = board.get(key)
            if not isinstance(fields, dict) or not fields or not all(
                    nonempty(k) and nonempty(v) for k, v in fields.items()):
                raise RuntimeError(f"看板 {key} 需要字段名和选项名")
    return config


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("create", "comment", "dispatch", "close", "board"):
        sub = actions.add_parser(action)
        if action == "create":
            sub.add_argument("--title", required=True)
            sub.add_argument("--type", required=True)
        else:
            sub.add_argument("number", type=int)
        if action in ("create", "comment", "dispatch"):
            sub.add_argument("--body-file", type=Path, required=True)
        if action in ("create", "board"):
            sub.add_argument("--field", action="append", default=[])
        if action == "close":
            sub.add_argument("--reason", choices=("completed", "not_planned"), default="completed")
    return parser.parse_args(argv)


def read_issue(api, config, number, duty=False, requirement=False):
    repo = config["repo"]
    issue = api.get(f"repos/{repo}/issues/{number}")
    url = f"https://github.com/{repo}/issues/{number}"
    if requirement and not isinstance(issue, dict):
        raise RuntimeError("无法核对需求单身份")
    if requirement and "pull_request" in issue and issue.get("number") == number:
        return None
    labels = {item["name"] for item in issue.get("labels") or []}
    if ("pull_request" in issue or issue.get("number") != number or issue.get("html_url") != url
            or not issue.get("node_id")):
        raise RuntimeError(f"目标与 {url} 不符或为 PR")
    if requirement:
        if issue.get("state") not in ("open", "closed") or not isinstance(issue.get("labels"), list):
            raise RuntimeError("需求单状态或标签无法核实")
        return issue if issue["state"] == "open" and config["label"] in labels else None
    if config["label"] not in labels and not (duty and "常设" in labels):
        raise RuntimeError(f"{url} 缺少目标标签")
    return issue


def post_once(api, path, data, recover):
    # A timed-out POST may already have created the object.
    try:
        return api.write("POST", path, data)
    except TimeoutError:
        matches = recover()
        if len(matches) != 1:
            raise RuntimeError(f"{path} 写入结果不明，请先核实新增记录再操作")
        return matches[0]


def patch_checked(api, path, data, read, before):
    for attempt in range(3):
        try:
            api.write("PATCH", path, data)
        except TimeoutError:
            current = read()
            if all(current.get(k) == v for k, v in data.items()):
                return current
            if attempt == 2 or any(current.get(k) != before.get(k) for k in data):
                raise RuntimeError(f"{path} 写入结果不明或发生并发修改")
            time.sleep(2 ** attempt)
            latest = read()
            if any(latest.get(k) != before.get(k) for k in data):
                raise RuntimeError("重试前目标已变化")
            continue
        current = read()
        if not all(current.get(k) == v for k, v in data.items()):
            raise RuntimeError(f"{path} 写后读回不符")
        return current


def create(api, config, args, body):
    repo = config["repo"]
    label = config["label"]
    if not nonempty(args.title) or not nonempty(args.type):
        raise RuntimeError("标题和类型不能为空")
    if api.get(f"repos/{repo}/labels/{quote(label, safe='')}").get("name") != label:
        raise RuntimeError("标签不符")
    if api.dry_run:
        print(f"建单 {args.title}，类型 {args.type}，标签 {label}，单号 <new>")
        return
    path = f"repos/{repo}/issues"
    recent = path + "?state=all&sort=created&direction=desc&per_page="
    latest = api.get(recent + "1")
    baseline = latest[0]["number"] if latest else 0
    data = dict(title=args.title, body=body, labels=[label], type=args.type)

    def recover():
        items = api.get(recent + "100")
        if len(items) == 100 and items[-1]["number"] > baseline:
            return []
        return [i for i in items if i["number"] > baseline and "pull_request" not in i
                and i["title"] == args.title and i["body"] == body]

    number = post_once(api, path, data, recover)["number"]
    print(f"已建 https://github.com/{repo}/issues/{number}，后续失败请按单号补做")
    issue = read_issue(api, config, number)
    if (issue.get("title") != args.title or issue.get("body") != body
            or (issue.get("type") or {}).get("name") != args.type):
        raise RuntimeError("建单后标题、正文或类型不符")
    return issue


def list_comments(api, path):
    comments = []
    page = 1
    while True:
        batch = api.get(f"{path}/comments?per_page=100&page={page}")
        comments.extend(batch)
        if len(batch) < 100:
            return comments
        page += 1


def send(api, config, issue, message, dispatch):
    number = issue["number"]
    repo = config["repo"]
    path = f"repos/{repo}/issues/{number}"
    comments = list_comments(api, path) if dispatch or not api.dry_run else []
    cid = None
    if dispatch:
        cid, current, render = prepare(repo, number, issue["body"], comments, message)
        if current:
            print(f"指针已指向 {issue['html_url']}#issuecomment-{cid}")
            return
    if api.dry_run:
        if dispatch:
            print(f"{'复用' if cid else '发布'}派单 {message.splitlines()[1]}，"
                  f"更新顶部链接和指针块 → {issue['html_url']}#issuecomment-{cid or '<new>'}")
        else:
            print(f"发布评论 {message.splitlines()[1]}")
        return
    if not cid:
        prior = {c["id"] for c in comments}

        def recover():
            return [c for c in list_comments(api, path) if c["id"] not in prior and c["body"] == message]

        cid = post_once(api, path + "/comments", {"body": message}, recover)["id"]
    url = f"{issue['html_url']}#issuecomment-{cid}"
    print(f"评论 {url}")
    comment = api.get(f"repos/{repo}/issues/comments/{cid}")
    if (comment.get("issue_url") != "https://api.github.com/" + path or comment.get("id") != cid
            or comment.get("body") != message or comment.get("html_url") != url):
        raise RuntimeError("评论内容或归属读回不符")
    if dispatch:
        def read():
            return read_issue(api, config, number)

        # Recheck the version after publishing and before touching the issue body.
        fresh = list_comments(api, path)
        if prepare(repo, number, issue["body"], fresh, message)[0] != cid:
            raise RuntimeError("派单评论已变化")
        expected = render(cid)
        if read()["body"] != issue["body"]:
            raise RuntimeError("正文已变化，请核对已发评论后重试")
        updated = patch_checked(api, path, {"body": expected}, read, issue)
        _, current, _ = prepare(repo, number, updated["body"], list_comments(api, path), message)
        if not current:
            raise RuntimeError("派单指针读回不符")
        print("派单指针已核对")


def dispatch_board(api, config, issue, body):
    settings = config["board"]
    fields = settings["dispatch"]

    def apply(target, board=None):
        number = target["number"]
        print(f"核对 #{number} 看板")
        try:
            if board is None:
                board = Board(api, settings, fields)
            board.apply(target["node_id"])
            return board
        except (RuntimeError, OSError, KeyError, TypeError) as error:
            pending = board.pending if board else [f"{k}={v}" for k, v in fields.items()]
            raise RuntimeError(f"#{number} 看板失败，核对后用 board {number} 补齐 "
                               f"{'、'.join(pending)}：{error}") from error

    board = apply(issue)
    number = requirement_number(config["repo"], body)
    if number is None or number == issue["number"]:
        return
    try:
        parent = read_issue(api, config, number, requirement=True)
    except (RuntimeError, OSError, KeyError, TypeError) as error:
        raise RuntimeError(f"需求单 #{number} 读取失败，核实后用原文件重跑：{error}") from error
    if parent:
        apply(parent, board)


def run(args):
    config = load_config(args.config, dispatch=args.action == "dispatch")
    api = Api(args.dry_run)
    action = args.action
    repo = config["repo"]
    if args.dry_run:
        print(f"[dry-run] {repo} " + (f"#{args.number}" if action != "create" else "create"))
    if action in ("create", "comment", "dispatch"):
        body = args.body_file.read_bytes().decode("utf-8-sig")
        if not body.strip():
            raise RuntimeError("输入正文为空")
        if action == "comment":
            check_comment(body)
    if action != "create" and args.number <= 0:
        raise RuntimeError("单号必须为正整数")
    board = None
    if action in ("create", "close", "board"):
        settings = config["board"]
        extra = getattr(args, "field", [])
        if settings is None:
            if action == "board" or extra:
                raise RuntimeError("项目未配置看板")
        else:
            fields = {} if action == "board" else settings[action].copy()
            for item in extra:
                key, _, value = item.partition("=")
                if not key.strip() or not value.strip():
                    raise RuntimeError("--field 应为 字段名=选项名")
                fields[key] = value
            board = Board(api, settings, fields)
            if api.dry_run:
                print(f"看板 {settings['owner']} #{settings['number']}，确保入板，字段 {fields}")
    if action == "create":
        issue = create(api, config, args, body)
        if api.dry_run:
            return
    else:
        issue = read_issue(api, config, args.number, duty=action == "comment")
        if action in ("comment", "dispatch"):
            send(api, config, issue, body, action == "dispatch")
            if action == "dispatch" and config["board"] and "dispatch" in config["board"]:
                dispatch_board(api, config, issue, body)
            return
        if action == "close":
            if issue["state"] == "open":
                if api.dry_run:
                    print(f"关单，原因 {args.reason}")
                else:
                    patch_checked(api, f"repos/{repo}/issues/{args.number}",
                                  {"state": "closed", "state_reason": args.reason},
                                  lambda: read_issue(api, config, args.number), issue)
            elif issue["state"] != "closed":
                raise RuntimeError("单据状态无法识别")
            if not api.dry_run or issue["state"] == "closed":
                print(f"已关 {issue['html_url']}")
    if board:
        try:
            board.apply(issue["node_id"])
        except (RuntimeError, OSError, KeyError, TypeError) as error:
            raise RuntimeError(f"{issue['html_url']} 看板失败，核对后用 board {issue['number']} "
                               f"补齐 {fields}：{error}") from error
        if not api.dry_run:
            print(f"{issue['html_url']} 看板已核对")


def main(argv=None):
    args = parse_args(argv)
    try:
        run(args)
    except (RuntimeError, OSError, ValueError, KeyError, TypeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
