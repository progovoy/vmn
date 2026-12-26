#!/usr/bin/env bash
# Start the Muster pipeline server + web UI for vmn local CI.
#
# First run installs muster into a dedicated venv.  The server runs in
# pipeline-only mode (no DAP proxy) with no auth required.
#
# Usage:
#   ./ci/start.sh                  # start server + UI
#   ./ci/start.sh --run-now        # also trigger one run immediately
#
# MTD_PYTHON picks the interpreter for the muster venv (default: Homebrew's
# python3.12). Any Python >= 3.11 whose stdlib loads works, e.g. uv's:
#   MTD_PYTHON=~/.local/bin/python3.12 ./ci/start.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
MTD_ROOT="$REPO_ROOT/../multi_target_debugger"
VENV_DIR="$REPO_ROOT/.mtd/muster_venv"
PYTHON="${VENV_DIR}/bin/python"
BASE_PYTHON="${MTD_PYTHON:-/opt/homebrew/bin/python3.12}"

# ---- bootstrap muster venv (idempotent) ----
# A venv without pip (a failed earlier bootstrap) is rebuilt from scratch.
if [ ! -f "$VENV_DIR/bin/pip" ]; then
    # Homebrew python bottles are built on the newest macOS and can need a
    # system libexpat this machine lacks; pip cannot even install then.
    if ! "$BASE_PYTHON" -c "import ensurepip, pyexpat, ssl" >/dev/null 2>&1; then
        echo "$BASE_PYTHON cannot load its standard library (pyexpat/ssl)." >&2
        echo "Update macOS, or point MTD_PYTHON at a self-contained Python:" >&2
        echo "  uv python install 3.12 && MTD_PYTHON=~/.local/bin/python3.12 $0" >&2
        exit 1
    fi
    rm -rf "$VENV_DIR"
    echo "Creating muster venv at $VENV_DIR with $BASE_PYTHON ..."
    "$BASE_PYTHON" -m venv "$VENV_DIR"
fi

echo "Installing muster from $MTD_ROOT ..."
"$VENV_DIR/bin/pip" install --quiet -e "$MTD_ROOT"

MUSTER="$VENV_DIR/bin/muster"

# Other checkouts run their own `muster proxy`, which also defaults to :8000, so
# the port is not ours to assume. Fail fast and name the holder instead of
# rebuilding the UI first and dying on the last line, and allow an override.
WEB_PORT="${MTD_WEB_PORT:-8000}"
if lsof -nP -iTCP:"$WEB_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "port $WEB_PORT is already in use:" >&2
    # One block per listener, each ending in the command that frees the port —
    # the holder is usually another checkout's `muster proxy`, so say which one.
    for pid in $(lsof -nP -tiTCP:"$WEB_PORT" -sTCP:LISTEN); do
        cmd="$(ps -ww -p "$pid" -o args= 2>/dev/null | head -1)" || cmd=''
        cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')" || cwd=''
        echo "  pid $pid  in ${cwd:-<unknown dir>}" >&2
        [ -n "$cmd" ] && echo "    $cmd" >&2
        echo "    kill $pid" >&2
    done
    echo "  ...or leave it alone and use another port:" >&2
    echo "    MTD_WEB_PORT=$((WEB_PORT + 10)) $0" >&2
    exit 1
fi


# ---- always rebuild the web UI against the latest muster source ----
# muster is installed editable, so `muster serve` serves $MTD_ROOT/ui/dist.
# Rebuild it on every start so UI source changes always ship (no stale bundle);
# node_modules is installed only when missing since deps rarely change.
UI_DIR="$MTD_ROOT/ui"
if command -v npm >/dev/null 2>&1; then
    [ -d "$UI_DIR/node_modules" ] || (cd "$UI_DIR" && npm install)
    echo "Rebuilding muster web UI from $UI_DIR ..."
    (cd "$UI_DIR" && npm run build)
else
    echo "npm not found — skipping UI rebuild (serving existing ui/dist)." >&2
fi

# ---- ensure .mtd dirs exist ----
mkdir -p "$REPO_ROOT/.mtd/cache"
mkdir -p "$REPO_ROOT/.mtd/runs"
mkdir -p "$REPO_ROOT/.mtd/schedules"

# ---- seed the daily schedule if it doesn't exist ----
SCHED_FILE="$REPO_ROOT/.mtd/schedules/s-vmn-daily.json"
if [ ! -f "$SCHED_FILE" ]; then
    echo "Creating daily schedule ..."
    cat > "$SCHED_FILE" << SCHED
{
  "id": "s-vmn-daily",
  "name": "vmn nightly tests",
  "cron": "0 2 * * *",
  "pipeline_file": "$REPO_ROOT/ci/pipeline.py",
  "params": {},
  "cache_dir": "$REPO_ROOT/.mtd/cache",
  "enabled": true
}
SCHED
fi
# Absolute, since the server starts a scheduled run in an empty folder: with the
# relative path older schedules have, every nightly run died looking for the file.
sed -i.bak -e "s|\"ci/pipeline.py\"|\"$REPO_ROOT/ci/pipeline.py\"|" \
    -e "s|\".mtd/cache\"|\"$REPO_ROOT/.mtd/cache\"|" "$SCHED_FILE" && rm "$SCHED_FILE.bak"

echo ""
echo "Muster serve starting at http://localhost:$WEB_PORT"
echo "  UI:       http://localhost:$WEB_PORT"
echo "  Pipeline: ci/pipeline.py"
echo "  Schedule: daily at 02:00 (edit via UI or $SCHED_FILE)"
echo "  State:    .mtd/runs/"
echo "  Cache:    .mtd/cache/"
echo ""

cd "$REPO_ROOT"
export MTD_PIPELINES_DIR="$REPO_ROOT"
export MTD_PIPELINE_STATE_DIR="$REPO_ROOT/.mtd/runs"

if [[ "${1:-}" == "--run-now" ]]; then
    echo "Triggering immediate run ..."
    "$MUSTER" run ci/pipeline.py \
        --state-dir .mtd/runs \
        --cache-dir .mtd/cache &
    RUN_PID=$!
    echo "Run started (pid $RUN_PID), launching server ..."
fi

exec "$MUSTER" serve --no-auth --web-port "$WEB_PORT"
