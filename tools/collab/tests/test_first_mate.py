import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import first_mate as fm


REPO = "owner/repo"
ROOT = f"repos/{REPO}"
ISSUES = ROOT + "/issues"
URL = f"https://github.com/{REPO}/issues/69"
SIGN = "大副｜Codex｜`session-1`"
COMMENT = SIGN + "\n【大副 · 记录】\n中文\n```text\nabc\n```"
ORDER = SIGN + '\n【大副 · #69 派开发任务 v1：测试】\n```agent-waker-dispatch\n' \
    '{"version":"v1","endpoint":"host-codex","first_mate_session_id":"session-1"}\n```\n内容'


class CommandCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Path(tmp.name) / "config.json"
        self.file = Path(tmp.name) / "body.md"
        self.config = {"repo": REPO, "label": "managed", "board": None}
        self.issue = dict(number=69, node_id="I", html_url=URL, labels=[{"name": "managed"}],
                          body=SIGN + "\n正文", state="open", title="title", type={"name": "Feature"})
        self.comments = []
        self.writes = []
        self.lose = False
        self.changed = False
        self.created = False
        self.mock = patch("subprocess.run", side_effect=self.gh).start()
        self.addCleanup(patch.stopall)

    def gh(self, cmd, **kwargs):
        method = cmd[cmd.index("--method") + 1]
        path = cmd[2].split("?")[0]
        if method != "GET":
            data = json.loads(kwargs["input"])
            self.writes.append((method, path, data))
            if path == ISSUES:
                self.created = True
                result = self.issue
            elif path == ISSUES + "/69/comments":
                result = dict(id=77, body=data["body"], html_url=URL + "#issuecomment-77",
                              issue_url="https://api.github.com/" + ISSUES + "/69")
                self.comments.append(result)
                if self.changed:
                    self.issue["body"] += "并发"
            else:
                self.assertEqual(path, ISSUES + "/69")
                self.issue.update(data)
                result = self.issue
            if self.lose:
                raise subprocess.TimeoutExpired(cmd, 30)
        elif path == ISSUES:
            result = [self.issue] if self.created else []
        elif path == ISSUES + "/69":
            result = self.issue
        elif path == ISSUES + "/69/comments":
            result = self.comments
        elif path == ISSUES + "/comments/77":
            result = self.comments[0]
        elif path == ROOT + "/labels/managed":
            result = {"name": "managed"}
        else:
            self.fail(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps(result).encode(), b"")

    def cli(self, *args, body=None, dry=False, success=True):
        self.cfg.write_text(json.dumps(self.config), encoding="utf-8")
        argv = ["--config", str(self.cfg)]
        if dry:
            argv.append("--dry-run")
        argv.extend(args)
        if body is not None:
            self.file.write_bytes(body.encode("utf-8"))
            argv += ["--body-file", str(self.file)]
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            rc = fm.main(argv)
        self.assertEqual(rc == 0, success, out.getvalue())
        return out.getvalue()

    def create(self, **kwargs):
        return self.cli("create", "--title", "title", "--type", "Feature",
                        body=self.issue["body"], **kwargs)


