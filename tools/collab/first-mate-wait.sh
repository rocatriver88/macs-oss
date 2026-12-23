#!/usr/bin/env bash
# Run by the on-duty first-mate (大副) session on macOS/Linux as a background Bash task:
#   bash "<install_dir>/first-mate-wait.sh" <own local_... session ID> [data_dir]
# Registers the session ID (watch.py delivers only while it equals the on-duty first mate in the duty issue),
# then exits (waking the session) when watch.py drops notice-<batch>.txt addressed to this session;
# moving the file into delivered/ is the delivery receipt the watcher reads.
# Default DATA_DIR resolves from sibling config.json (data_dir) when present, otherwise script dir.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
  echo "用法：bash $0 <session_id> [data_dir]" >&2
  exit 2
fi
SESSION_ID="$1"
if [[ ! "$SESSION_ID" =~ ^[A-Za-z0-9_-]{1,100}$ ]]; then
  echo "无效的 session_id：$SESSION_ID" >&2
  exit 2
fi

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="$(basename -- "${BASH_SOURCE[0]}")"
SCRIPT_PATH="${SCRIPT_DIR}/${SCRIPT_NAME}"
DATA_DIR="${2:-}"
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

D="${DATA_DIR}/first-mate"
PID_FILE="$D/waiter.pid"
SESSION_FILE="$D/session.txt"
ON_DUTY_FILE="$D/on-duty.txt"

trim_ws() {
  local s="$1"
  s="${s%$'\r'}"
  s="${s#"${s%%[![:space:]]*}"}"
  s="${s%"${s##*[![:space:]]}"}"
  printf '%s' "$s"
}

check_off_duty() {
  if [[ ! -f "$ON_DUTY_FILE" ]]; then
    return 0
  fi
  # Validate the entire on-duty.txt (including line 2) for NUL bytes, strict UTF-8, and replacement chars
  # before Bash `read` can silently strip NUL or accept corrupted bytes as another first mate's identity.
  local raw_len=""
  local no_nul_len=""
  raw_len="$(wc -c < "$ON_DUTY_FILE" 2>/dev/null | tr -d '[:space:]' || true)"
  no_nul_len="$(LC_ALL=C tr -d '\000' < "$ON_DUTY_FILE" 2>/dev/null | wc -c | tr -d '[:space:]' || true)"
  if [[ -z "$raw_len" || "$raw_len" != "$no_nul_len" ]]; then
    return 0
  fi
  if command -v iconv >/dev/null 2>&1; then
    if ! iconv -f UTF-8 -t UTF-8 "$ON_DUTY_FILE" >/dev/null 2>&1; then
      return 0
    fi
  elif command -v python3 >/dev/null 2>&1; then
    if ! python3 - "$ON_DUTY_FILE" >/dev/null 2>&1 <<'PY'
import pathlib, sys
pathlib.Path(sys.argv[1]).read_bytes().decode("utf-8")
PY
    then
      return 0
    fi
  elif command -v python >/dev/null 2>&1; then
    if ! python - "$ON_DUTY_FILE" >/dev/null 2>&1 <<'PY'
import pathlib, sys
pathlib.Path(sys.argv[1]).read_bytes().decode("utf-8")
PY
    then
      return 0
    fi
  else
    return 0
  fi
  if LC_ALL=C grep -q $'\xef\xbf\xbd' "$ON_DUTY_FILE" 2>/dev/null; then
    return 0
  fi
  local duty_session=""
  local duty_who=""
  {
    IFS= read -r duty_session || true
    IFS= read -r duty_who || true
  } < "$ON_DUTY_FILE"
  duty_session="${duty_session#$'\xef\xbb\xbf'}"
  duty_session="$(trim_ws "$duty_session")"
  duty_who="$(trim_ws "$duty_who")"
  # Reject corrupted / non-ASCII bytes: only valid ASCII session IDs count as an identity.
  if ! LC_ALL=C bash -c '[[ "$1" =~ ^[A-Za-z0-9_-]{1,100}$ ]]' _ "$duty_session" 2>/dev/null; then
    return 0
  fi
  if [[ "$duty_session" != "$SESSION_ID" ]]; then
    if [[ -f "$PID_FILE" && "$(cat "$PID_FILE" 2>/dev/null || true)" = "$$" ]]; then
      rm -f "$PID_FILE"
    fi
    echo "已改由 ${duty_who:-$duty_session} 在岗，不要处理任何单，等交接"
    exit 0
  fi
}

notice_for_self() {
  local file="$1"
  local recipient=""
  local line=""
  if [[ ! -f "$file" ]]; then
    return 1
  fi
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="$(trim_ws "$line")"
    if [[ "$line" == 收件大副：* ]]; then
      recipient="$(trim_ws "${line#收件大副：}")"
    fi
  done < "$file"
  if [[ -z "$recipient" ]]; then
    return 0
  fi
  [[ "$recipient" == "$SESSION_ID" ]]
}

check_off_duty
mkdir -p "$D/delivered"
old="$(cat "$PID_FILE" 2>/dev/null || true)"
if [[ -n "$old" && "$old" != "$$" ]] && ps -ww -p "$old" -o command= 2>/dev/null | grep -Fq -- "$SCRIPT_NAME"; then
  owner="$(cat "$SESSION_FILE" 2>/dev/null || printf '-')"
  echo "已有等待进程 pid $old 在运行（登记会话 ${owner:--}），本次不重复启动。"
  exit 0
fi

printf '%s' "$SESSION_ID" > "$SESSION_FILE"
printf '%s' "$$" > "$PID_FILE"
trap '[ "$(cat "$PID_FILE" 2>/dev/null || true)" = "$$" ] && rm -f "$PID_FILE"' EXIT
trap 'exit 1' HUP INT TERM
if [[ -n "${CLAUDE_CODE_SESSION_ID:-}" ]]; then
  printf '%s' "$CLAUDE_CODE_SESSION_ID" > "$D/owner.txt"
fi

shopt -s nullglob
while true; do
  check_off_duty
  matched=()
  for f in "$D"/notice-*.txt; do
    if notice_for_self "$f"; then
      matched+=("$f")
    fi
  done
  if (( ${#matched[@]} > 0 )); then
    break
  fi
  sleep 5
done

taken=0
for f in "${matched[@]}"; do
  check_off_duty
  if ! notice_for_self "$f"; then
    continue
  fi
  name="$(basename -- "$f")"
  mv -f -- "$f" "$D/delivered/$name"
  cat -- "$D/delivered/$name"
  printf '\n'
  taken=$((taken + 1))
done
if (( taken > 0 )); then
  echo "（监听程序通知；处理完后用后台任务重新运行：bash \"$SCRIPT_PATH\" \"$SESSION_ID\"${RESTART_DATA_ARG}）"
fi
