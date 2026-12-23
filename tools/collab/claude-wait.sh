#!/usr/bin/env bash
# Run by the Claude dispatcher (组长) session on macOS/Linux as a background Bash task:
#   bash "<install_dir>/claude-wait.sh" --session-id <own local_... session ID> [data_dir]
# The optional --session-id registers the dispatcher session for the liveness check.
# Exits (waking the session) when watch.py drops notice-<batch>.txt; moving the file into delivered/
# is the delivery receipt the watcher reads.
# Default DATA_DIR resolves from sibling config.json (data_dir) when present, otherwise script dir.
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename -- "${BASH_SOURCE[0]}")"
SCRIPT_PATH="${SCRIPT_DIR}/${SCRIPT_NAME}"
DATA_DIR=""
SESSION_ID=""
RESTART_ARGS=""
if (( $# > 0 )) && [[ "$1" != "--session-id" ]]; then
  DATA_DIR="$1"
  shift
fi
if [[ "${1:-}" == "--session-id" ]]; then
  SESSION_ID="${2:-}"
  if [[ ! "$SESSION_ID" =~ ^[A-Za-z0-9_-]{1,100}$ ]]; then
    echo "无效的 session_id：需要为 --session-id 提供有效会话 ID。" >&2
    exit 2
  fi
  DATA_DIR="${DATA_DIR:-${3:-}}"
fi
EXPLICIT_DATA_DIR="$DATA_DIR"
if [[ -n "$SESSION_ID" ]]; then
  RESTART_ARGS=" --session-id $SESSION_ID"
fi
if [[ -n "$EXPLICIT_DATA_DIR" ]]; then
  printf -v RESTART_ARGS '%s %q' "$RESTART_ARGS" "$EXPLICIT_DATA_DIR"
fi

if [[ -z "$DATA_DIR" && -f "$SCRIPT_DIR/config.json" ]]; then
  PYTHON_BIN="python3"
  command -v "$PYTHON_BIN" >/dev/null 2>&1 || PYTHON_BIN="python"
  if command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    DATA_DIR="$("$PYTHON_BIN" - "$SCRIPT_DIR" "$SCRIPT_DIR/config.json" <<'PY' 2>/dev/null || true
import json, os, pathlib, sys
base = pathlib.Path(sys.argv[1])
with open(sys.argv[2], encoding="utf-8-sig") as fh:
    cfg = json.load(fh)
raw = str(cfg.get("data_dir") or "").strip()
if raw:
    p = pathlib.Path(os.path.expandvars(raw)).expanduser()
    p = (base / p).resolve() if not p.is_absolute() else p.resolve()
    print(p)
PY
)"
  fi
fi
if [[ -z "$DATA_DIR" ]]; then
  DATA_DIR="$SCRIPT_DIR"
fi

D="${DATA_DIR}/claude"
mkdir -p "$D/delivered"
PID_FILE="$D/waiter.pid"
old="$(cat "$PID_FILE" 2>/dev/null || true)"
if [[ -n "$old" && "$old" != "$$" ]] && ps -ww -p "$old" -o command= 2>/dev/null | grep -Fq -- "$SCRIPT_NAME"; then
  echo "已有等待进程 pid $old 在运行，本次不重复启动。"
  exit 0
fi

if [[ -n "$SESSION_ID" ]]; then
  printf '%s' "$SESSION_ID" > "$D/session.txt"
fi
printf '%s' "$$" > "$PID_FILE"
trap '[ "$(cat "$PID_FILE" 2>/dev/null || true)" = "$$" ] && rm -f "$PID_FILE"' EXIT
trap 'exit 1' HUP INT TERM
if [[ -n "${CLAUDE_CODE_SESSION_ID:-}" ]]; then
  printf '%s' "$CLAUDE_CODE_SESSION_ID" > "$D/owner.txt"
fi

shopt -s nullglob
while true; do
  files=("$D"/notice-*.txt)
  if (( ${#files[@]} > 0 )); then
    break
  fi
  sleep 5
done

for f in "${files[@]}"; do
  name="$(basename -- "$f")"
  mv -f -- "$f" "$D/delivered/$name"
  cat -- "$D/delivered/$name"
  printf '\n'
done
echo "（监听程序通知；处理完后用后台任务重新运行：bash \"$SCRIPT_PATH\"${RESTART_ARGS}）"