class CommandTests(CommandCase):
    def test_create_and_verify_label_and_type(self):
        self.create()
        self.assertEqual(self.writes, [("POST", ISSUES, dict(title="title", body=self.issue["body"],
                                                           labels=["managed"], type="Feature"))])
        for key in ("type", "labels"):
            with self.subTest(key=key), patch.dict(self.issue, {key: None}):
                self.assertIn(URL, self.create(success=False))

    def test_comment_duty_and_wrong_readback(self):
        self.issue["labels"] = [{"name": "常设"}]
        self.cli("comment", "69", body=COMMENT)
        self.assertEqual(self.writes[0][2]["body"], COMMENT)
        self.comments[0]["issue_url"] += "0"
        self.cli("comment", "69", body=COMMENT, success=False)

    def test_close_both_reasons_and_already_closed(self):
        for reason in ["completed", "not_planned"]:
            self.issue["state"] = "open"
            args = [] if reason == "completed" else ["--reason", reason]
            self.cli("close", "69", *args)
            self.cli("close", "69", *args)
            self.assertEqual(self.writes[-1][2], {"state": "closed", "state_reason": reason})
        self.assertEqual(len(self.writes), 2)

    def test_dispatch_and_replay(self):
        self.cli("dispatch", "69", body=ORDER)
        self.cli("dispatch", "69", body=ORDER)
        self.assertEqual([x[0] for x in self.writes], ["POST", "PATCH"])
        self.assertIn(URL + "#issuecomment-77", self.issue["body"])
        self.assertEqual(set(self.writes[-1][2]), {"body"})

    def test_concurrent_change(self):
        self.changed = True
        output = self.cli("dispatch", "69", body=ORDER, success=False)
        self.assertIn("#issuecomment-77", output)
        self.assertEqual(len(self.writes), 1)

    def test_dispatch_refuses_concurrent_duplicate_before_patch(self):
        def duplicate(cmd, **kwargs):
            result = self.gh(cmd, **kwargs)
            if "POST" in cmd:
                self.comments.append(dict(self.comments[0], id=78))
            return result
        self.mock.side_effect = duplicate
        self.cli("dispatch", "69", body=ORDER, success=False)
        self.assertEqual(len(self.writes), 1)

    def test_wrong_body_readback_fails(self):
        def wrong(cmd, **kwargs):
            result = self.gh(cmd, **kwargs)
            if "PATCH" in cmd:
                self.issue["body"] += "changed"
            return result
        self.mock.side_effect = wrong
        self.cli("dispatch", "69", body=ORDER, success=False)
        self.assertEqual(len(self.writes), 2)

    def test_board_failure_reports_created_issue_and_resumes_by_number(self):
        self.config["board"] = dict(owner_kind="organization", owner="owner", number=1,
                                    create={"Status": "Todo"}, close={"Status": "Done"})
        with patch.object(fm, "Board") as board:
            board.return_value.apply.side_effect = RuntimeError("failed")
            self.assertIn("board 69", self.create(success=False))
            self.assertEqual(board.call_args.args[-1], {"Status": "Todo"})
            board.return_value.apply.side_effect = None
            self.cli("board", "69", "--field", "Status=Todo")
            self.cli("close", "69")
            self.assertEqual(board.call_args.args[-1], {"Status": "Done"})
            self.assertEqual(board.return_value.apply.call_count, 3)
            board.return_value.apply.assert_called_with("I")
        self.assertEqual([x[0] for x in self.writes], ["POST", "PATCH"])

    def test_ambiguous_post_checked_once(self):
        self.lose = True
        self.create()
        self.cli("dispatch", "69", body=ORDER)
        self.cli("close", "69")
        self.assertEqual([x[0] for x in self.writes], ["POST", "POST", "PATCH", "PATCH"])

    def test_unknown_post_never_replayed(self):
        def lose(cmd, **kwargs):
            if "POST" in cmd:
                self.writes.append(cmd)
                raise subprocess.TimeoutExpired(cmd, 30)
            return self.gh(cmd, **kwargs)
        self.mock.side_effect = lose
        self.create(success=False)
        self.assertEqual(len(self.writes), 1)

    def test_dry_run_all_commands(self):
        self.config["board"] = dict(owner_kind="user", owner="owner", number=1,
                                    create={"Status": "Todo"}, close={"Status": "Done"})
        with patch.object(fm, "Board") as board:
            self.create(dry=True)
            self.cli("comment", "69", body=COMMENT, dry=True)
            self.cli("dispatch", "69", body=ORDER, dry=True)
            self.cli("close", "69", dry=True)
            self.cli("board", "69", "--field", "Status=In Progress", dry=True)
            self.assertEqual(board.call_count, 3)
        self.assertFalse(self.writes)

    def test_invalid_config_target_and_fields(self):
        for key in list(self.config):
            with patch.dict(self.config):
                del self.config[key]
                self.create(success=False)
        self.cli("board", "69", success=False)
        self.cli("create", "--title", "T", "--type", "Bug", "--field", "bad", body="x", success=False)
        self.assertFalse(self.mock.called)
        for change in ({"pull_request": {}}, {"labels": []}, {"html_url": URL + "0"}):
            with patch.dict(self.issue, change):
                self.cli("close", "69", success=False)
        self.assertFalse(self.writes)


