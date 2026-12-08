#!/usr/bin/env bash
set -euo pipefail

state_file="${1:?state file is required}"
commit_message="${2:?commit message is required}"
target_branch="${3:?target branch is required}"

if ! git check-ref-format --branch "$target_branch"; then
  echo "Invalid persistence target branch" >&2
  exit 2
fi

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

if [[ -f "$state_file" ]]; then
  git add -- "$state_file"
fi
if git diff --cached --quiet; then
  echo "No workflow state changes to persist"
  exit 0
fi

git commit -m "$commit_message"

for attempt in 1 2 3; do
  if ! git fetch origin "$target_branch"; then
    echo "Fetch failed on persistence attempt $attempt" >&2
    continue
  fi
  if ! git rebase "origin/$target_branch"; then
    echo "Rebase failed on persistence attempt $attempt" >&2
    git rebase --abort || true
    continue
  fi
  if git push origin "HEAD:$target_branch"; then
    echo "Workflow state persisted to $target_branch"
    exit 0
  fi
  echo "Push failed on persistence attempt $attempt; retrying" >&2
done

echo "Failed to persist workflow state after three attempts" >&2
exit 1
