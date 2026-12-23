#!/usr/bin/env bash
# Run by the QoderCN dispatcher (组长) session on macOS/Linux as a background Bash task:
#   bash "<install_dir>/qodercn-wait.sh"
# Exits (waking the idle session) when watch.py drops notice-<batch>.txt; moving the file into delivered/
# is the delivery receipt the watcher reads. waiter-started.txt enables watchdog checks.
# Default DATA_DIR resolves from sibling config.json (data_dir) when present, otherwise script dir.
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename -- "${BASH_SOURCE[0]}")"
SCRIPT_PATH="${SCRIPT_DIR}/${SCRIPT_NAME}"
DATA_DIR="${1:-}"
EXPLICIT_DATA_DIR="$DATA_DIR"
RESTART_DATA_ARG=""
if [[ -n "$EXPLICIT_DATA_DIR" ]]; then
  printf -v RESTART_DATA_ARG ' %q' "$EXPLICIT_DATA_DIR"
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

D="${DATA_DIR}/qodercn"
mkdir -p "$D/delivered"
PID_FILE="$D/waiter.pid"
old="$(cat "$PID_FILE" 2>/dev/null || true)"
if [[ -n "$old" && "$old" != "$$" ]] && ps -ww -p "$old" -o command= 2>/dev/null | grep -Fq -- "$SCRIPT_NAME"; then
  echo "已有等待进程 pid $old 在运行，本次不重复启动。这不是通知：不用处理，也不要再起等待程序，直接结束本轮。"
  exit 0
fi

printf '%s' "$$" > "$PID_FILE"
trap '[ "$(cat "$PID_FILE" 2>/dev/null || true)" = "$$" ] && rm -f "$PID_FILE"' EXIT
trap 'exit 1' HUP INT TERM
date -u +%Y-%m-%dT%H:%M:%SZ > "$D/waiter-started.txt"

shopt -s nullglob
while true; do
  files=("$D"/notice-*.txt)
  if (( ${#files[@]} > 0 )); then
    break
  fi
  sleep 2
done

for f in "${files[@]}"; do
  name="$(basename -- "$f")"
  mv -f -- "$f" "$D/delivered/$name"
  cat -- "$D/delivered/$name"
  printf '\n'
done
echo "（监听程序通知；处理完后按开工说明用 Bash 工具后台运行（run_in_background=true）：bash \"$SCRIPT_PATH\"${RESTART_DATA_ARG}）"