class DispatchBoardTests(CommandCase):
    LINE = f"需求单  #145，确认版正文 https://github.com/{REPO}/issues/145"

    def setUp(self):
        super().setUp()
        self.config["board"] = dict(owner_kind="user", owner="owner", number=1,
                                    create={"Status": "Todo"}, close={"Status": "Done"},
                                    dispatch={"Status": "In Progress"})
        self.parent = dict(self.issue, number=145, node_id="R", html_url=URL.replace("69", "145"))
        self.graph = self.enterContext(patch.object(fm.Api, "graphql", side_effect=self.graphql))
        self.reset_order()

    def reset_order(self):
        self.issue["body"] = SIGN + "\n正文"
        self.comments.clear()
        self.writes.clear()
        self.reads = []
        self.values = {"I": {}, "R": {}}
        self.updates = []
        self.failure = None

    def gh(self, cmd, **kwargs):
        if cmd[2] in (ISSUES + "/145", ISSUES + "/156"):
            self.assertIn("GET", cmd)
            self.reads.append(cmd[2])
            if self.failure == "read":
                return subprocess.CompletedProcess(cmd, 1, b"", b"HTTP 403")
            return subprocess.CompletedProcess(cmd, 0, json.dumps(self.parent).encode(), b"")
        return super().gh(cmd, **kwargs)

    def graphql(self, query, **variables):
        def page(nodes):
            return {"nodes": nodes, "pageInfo": {"hasNextPage": False}}

        project = {"id": "P"}
        if "projectV2(" in query:
            if self.failure == "fields":
                raise RuntimeError("unavailable")
            fields = [{"id": k, "name": k, "options": [{"id": v, "name": v}]}
                      for k, v in (("Status", "In Progress"), ("Priority", "High"))]
            return {"owner": {"projectV2": dict(project, fields=page(fields))}}
        if "projectItems(" in query:
            issue = variables["issue"]
            item = {"id": "item-" + issue, "project": project, "isArchived": False}
            return {"node": {"id": issue, "projectItems": page([item])}}
        item = variables["item"]
        issue = item.removeprefix("item-")
        if "fieldValues(" in query:
            rows = [{"field": {"id": k}, "optionId": v} for k, v in self.values[issue].items()]
            return {"node": dict(id=item, project=project, content={"id": issue}, fieldValues=page(rows))}
        self.assertIn("updateProjectV2ItemFieldValue", query)
        if self.failure == (issue, variables["field"]):
            raise RuntimeError("permission")
        self.updates.append((issue, variables["field"]))
        self.values[issue][variables["field"]] = variables["option"]
        return {}

    def dispatch(self, line=LINE, **kwargs):
        return self.cli("dispatch", "69", body=ORDER + "\n" + line, **kwargs)

    def test_dispatch_board_order(self):
        out = self.dispatch("")
        self.assertEqual([w[0] for w in self.writes], ["POST", "PATCH"])
        self.assertIn(URL + "#issuecomment-77", self.issue["body"])
        self.assertEqual(self.values["I"], {"Status": "In Progress"})
        self.assertLess(out.index("派单指针已核对"), out.index("设置 Status=In Progress"))

    def test_dispatch_board_dry_run(self):
        self.values["R"]["Status"] = "In Progress"
        out = self.dispatch(dry=True)
        for text in ("发布派单", "#69", "#145", "owner Project #1", "已入板",
                     "设置 Status=In Progress", "已符合 Status=In Progress"):
            self.assertIn(text, out)
        self.assertFalse(self.writes or self.updates)

    def test_dispatch_board_requirement(self):
        ref = f"需求单　[#156 确认版](https://github.com/{REPO}/issues/156)"
        # Template, then the requirement lines of #147, #155 and #157 with the fixture repo.
        for task, number, line in [
            ("template", 145, self.LINE),
            (147, 145, f"需求单　[#145 确认版](https://github.com/{REPO}/issues/145)。负责人已确认示例需求。执行端 example-win-codex，"
                       "开发用应用默认模型和推理强度。新开独立开发会话，确认本单绑定 v1。没有概要设计、子需求和前置开发任务。"
                       "请按示例需求执行。"),
            (155, 145, f"需求单　[#145 确认版](https://github.com/{REPO}/issues/145) · "
                       f"[#145 验收核对](https://github.com/{REPO}/issues/145#issuecomment-900000) · "
                       f"[#147 合并记录](https://github.com/{REPO}/issues/147#issuecomment-900001) · "
                       f"[安装回报](https://github.com/{REPO}/issues/147#issuecomment-900002) · "
                       f"[大副核对](https://github.com/{REPO}/issues/147#issuecomment-900003)。"
                       "已落地行为以示例版本为准。"),
            (157, 156, f"需求单　[#156 确认版](https://github.com/{REPO}/issues/156)。负责人已确认示例需求。"),
            ("plain note", 156, ref + "。见 #156 第 7、8 节。"),
            ("repeated title", 156, ref + "。见 #156 确认版第 7、8 节。"),
            ("comment title", 156, ref + f" · [#156 确认版验收核对](https://github.com/{REPO}/issues/156#issuecomment-1)"),
        ]:
            with self.subTest(task=task):
                self.reset_order()
                self.parent.update(number=number, html_url=URL.replace("69", str(number)))
                self.dispatch(line)
                self.assertEqual(self.reads, [f"{ISSUES}/{number}"])
                self.assertEqual(self.updates, [("I", "Status"), ("R", "Status")])
                self.assertEqual(self.values["R"], {"Status": "In Progress"})

    def test_dispatch_board_task_only(self):
        other = self.LINE.replace("145", "156")
        ref = f"需求单　[#145 确认版](https://github.com/{REPO}/issues/145)"
        for line in ("", "需求单  未定", self.LINE.replace("145", "69"), self.LINE.replace(REPO, "other/repo"),
                     self.LINE.replace("#145", "#156"), self.LINE + "\n" + other,
                     self.LINE + " · [#156 确认版](https://github.com/owner/repo/issues/156)",
                     ref + f"。[#156 确认版](https://github.com/{REPO}/issues/156)",
                     ref + f"。 #156，确认版正文 https://github.com/{REPO}/issues/156",
                     "> " + self.LINE, "```text\n" + self.LINE + "\n```", "~~~\n" + self.LINE + "\n~~~"):
            with self.subTest(line=line):
                self.reset_order()
                self.dispatch(line)
                self.assertFalse(self.reads)
                self.assertEqual(self.updates, [("I", "Status")])
        for change in ({"state": "closed"}, {"labels": []}, {"pull_request": {}}):
            with self.subTest(change=change), patch.dict(self.parent, change):
                self.reset_order()
                self.dispatch()
                self.assertEqual(self.reads, [ISSUES + "/145"])
                self.assertEqual(self.updates, [("I", "Status")])

    def test_dispatch_board_disabled(self):
        del self.config["board"]["dispatch"]
        for board in (self.config["board"], None):
            with self.subTest(board=board):
                self.reset_order()
                self.config["board"] = board
                self.assertEqual(self.dispatch(dry=True), f"[dry-run] {REPO} #69\n发布派单 {ORDER.splitlines()[1]}，"
                                 f"更新顶部链接和指针块 → {URL}#issuecomment-<new>\n")
                self.assertEqual(self.dispatch(), f"评论 {URL}#issuecomment-77\n派单指针已核对\n")
                self.assertEqual(self.dispatch(), f"指针已指向 {URL}#issuecomment-77\n")
                self.assertFalse(self.reads or self.graph.called)

    def test_dispatch_board_invalid_config(self):
        for value in (None, {}, [], {" ": "Todo"}, {"Status": ""}, {"Status": 1}):
            with self.subTest(value=value):
                self.config["board"]["dispatch"] = value
                self.assertIn("dispatch", self.dispatch(success=False))
        self.assertFalse(self.writes or self.graph.called)
        self.assertEqual(self.cli("comment", "69", body=COMMENT), f"评论 {URL}#issuecomment-77\n")

    def test_dispatch_board_skip_matching(self):
        self.config["board"]["dispatch"]["Priority"] = "High"
        self.values["I"] = {"Status": "In Progress", "Priority": "High"}
        self.values["R"] = {"Status": "In Progress"}
        self.dispatch()
        self.assertEqual(self.updates, [("R", "Priority")])
        self.updates.clear()
        self.dispatch()
        self.assertFalse(self.updates)

    def test_dispatch_stops_before_board(self):
        self.changed = True
        self.assertIn("正文已变化", self.dispatch(success=False))
        self.assertIn("同版派单内容冲突", self.dispatch("", success=False))
        self.graph.assert_not_called()
        self.assertFalse(self.reads)
        self.dispatch()
        self.assertEqual(len(self.comments), 1)
        self.assertEqual(self.updates, [("I", "Status"), ("R", "Status")])

    def test_dispatch_requirement_read_error(self):
        for change in (None, {"html_url": URL}, {"number": 1}, {"node_id": ""}, {"state": None}, {"labels": None}):
            with self.subTest(change=change), patch.dict(self.parent, change or {}):
                self.reset_order()
                self.failure = "read" if change is None else None
                out = self.dispatch(success=False)
                self.assertIn("#145", out)
                self.assertIn("重跑", out)
                self.assertEqual(self.updates, [("I", "Status")])

    def test_dispatch_board_resume(self):
        self.config["board"]["dispatch"]["Priority"] = "High"
        for failure, number in (("fields", 69), (("I", "Status"), 69), (("R", "Priority"), 145)):
            with self.subTest(failure=failure):
                self.reset_order()
                self.failure = failure
                out = self.dispatch(success=False)
                error = out.split("错误：")[-1]
                self.assertIn(f"#{number}", error)
                self.assertIn(f"board {number}", error)
                self.assertIn("Priority", error)
                self.assertIn("High", error)
                self.assertEqual("Status" in error, number == 69)
                self.assertIn(URL + "#issuecomment-77", self.issue["body"])
                self.failure = None
                self.dispatch()
                self.assertEqual(len(self.comments), 1)
                self.assertEqual([w[0] for w in self.writes], ["POST", "PATCH"])
                self.assertEqual(self.updates, [(key, field) for key in ("I", "R")
                                                for field in ("Status", "Priority")])


