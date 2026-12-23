import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import watch
from first_mate_dispatch import check_comment, prepare


REPO = "example/private-project"
URL = f"https://github.com/{REPO}/issues/69#issuecomment-"
SIGN = "大副｜Codex｜`session-1`"
LINE = "> 唯一当前派单："
TAIL = "| 关口 | 状态 |\n|---|---|\n| 派单 | v1 |\n\n# 需求卡\n保留空格  \n"
MESSAGE = SIGN + """
【大副 · #69 派开发任务 v1：更新工具】

```agent-waker-dispatch
{"version":"v1","endpoint":"host-codex","first_mate_session_id":"session-1"}
```

```text
目标
```"""
NEXT = MESSAGE.replace("v1", "v2")
OLD = {"id": 42, "body": MESSAGE}
BODY = SIGN + "\n" + LINE + URL + '42\n\n```agent-waker-pointer\n{"version":"v1","comment_id":42}\n```\n' + TAIL


class DispatchTests(unittest.TestCase):
    def test_initial_with_and_without_placeholder(self):
        for placeholder in ("", LINE + "—\n", LINE + "—（指针格式见 `rule/project/README.md`）\n"):
            with self.subTest(placeholder=placeholder):
                source = SIGN + "\n" + placeholder + TAIL
                cid, current, render = prepare(REPO, 69, source, [], MESSAGE)
                self.assertIsNone(cid)
                self.assertFalse(current)
                self.assertEqual(render(42), BODY)
                self.assertEqual(watch.first_json(watch.POINTER, render(42)), {"version": "v1", "comment_id": 42})
                self.assertEqual(watch.first_json(watch.DISPATCH, MESSAGE)["version"], "v1")

    def test_increment_preserves_other_fields_table_and_crlf(self):
        source = BODY.replace('42}', '42,"extra":"保留"}').replace("\n", "\r\n")
        _, _, render = prepare(REPO, 69, source, [OLD], NEXT)
        expected = source.replace("v1", "v2", 1).replace("42", "43")
        self.assertEqual(render(43), expected)

    def test_resume_after_comment_and_after_pointer(self):
        existing = {"id": 43, "body": NEXT}
        for source, comments, message, target, current in (
            (SIGN + "\n" + TAIL, [OLD], MESSAGE, 42, False),
            (BODY, [OLD], MESSAGE, 42, True),
            (BODY, [OLD, existing], NEXT, 43, False),
        ):
            self.assertEqual(prepare(REPO, 69, source, comments, message)[:2], (target, current))

    def test_reject_conflicting_or_stale_history(self):
        for comments in ([], [OLD, OLD], [OLD, {"id": 43, "body": NEXT + "不同"}],
                         [OLD, {"id": 43, "body": NEXT.replace("v2", "v3")}],
                         [{"id": 42, "body": NEXT}]):
            with self.subTest(comments=comments), self.assertRaises(RuntimeError):
                prepare(REPO, 69, BODY, comments, NEXT)
        with self.assertRaises(RuntimeError):
            prepare(REPO, 69, SIGN + "\n" + TAIL, [OLD], NEXT)

    def test_reject_broken_pointer(self):
        for body in ("", "  ", "无署名", BODY + BODY, BODY.replace(LINE, ""),
                     BODY.replace("issues/69", "issues/70"), BODY.replace(REPO, "owner/repo"),
                     BODY.replace("42}", "43}"), BODY.replace("42}", '42,"state":"等负责人"}'),
                     BODY.replace("42}", '42,"comment_id":42}'), BODY.replace("42}", "true}"),
                     BODY.replace("```agent-waker-pointer", "``agent-waker-pointer"),
                     BODY.replace("v1", "v0"), BODY.replace("42}", "42"), BODY + LINE + "—"):
            with self.subTest(body=body), self.assertRaises(RuntimeError):
                prepare(REPO, 69, body, [OLD], NEXT)

    def test_invalid_message(self):
        for message in (NEXT.replace("v2", "v3"), NEXT.replace("v2", "v1", 1),
                        NEXT.replace("#69", "#690"), NEXT.replace("session-1", "wrong", 1),
                        NEXT.replace("host-codex", " "), NEXT + "\n" + NEXT,
                        NEXT.replace("```text", "```agent-waker-binding"), NEXT.replace("v2", "bad")):
            with self.subTest(message=message), self.assertRaises(RuntimeError):
                prepare(REPO, 69, BODY, [OLD], message)

    def test_damaged_pointer_cannot_be_treated_as_initial(self):
        for damaged in ("``agent-waker-pointer\n{}\n```", "```agent-waker-pointer", "agent-waker-pointer\n{}"):
            with self.subTest(damaged=damaged), self.assertRaises(RuntimeError):
                prepare(REPO, 69, SIGN + "\n" + damaged + "\n" + TAIL, [], MESSAGE)

    def test_reuse_requires_valid_comment_id(self):
        with self.assertRaises(RuntimeError):
            prepare(REPO, 69, SIGN + "\n" + TAIL, [{"id": None, "body": MESSAGE}], MESSAGE)


class CommentTests(unittest.TestCase):
    def test_duty_record_and_ordinary_fence(self):
        check_comment(SIGN + "\r\n【大副 · 值班记录】\r\n```text\r\n说明\r\n```")
        check_comment(SIGN + "\n【大副 · #69 说明】\n保留 `agent-waker-pointer`")

    def test_reject_invalid_header_empty_text_and_machine_fences(self):
        for message in (SIGN + "\n【大副 · 记录】\n  ", SIGN + "\n记录\n正文",
                        "大副｜Codex｜``\n【大副 · 记录】\n正文", MESSAGE,
                        SIGN + "\n【大副 · 记录】\n~~~agent-waker-other\n{}\n~~~"):
            with self.subTest(message=message), self.assertRaises(RuntimeError):
                check_comment(message)
