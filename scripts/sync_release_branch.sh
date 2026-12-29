#!/usr/bin/env bash
# Synchronize only the published commit. Never replace independent target work.
set -euo pipefail

source_branch=${1-}
case "$source_branch" in
  beta) target=dev ;;
  main) target=beta ;;
  *) echo "Unexpected release branch" >&2; exit 1 ;;
esac

if [[ $GITHUB_REF != refs/tags/* || $(git rev-parse --verify HEAD) != "$GITHUB_SHA" ||
      $(git rev-parse --verify "${GITHUB_REF}^{commit}") != "$GITHUB_SHA" ]]; then
  echo "The checkout or tag does not match the published release" >&2
  exit 1
fi

# Read both current branch tips, even on a rerun or after a delayed publication.
git fetch --no-tags origin \
  "refs/heads/$source_branch:refs/remotes/origin/$source_branch" \
  "refs/heads/$target:refs/remotes/origin/$target"
published=$(git rev-parse --verify "refs/remotes/origin/$source_branch^{commit}")
current=$(git rev-parse --verify "refs/remotes/origin/$target^{commit}")
if [[ $published != "$GITHUB_SHA" ]]; then
  echo "The published commit is not the tip of $source_branch" >&2
  exit 1
fi
if git merge-base --is-ancestor "$published" "$current"; then
  echo "$target already contains the release"
  exit 0
fi
if ! git merge-base --is-ancestor "$current" "$published"; then
  echo "$target has diverged from $source_branch. Reconcile the branches manually." >&2
  exit 1
fi

# Push the verified object, not a moving branch. Git rejects non-fast-forwards.
git push origin "$published:refs/heads/$target"
