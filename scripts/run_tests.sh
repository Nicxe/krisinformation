#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR/.."

if [[ -z "${PYTHON_BIN:-}" && -z "${VIRTUAL_ENV:-}" && -x .venv/bin/python ]]; then
  PYTHON_BIN=.venv/bin/python
fi

# Let Home Assistant install its httpx alias before respx imports httpx.
"${PYTHON_BIN:-python3.14}" -m pytest -p no:respx -q custom_components/krisinformation/tests "$@"
