#!/usr/bin/env bash
# Exercise the exact release sync script using a disposable local remote.
set -euo pipefail

script="$(cd "$(dirname "$0")" && pwd)/sync_release_branch.sh"
temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT

unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR
export GIT_ALLOW_PROTOCOL=file GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
git init -q -b main "$temp/work"
cd "$temp/work"
git config user.name "Release sync test"
git config user.email "sync@example.invalid"
git commit -qm base --allow-empty
base=$(git rev-parse HEAD)
git commit -qm release --allow-empty
release=$(git rev-parse HEAD)
git tag -a -m release v1
git commit -qm newer --allow-empty
newer=$(git rev-parse HEAD)
git switch -qc independent "$base"
git commit -qm independent --allow-empty
independent=$(git rev-parse HEAD)
git tag other
git switch -q --detach "$release"

remote="$temp/remote.git"
git clone -q --bare . "$remote"
git remote add origin "$remote"
export GITHUB_SHA="$release" GITHUB_REF=refs/tags/v1

set_tip() {
  git --git-dir="$remote" update-ref "refs/heads/$1" "$2"
  # Model the complete checkout at the start of each new workflow run.
  git update-ref "refs/remotes/origin/$1" "$2"
}

assert_tip() {
  if [[ $(git --git-dir="$remote" rev-parse "refs/heads/$1") != "$2" ]]; then
    echo "Unexpected remote tip for $1" >&2
    exit 1
  fi
}

expect_failure() {
  if bash "$script" "$1"; then
    echo "Unexpected successful sync of $1" >&2
    exit 1
  fi
}

for source in beta main; do
  if [[ $source == beta ]]; then target=dev; else target=beta; fi
  set_tip "$source" "$release"
  set_tip "$target" "$base"
  bash "$script" "$source"
  assert_tip "$target" "$release"
  bash "$script" "$source"
  assert_tip "$target" "$release"
  set_tip "$target" "$newer"
  bash "$script" "$source"
  assert_tip "$target" "$newer"
  set_tip "$target" "$independent"
  expect_failure "$source"
  assert_tip "$target" "$independent"
  set_tip "$target" "$base"
  # The release branch moved after the checkout. The fetch must notice.
  git --git-dir="$remote" update-ref "refs/heads/$source" "$newer"
  expect_failure "$source"
  assert_tip "$target" "$base"
done

set_tip beta "$release"
set_tip dev "$base"
expect_failure dev
GITHUB_REF=refs/tags/other expect_failure beta
GITHUB_REF=refs/heads/main expect_failure beta
GITHUB_SHA="$base" expect_failure beta
git switch -q --detach "$base"
expect_failure beta
git switch -q --detach "$release"
assert_tip dev "$base"
git --git-dir="$remote" update-ref -d refs/heads/dev
expect_failure beta
if git --git-dir="$remote" show-ref --verify --quiet refs/heads/dev; then
  echo "Missing target was recreated" >&2
  exit 1
fi
echo "Release branch sync checks passed"
