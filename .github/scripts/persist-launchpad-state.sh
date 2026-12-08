#!/usr/bin/env bash
set -euo pipefail

state_file="${1:?state file is required}"
commit_message="${2:?commit message is required}"

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

if [[ -f "$state_file" ]]; then
  git add -- "$state_file"
fi
if git diff --cached --quiet; then
  echo "No workflow state changes to persist"
  exit 0
fi

# Commit the state before fetching/rebasing so the working tree is clean.
git commit -m "$commit_message"

for attempt in 1 2 3; do
  if ! git fetch origin main; then
    echo "Fetch failed on persistence attempt $attempt" >&2
    continue
  fi
  if ! git rebase origin/main; then
    echo "Rebase failed on persistence attempt $attempt" >&2
    git rebase --abort || true
    continue
  fi
  if git push origin HEAD:main; then
    echo "Workflow state persisted"
    exit 0
  fi
  echo "Push failed on persistence attempt $attempt; retrying" >&2
done

echo "Failed to persist workflow state after three attempts" >&2
exit 1
