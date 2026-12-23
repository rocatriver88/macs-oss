#!/usr/bin/env bash
# New-track missed-reply read-only GitHub query helper.
# Run via Git Bash on Windows (or bash on macOS/Linux):
#   bash "<W>/missed-check-query.sh" [--project <name>]                  # list open managed issues
#   bash "<W>/missed-check-query.sh" [--project <name>] <comment_id>     # fetch one missing dispatch comment
# Reads repository, managed_label (and duty_issue in projects mode) from
# $MACS_CONFIG or <script-dir>/config.json. Project may also be set via $MACS_PROJECT.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="${MACS_CONFIG:-$SCRIPT_DIR/config.json}"

if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "ERROR: config file not found: $CONFIG_FILE" >&2
  exit 1
fi

PROJECT_ARG=""
COMMENT_ID=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --project)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "ERROR: --project requires a project name" >&2
        exit 1
      fi
      PROJECT_ARG="$2"
      shift 2
      ;;
    --project=*)
      PROJECT_ARG="${1#--project=}"
      if [[ -z "$PROJECT_ARG" ]]; then
        echo "ERROR: --project requires a project name" >&2
        exit 1
      fi
      shift
      ;;
    -*)
      echo "ERROR: unknown option: $1" >&2
      exit 1
      ;;
    *)
      if [[ -n "$COMMENT_ID" ]]; then
        echo "ERROR: unexpected extra argument: $1" >&2
        exit 1
      fi
      COMMENT_ID="$1"
      shift
      ;;
  esac
done

if [[ -z "$PROJECT_ARG" && -n "${MACS_PROJECT:-}" ]]; then
  PROJECT_ARG="$MACS_PROJECT"
fi

PYTHON_BIN="python"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python3"
fi

CONFIG_META="$(
  "$PYTHON_BIN" - "$CONFIG_FILE" "$PROJECT_ARG" "$SCRIPT_DIR" <<'PY'
import json, pathlib, sys

cfg_path = pathlib.Path(sys.argv[1]).resolve()
project_arg = sys.argv[2].strip()
script_dir = pathlib.Path(sys.argv[3]).resolve()

watch_file = script_dir / "watch.py"
if not watch_file.is_file():
    raise SystemExit(
        f"watch.py not found alongside missed-check-query.sh ({watch_file}); refusing to query without config validation"
    )

with open(cfg_path, encoding="utf-8-sig") as fh:
    raw_cfg = json.load(fh)
raw_gh = str(raw_cfg.get("gh_path") or "").strip() if isinstance(raw_cfg, dict) else ""

sys.path.insert(0, str(script_dir))
import watch
try:
    cfg = watch.load_config(cfg_path)
    watch.configure(cfg, base_dir=cfg_path.parent)
    selected = watch._select_project_for_resolution(project_arg or None)
except Exception as err:
    raise SystemExit(str(err))

mode = "projects" if "projects" in cfg else "legacy"
repo = str(selected.get("escalate_repo") or "").strip()
label = str(selected.get("managed_label") or "").strip()
duty_str = str(selected.get("duty_issue") or "").strip() if mode == "projects" else ""
gh_path = str(watch.GH) if raw_gh else ""
if "/" not in repo or not label:
    raise SystemExit("config must specify 'repository' (owner/name) and 'managed_label'")
owner, name = repo.split("/", 1)
sys.stdout.buffer.write("\n".join([mode, owner, name, label, duty_str, gh_path, "END"]).encode("utf-8") + b"\n")
PY
)"

{
  IFS= read -r CONFIG_MODE
  IFS= read -r REPO_OWNER
  IFS= read -r REPO_NAME
  IFS= read -r MANAGED_LABEL
  IFS= read -r DUTY_ISSUE
  IFS= read -r CONFIG_GH
} <<< "$CONFIG_META"
GH_BIN="${MACS_GH:-${CONFIG_GH:-gh}}"

