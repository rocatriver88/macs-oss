"""Resolve and verify GitHub Projects v2 single-select updates for first_mate."""

import time


FIELDS = """
query($owner: String!, $number: Int!, $cursor: String) {
  owner: OWNER_KIND(login: $owner) {
    projectV2(number: $number) {
      id
      fields(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes { ... on ProjectV2SingleSelectField { id name options { id name } } }
      }
    }
  }
}"""
ITEMS = """
query($issue: ID!, $cursor: String) {
  node(id: $issue) {
    ... on Issue {
      id
      projectItems(first: 100, after: $cursor, includeArchived: true) {
        pageInfo { hasNextPage endCursor }
        nodes { id isArchived project { id } }
      }
    }
  }
}"""
VALUES = """
query($item: ID!, $cursor: String) {
  node(id: $item) {
    ... on ProjectV2Item {
      id project { id } content { ... on Issue { id } }
      fieldValues(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes { ... on ProjectV2ItemFieldSingleSelectValue {
          field { ... on ProjectV2SingleSelectField { id } } optionId
        } }
      }
    }
  }
}"""
ADD = """
mutation($project: ID!, $issue: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $issue}) { item { id } }
}"""
UPDATE = """
mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field, value: {singleSelectOptionId: $option}
  }) { projectV2Item { id } }
}"""


def _named(nodes, name):
    matches = [node for node in nodes if node.get("name") == name]
    if len(matches) != 1:
        raise RuntimeError(f"看板单选字段或选项缺失或重名：{name}")
    return matches[0]


class Board:
    def __init__(self, api, config, fields):
        self.api = api
        self.label = f"{config['owner']} Project #{config['number']}"
        query = FIELDS.replace("OWNER_KIND", config["owner_kind"])
        project, nodes = self._pages(query, "fields", owner=config["owner"], number=config["number"])
        self.project = project["id"]
        self.targets = {}
        for name, value in fields.items():
            field = _named(nodes, name)
            option = _named(field["options"], value)
            self.targets[field["id"]] = (option["id"], f"{name}={value}")

    def _pages(self, query, key, **variables):
        cursor = None
        nodes = []
        while True:
            data = self.api.graphql(query, cursor=cursor, **variables)
            parent = (data.get("owner") or {}).get("projectV2") if key == "fields" else data.get("node")
            if not parent or not parent.get("id") or not parent.get(key):
                raise RuntimeError(f"无法读取 {self.label} 的 {key}")
            page = parent[key]
            if not isinstance(page.get("nodes"), list) or None in page["nodes"]:
                raise RuntimeError(f"{self.label} 的 {key} 返回不完整")
            nodes.extend(page["nodes"])
            info = page["pageInfo"]
            if not info["hasNextPage"]:
                return parent, nodes
            if not info.get("endCursor") or info["endCursor"] == cursor:
                raise RuntimeError(f"看板 {key} 分页失败")
            cursor = info["endCursor"]

    def _item(self, issue):
        node, items = self._pages(ITEMS, "projectItems", issue=issue)
        matches = [item for item in items if item["project"]["id"] == self.project]
        if node["id"] != issue or len(matches) > 1 or (matches and matches[0]["isArchived"]):
            raise RuntimeError("看板项归属异常、重复或已归档")
        return matches[0]["id"] if matches else None

    def _values(self, issue, item):
        node, values = self._pages(VALUES, "fieldValues", item=item)
        if (node["id"] != item or node["project"]["id"] != self.project
                or (node.get("content") or {}).get("id") != issue):
            raise RuntimeError("看板项的项目或 Issue 不匹配")
        current = {v["field"]["id"]: v["optionId"] for v in values if "field" in v}
        self.pending = [label for k, (option, label) in self.targets.items() if current.get(k) != option]
        return current

    def _write(self, query, read, before, expected, **variables):
        for attempt in range(3):
            try:
                self.api.graphql(query, project=self.project, **variables)
            except TimeoutError:
                current = read()
                if expected(current):
                    return current
                if current != before or attempt == 2:
                    raise RuntimeError(f"{self.label} 写入超时，读回与目标不符")
                time.sleep(2 ** attempt)
            else:
                current = read()
                if not expected(current):
                    raise RuntimeError(f"{self.label} 写后核对失败")
                return current

    def apply(self, node_id):
        self.pending = [label for _, label in self.targets.values()]
        item = self._item(node_id)
        print(f"{self.label}：{'已入板' if item else '加入看板'}")
        if not item and not self.api.dry_run:
            item = self._write(ADD, lambda: self._item(node_id), None, bool, issue=node_id)
        values = self._values(node_id, item) if item and self.targets else {}
        for field, (option, label) in self.targets.items():
            if values.get(field) == option:
                print(f"已符合 {label}")
                continue
            print(f"设置 {label}")
            if not self.api.dry_run:
                values = self._write(
                    UPDATE, lambda: self._values(node_id, item), values,
                    lambda current: current.get(field) == option,
                    item=item, field=field, option=option,
                )
        if not self.api.dry_run and any(values.get(k) != v[0] for k, v in self.targets.items()):
            raise RuntimeError(f"{self.label} 字段核对失败")
