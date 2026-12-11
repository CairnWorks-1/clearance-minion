#!/usr/bin/env bash
# One command: install Clearance, prepare the example project, start a free
# local model if none is running, and run the agent on examples/linkcard.
#
#   scripts/demo.sh                 # asks before writing DEPENDENCIES.md
#   scripts/demo.sh --yes           # extra flags go to `clearance check`
#
# Uses uv when it is installed, otherwise python3.11 -m venv + pip.
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3.11}"
BASE_URL="${CLEARANCE_BASE_URL:-http://127.0.0.1:8085/v1}"

make_venv() {  # make_venv <dir> <pip args...>
  local dir="$1"; shift
  if command -v uv >/dev/null 2>&1; then
    uv venv -q --python 3.11 "$dir" && VIRTUAL_ENV="$dir" uv pip install -q "$@"
  else
    "$PY" -m venv "$dir" && "$dir/bin/pip" install -q "$@"
  fi
}

if [ ! -x .venv/bin/clearance ]; then
  echo "installing Clearance into .venv ..."
  make_venv .venv -e ".[dev]"
fi

if [ ! -d examples/linkcard/.venv ]; then
  echo "installing the example project's dependencies into examples/linkcard/.venv ..."
  # shellcheck disable=SC2046
  make_venv examples/linkcard/.venv $(.venv/bin/python - <<'PY'
import tomllib
d = tomllib.load(open("examples/linkcard/pyproject.toml", "rb"))
print(" ".join(d["project"]["dependencies"] + d["dependency-groups"]["dev"]))
PY
)
fi

if ! curl -sf "${BASE_URL%/v1}/health" >/dev/null 2>&1 && ! curl -sf "$BASE_URL/models" >/dev/null 2>&1; then
  echo "no model at $BASE_URL; starting scripts/local-model.sh (first run downloads ~1.3 GB) ..."
  mkdir -p .clearance
  scripts/local-model.sh > .clearance/local-model.log 2>&1 &
  until curl -sf "${BASE_URL%/v1}/health" >/dev/null 2>&1; do sleep 2; done
fi

exec .venv/bin/clearance check examples/linkcard "$@"