if [[ -n "$COMMENT_ID" ]]; then
  if [[ ! "$COMMENT_ID" =~ ^[0-9]+$ ]]; then
    echo "ERROR: comment_id must be numeric: $COMMENT_ID" >&2
    exit 1
  fi
  if [[ "$CONFIG_MODE" == "legacy" ]]; then
    "$GH_BIN" api "repos/${REPO_OWNER}/${REPO_NAME}/issues/comments/${COMMENT_ID}" --jq '
      def dsp($t): ([ ($t // "") | scan("```agent-waker-dispatch\\s*\\r?\\n([\\s\\S]*?)\\r?\\n```") | .[0] | try fromjson catch empty | select(type == "object") ][0] // null);
      ((.body // "") | gsub("\r"; "") | split("\n")) as $ls |
      {
        id,
        created_at,
        updated_at,
        head2: [(($ls[0] // "")[0:8]), ((($ls[1:] | map(sub("^\\s+"; "")) | map(select(length > 0)) | .[0] // ""))[0:200])],
        dispatch: dsp(.body)
      } | tojson
    '
    exit 0
  fi

  COMMENT_JSON="$("$GH_BIN" api "repos/${REPO_OWNER}/${REPO_NAME}/issues/comments/${COMMENT_ID}")"
  DUTY_JSON="$("$GH_BIN" api "repos/${REPO_OWNER}/${REPO_NAME}/issues/${DUTY_ISSUE}")"
  printf '%s\0%s' "$COMMENT_JSON" "$DUTY_JSON" | "$PYTHON_BIN" -c '
import json, re, sys

DSP_RE = re.compile(r"```agent-waker-dispatch\s*\r?\n([\s\S]*?)\r?\n```")
FM_HEADER_RE = re.compile(r"^大副｜[^｜]*｜\s*`?([A-Za-z0-9_-]+)`?(?![A-Za-z0-9_-])")
EMPTY_VALUES = {"", "-", "—", "无", "空", "待登记", "00000000-0000-0000-0000-000000000000"}

def first_json(pattern, text):
    for m in pattern.finditer(text or ""):
        try:
            obj = json.loads(m.group(1))
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(obj, dict):
            return obj
    return None

def table_rows(section_text):
    for line in (section_text or "").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        inner = s[1:]
        if inner.endswith("|"):
            inner = inner[:-1]
        cells = [c.strip() for c in inner.split("|")]
        if cells and all(set(c) <= {"-", ":", " "} for c in cells):
            continue
        yield cells

def extract_project_first_mates(duty_body):
    sids = set()
    for heading in ("当前在岗大副", "备用大副"):
        m = re.search(rf"^## {heading}[ \t]*(?:\r?\n(.*?))?(?=^## |\Z)", duty_body or "", re.MULTILINE | re.DOTALL)
        if not m:
            continue
        rows = list(table_rows(m.group(1) or ""))
        if not rows:
            continue
        headers = [c.strip() for c in rows[0]]
        has_header = "会话 ID" in headers
        col = headers.index("会话 ID") if has_header else 0
        for row in (rows[1:] if has_header else rows):
            if col >= len(row):
                continue
            val = row[col].strip().strip("`")
            if not val or val in EMPTY_VALUES or "<" in val or ">" in val:
                continue
            if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", val):
                sids.add(val)
    return sids

raw_comment, raw_duty = sys.stdin.buffer.read().decode("utf-8").split("\x00", 1)
comment = json.loads(raw_comment)
duty = json.loads(raw_duty)
project_first_mates = extract_project_first_mates((duty or {}).get("body") or "")

body = (comment.get("body") or "").replace("\r", "")
lines = body.split("\n")
r1 = lines[0] if lines else ""
r2 = next((ln.lstrip() for ln in lines[1:] if ln.lstrip()), "")
l2 = r2[:200]
if r2.startswith("【大副"):
    m = FM_HEADER_RE.match(r1.strip())
    if not (m and m.group(1) in project_first_mates):
        l2 = ""

out = {
    "id": comment.get("id"),
    "created_at": comment.get("created_at"),
    "updated_at": comment.get("updated_at"),
    "head2": [r1[:8], l2],
    "dispatch": first_json(DSP_RE, comment.get("body")),
}
sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
'
  exit 0
fi

if [[ "$CONFIG_MODE" == "legacy" ]]; then
  "$GH_BIN" api graphql \
    -f owner="$REPO_OWNER" \
    -f name="$REPO_NAME" \
    -f label="$MANAGED_LABEL" \
    -f query='query($owner: String!, $name: String!, $label: String!) {
      repository(owner: $owner, name: $name) {
        issues(states: OPEN, labels: [$label], first: 100) {
          nodes {
            number
            title
            body
            comments { totalCount }
            first10: comments(first: 10) { nodes { id: databaseId created_at: createdAt updated_at: updatedAt body } }
            last30: comments(last: 30) { nodes { id: databaseId created_at: createdAt updated_at: updatedAt body } }
          }
        }
      }
    }' \
    --jq '
      def ptr($t): ([ ($t // "") | scan("```agent-waker-pointer\\s*\\r?\\n([\\s\\S]*?)\\r?\\n```") | .[0] | try fromjson catch empty | select(type == "object") ][0] // null);
      def dsp($t): ([ ($t // "") | scan("```agent-waker-dispatch\\s*\\r?\\n([\\s\\S]*?)\\r?\\n```") | .[0] | try fromjson catch empty | select(type == "object") ][0] // null);
      def bnds($t): [ ($t // "") | scan("```agent-waker-binding\\s*\\r?\\n([\\s\\S]*?)\\r?\\n```") | .[0] | try fromjson catch empty | select(type == "object") ];
      def slim($c):
        (($c.body // "") | gsub("\r"; "") | split("\n")) as $ls |
        ($ls[0] // "") as $r1 |
        (if ($r1 | startswith("组长｜") or startswith("工程师｜") or startswith("评审者｜")) then $r1[0:6] else "" end) as $l1 |
        (($ls[1:] | map(sub("^\\s+"; "")) | map(select(length > 0)) | .[0] // "")) as $r2 |
        (if ($r2 | startswith("【大副")) then $r2[0:200] else "" end) as $l2 |
        (dsp($c.body)) as $d |
        (bnds($c.body)) as $bs |
        {id: $c.id, created_at: $c.created_at, head2: [$l1, $l2]}
        + (if $c.updated_at != $c.created_at or $d != null or ($bs | length) > 0 then {updated_at: $c.updated_at} else {} end)
        + (if $d != null then {dispatch: $d} else {} end)
        + (if ($bs | length) > 0 then {bindings: $bs} else {} end);
      ({now_utc: (now | todateiso8601)} | tojson),
      (.data.repository.issues.nodes[] |
        (ptr(.body)) as $p |
        select(.comments.totalCount > 0 and (($p.state // "") != "等负责人")) |
        ((.first10.nodes + .last30.nodes) | unique_by(.id) | sort_by(.created_at) | map(slim(.))) as $cs |
        ({
          number,
          title: .title[0:40],
          pointer: $p,
          missing_dispatch_id: (if ($p.comment_id // null) != null and ([ $cs[].id ] | index($p.comment_id) == null) then $p.comment_id else null end),
          comments: $cs
        } | tojson)
      )
    '
  exit 0
fi

GRAPHQL_JSON="$(
  "$GH_BIN" api graphql \
    -f owner="$REPO_OWNER" \
    -f name="$REPO_NAME" \
    -f label="$MANAGED_LABEL" \
    -F dutyIssue="$DUTY_ISSUE" \
    -f query='query($owner: String!, $name: String!, $label: String!, $dutyIssue: Int!) {
      repository(owner: $owner, name: $name) {
        duty: issue(number: $dutyIssue) { body }
        issues(states: OPEN, labels: [$label], first: 100) {
          nodes {
            number
            title
            body
            comments { totalCount }
            first10: comments(first: 10) { nodes { id: databaseId created_at: createdAt updated_at: updatedAt body } }
            last30: comments(last: 30) { nodes { id: databaseId created_at: createdAt updated_at: updatedAt body } }
          }
        }
      }
    }'
)"

printf '%s' "$GRAPHQL_JSON" | "$PYTHON_BIN" -c '
import datetime, json, re, sys

PTR_RE = re.compile(r"```agent-waker-pointer\s*\r?\n([\s\S]*?)\r?\n```")
DSP_RE = re.compile(r"```agent-waker-dispatch\s*\r?\n([\s\S]*?)\r?\n```")
BND_RE = re.compile(r"```agent-waker-binding\s*\r?\n([\s\S]*?)\r?\n```")
FM_HEADER_RE = re.compile(r"^大副｜[^｜]*｜\s*`?([A-Za-z0-9_-]+)`?(?![A-Za-z0-9_-])")
EMPTY_VALUES = {"", "-", "—", "无", "空", "待登记", "00000000-0000-0000-0000-000000000000"}

def first_json(pattern, text):
    for m in pattern.finditer(text or ""):
        try:
            obj = json.loads(m.group(1))
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(obj, dict):
            return obj
    return None

def all_json(pattern, text):
    out = []
    for m in pattern.finditer(text or ""):
        try:
            obj = json.loads(m.group(1))
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out

def table_rows(section_text):
    for line in (section_text or "").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        inner = s[1:]
        if inner.endswith("|"):
            inner = inner[:-1]
        cells = [c.strip() for c in inner.split("|")]
        if cells and all(set(c) <= {"-", ":", " "} for c in cells):
            continue
        yield cells

def extract_project_first_mates(duty_body):
    sids = set()
    for heading in ("当前在岗大副", "备用大副"):
        m = re.search(rf"^## {heading}[ \t]*(?:\r?\n(.*?))?(?=^## |\Z)", duty_body or "", re.MULTILINE | re.DOTALL)
        if not m:
            continue
        rows = list(table_rows(m.group(1) or ""))
        if not rows:
            continue
        headers = [c.strip() for c in rows[0]]
        has_header = "会话 ID" in headers
        col = headers.index("会话 ID") if has_header else 0
        for row in (rows[1:] if has_header else rows):
            if col >= len(row):
                continue
            val = row[col].strip().strip("`")
            if not val or val in EMPTY_VALUES or "<" in val or ">" in val:
                continue
            if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", val):
                sids.add(val)
    return sids

def slim(comment, project_first_mates):
    body = (comment.get("body") or "").replace("\r", "")
    lines = body.split("\n")
    r1 = lines[0] if lines else ""
    l1 = r1[:6] if r1.startswith(("组长｜", "工程师｜", "评审者｜")) else ""
    r2 = next((ln.lstrip() for ln in lines[1:] if ln.lstrip()), "")
    l2 = ""
    if r2.startswith("【大副"):
        m = FM_HEADER_RE.match(r1.strip())
        if m and m.group(1) in project_first_mates:
            l2 = r2[:200]
    dsp = first_json(DSP_RE, comment.get("body"))
    bnds = all_json(BND_RE, comment.get("body"))
    item = {"id": comment.get("id"), "created_at": comment.get("created_at"), "head2": [l1, l2]}
    if comment.get("updated_at") != comment.get("created_at") or dsp is not None or bnds:
        item["updated_at"] = comment.get("updated_at")
    if dsp is not None:
        item["dispatch"] = dsp
    if bnds:
        item["bindings"] = bnds
    return item

payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
repo_data = ((payload or {}).get("data") or {}).get("repository") or {}
duty_body = ((repo_data.get("duty") or {}).get("body")) or ""
project_first_mates = extract_project_first_mates(duty_body)

now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
out_lines = [json.dumps({"now_utc": now_utc}, ensure_ascii=False)]

for node in ((repo_data.get("issues") or {}).get("nodes") or []):
    ptr = first_json(PTR_RE, node.get("body"))
    total = ((node.get("comments") or {}).get("totalCount")) or 0
    if total <= 0 or (isinstance(ptr, dict) and ptr.get("state") == "等负责人"):
        continue
    merged = {}
    for c in ((node.get("first10") or {}).get("nodes") or []) + ((node.get("last30") or {}).get("nodes") or []):
        merged[c["id"]] = c
    ordered = sorted(merged.values(), key=lambda c: (c.get("created_at") or "", c.get("id") or 0))
    cs = [slim(c, project_first_mates) for c in ordered]
    cid_set = {c["id"] for c in cs}
    ptr_cid = ptr.get("comment_id") if isinstance(ptr, dict) else None
    missing = ptr_cid if ptr_cid is not None and ptr_cid not in cid_set else None
    out_lines.append(
        json.dumps(
            {
                "number": node.get("number"),
                "title": (node.get("title") or "")[:40],
                "pointer": ptr,
                "missing_dispatch_id": missing,
                "comments": cs,
            },
            ensure_ascii=False,
        )
    )

sys.stdout.buffer.write(("\n".join(out_lines) + "\n").encode("utf-8"))
'
