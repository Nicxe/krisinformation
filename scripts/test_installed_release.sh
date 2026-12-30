#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 ]]; then
  echo "Usage: $0 previous.zip candidate.zip" >&2
  exit 2
fi

script_dir="$(cd "$(dirname "$0")" && pwd)"
python_bin="$(command -v "${PYTHON_BIN:-python}")"
previous="$(realpath "$1")"
candidate="$(realpath "$2")"
expected=a197c1ba0e03a5324a4756b014c0f225c6464c11e8e928202c84de993368ff40
[[ "$(sha256sum < "$previous")" == "$expected  -" ]] || {
  echo "Unexpected 2.6.0 archive checksum" >&2
  exit 1
}

work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT

run_phase() (
  local phase="$1" archive="${2:-}"
  if [[ "$phase" == restart ]]; then
    # Start another process with exactly what the upgraded installation left.
    cd "$work/upgrade"
  else
    mkdir "$work/$phase"
    cd "$work/$phase"
  fi
  export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1 RELEASE_TEST_PHASE="$phase"
  unset PYTEST_ADDOPTS PYTEST_PLUGINS
  if [[ "$phase" != restart ]]; then
    cp "$script_dir/test_installed_release.py" .
    if [[ "$phase" == upgrade || "$phase" == rollback ]]; then
      cp -R "$work/backup/.storage" "$work/backup/www" "$work/backup/baseline.json" .
    fi
    mkdir -p www
    "$python_bin" -m zipfile -e "$archive" custom_components/krisinformation
  fi
  echo "Testing installed release ($phase)"
  "$python_bin" -m pytest -p no:respx -q -o asyncio_mode=auto \
    -o asyncio_default_fixture_loop_scope=function test_installed_release.py
  cmp www/krisinformation-alert-card.js custom_components/krisinformation/www/krisinformation-alert-card.js
)

run_phase clean "$candidate"
run_phase previous "$previous"
mkdir "$work/backup"
cp -R "$work/previous/.storage" "$work/previous/www" "$work/previous/baseline.json" "$work/backup/"
run_phase upgrade "$candidate"
run_phase restart
run_phase rollback "$previous"
