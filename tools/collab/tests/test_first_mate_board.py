import io
from contextlib import redirect_stdout
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from first_mate_board import Board  # noqa: E402


CONFIG = {"owner_kind": "user", "owner": "owner", "number": 1}
STATUS = {"name": "Status", "id": "status", "options": [
    {"name": "Todo", "id": "todo"}, {"name": "Done", "id": "done"}]}
PRIORITY = {"name": "Priority", "id": "priority", "options": [{"name": "High", "id": "high"}]}


def page(nodes, cursor=None):
    return {"nodes": nodes, "pageInfo": {"hasNextPage": bool(cursor), "endCursor": cursor}}


class BoardTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.api = Mock(dry_run=False)
        self.api.graphql.side_effect = self.graphql
        self.writes = []
        self.fields = [STATUS, PRIORITY]
        self.item = None
        self.values = {}
        self.fail = None

    def graphql(self, query, **variables):
        cursor = variables.get("cursor")
        if "projectV2(" in query:
            fields = page(self.fields) if cursor else page([{}], "next")
            return {"owner": {"projectV2": {"id": "project", "fields": fields}}}
        if "projectItems(" in query:
            items = [{"id": self.item, "project": {"id": "project"}, "isArchived": False}] if self.item else []
            other = {"id": "other", "project": {"id": "elsewhere"}, "isArchived": False}
            return {"node": {"id": "issue", "projectItems": page(items) if cursor else page([other], "next")}}
        if "fieldValues(" in query:
            values = [{"field": {"id": k}, "optionId": v} for k, v in self.values.items()]
            return {"node": {"id": self.item, "project": {"id": "project"}, "content": {"id": "issue"},
                             "fieldValues": page(values) if cursor else page([{}], "next")}}
        self.assertTrue(query.strip().startswith("mutation"))
        self.assertEqual(variables["project"], "project")
        self.writes.append(variables)
        if self.fail == "before":
            raise TimeoutError()
        if self.fail == "permission":
            raise RuntimeError("permission")
        if "addProjectV2ItemById" in query:
            self.assertEqual(variables["issue"], "issue")
            self.item = "item"
        else:
            self.assertIn("updateProjectV2ItemFieldValue", query)
            self.assertEqual(variables["item"], "item")
            if self.fail != "ignored":
                self.values[variables["field"]] = variables["option"]
        if self.fail == "after":
            raise TimeoutError()
        return {}

    def test_add_set_multiple_fields_paginated_then_reuse(self):
        board = Board(self.api, CONFIG, {"Status": "Todo", "Priority": "High"})
        board.apply("issue")
        self.assertEqual(self.values, {"status": "todo", "priority": "high"})
        self.assertEqual(len(self.writes), 3)
        board.apply("issue")
        self.assertEqual(len(self.writes), 3)

    def test_add_only_and_change_only_requested_field(self):
        Board(self.api, CONFIG, {}).apply("issue")
        self.assertEqual(len(self.writes), 1)
        self.values = {"priority": "high", "status": "todo"}
        Board(self.api, CONFIG, {"Status": "Done"}).apply("issue")
        self.assertEqual(self.values, {"status": "done", "priority": "high"})
        self.assertEqual(len(self.writes), 2)

    def test_preflight_rejects_unknown_or_ambiguous_targets(self):
        for fields in ([], [{}], [STATUS, STATUS], [dict(STATUS, options=[])],
                       [dict(STATUS, options=STATUS["options"] * 2)]):
            with self.subTest(fields=fields), self.assertRaises(RuntimeError):
                self.fields = fields
                Board(self.api, CONFIG, {"Status": "Todo"})
        self.assertFalse(self.writes)

    def test_dry_run_existing_and_missing(self):
        self.api.dry_run = True
        for self.item in (None, "item"):
            with redirect_stdout(io.StringIO()) as out:
                Board(self.api, CONFIG, {"Status": "Done"}).apply("issue")
            self.assertIn("Done", out.getvalue())
        self.assertFalse(self.writes)

    def test_mismatched_item_rejected_before_update(self):
        board = Board(self.api, CONFIG, {"Status": "Done"})
        self.api.graphql.side_effect = [
            {"node": {"id": "issue", "projectItems": page([
                {"id": "item", "project": {"id": "project"}, "isArchived": False}])}},
            {"node": {"id": "item", "project": {"id": "project"},
                      "content": {"id": "wrong"}, "fieldValues": page([])}},
        ]
        with self.assertRaises(RuntimeError):
            board.apply("issue")

    def test_unreadable_item_never_triggers_add(self):
        board = Board(self.api, CONFIG, {})
        self.api.graphql.side_effect = [
            {"node": {"id": "issue", "projectItems": page([None])}},
        ]
        with self.assertRaises(RuntimeError):
            board.apply("issue")

    def test_timeout_after_commit_reconciles_before_retry(self):
        self.fail = "after"
        Board(self.api, CONFIG, {"Status": "Done"}).apply("issue")
        self.assertEqual(len(self.writes), 2)

    @patch("time.sleep")
    def test_timeout_exhausted_and_permanent_failure(self, sleep):
        for self.fail, count in (("before", 3), ("permission", 1)):
            self.writes.clear()
            with self.assertRaises(RuntimeError):
                Board(self.api, CONFIG, {}).apply("issue")
            self.assertEqual(len(self.writes), count)

    def test_silent_update_failure(self):
        self.fail = "ignored"
        self.item = "item"
        with self.assertRaises(RuntimeError):
            Board(self.api, CONFIG, {"Status": "Done"}).apply("issue")
        self.assertEqual(len(self.writes), 1)