class TransportTests(unittest.TestCase):
    @patch("time.sleep")
    @patch("subprocess.run")
    def test_retry_limit_and_graphql_error(self, run, sleep):
        transient = subprocess.CompletedProcess([], 1, b"", b"gh: HTTP 503")
        run.side_effect = [transient, transient, subprocess.CompletedProcess([], 0, b"{}", b"")]
        api = fm.Api(False)
        self.assertEqual(api.get("path"), {})
        self.assertEqual(run.call_count, 3)
        run.side_effect = None
        run.return_value = transient
        with self.assertRaises(TimeoutError):
            api.get("path")
        self.assertEqual(run.call_count, 6)
        run.return_value = subprocess.CompletedProcess([], 0, b'{"errors":[{}]}', b"")
        with self.assertRaises(RuntimeError):
            api.graphql("query { viewer { login } }")
        run.return_value = subprocess.CompletedProcess([], 1, b"", b"HTTP 403")
        with self.assertRaises(RuntimeError):
            api.get("path")
        self.assertEqual(run.call_count, 8)

    @patch("subprocess.run")
    def test_transport_dry_run_guard(self, run):
        api = fm.Api(True)
        with self.assertRaises(RuntimeError):
            api.graphql("mutation { test }")
        with self.assertRaises(RuntimeError):
            api.write("POST", ISSUES, {})
        run.assert_not_called()
