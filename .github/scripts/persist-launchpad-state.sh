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
run_base_sha="$(git rev-parse HEAD^)"

for attempt in 1 2 3; do
  remote_ref="refs/heads/$target_branch"
  tracking_ref="refs/remotes/origin/$target_branch"

  # Refuse to create a branch that no longer exists; use fully qualified
  # branch refs so a same-named tag cannot redirect persistence.
  if git ls-remote --exit-code --heads origin "$remote_ref" >/dev/null; then
    :
  else
    lookup_status=$?
    if [[ "$lookup_status" -eq 2 ]]; then
      echo "Target branch does not exist on origin: $target_branch" >&2
      exit 1
    fi
    echo "Remote branch lookup failed on persistence attempt $attempt (exit $lookup_status)" >&2
    continue
  fi
  if ! git fetch origin "$remote_ref:$tracking_ref"; then
    echo "Fetch failed on persistence attempt $attempt" >&2
    continue
  fi

  expected_remote_sha="$(git rev-parse "$tracking_ref")"
  if ! git merge-base --is-ancestor "$run_base_sha" "$tracking_ref"; then
    echo "Remote branch no longer descends from the workflow checkout; refusing stale state write" >&2
    exit 1
  fi
  if ! git rebase "$tracking_ref"; then
    echo "Rebase conflict on persistence attempt $attempt; merging keyed research state" >&2
    if python .github/scripts/merge_research_state_conflicts.py; then
      if ! GIT_EDITOR=true git rebase --continue; then
        echo "Research-state conflict could not be safely completed; aborting this attempt" >&2
        git rebase --abort || true
        continue
      fi
    else
      echo "Research-state conflict contains unsupported or invalid files; aborting this attempt" >&2
      git rebase --abort || true
      continue
    fi
  fi

  # The lease prevents overwriting a branch that moved or was deleted
  # after fetch, rather than silently recreating or clobbering it.
  if git push "--force-with-lease=$remote_ref:$expected_remote_sha" origin "HEAD:$remote_ref"; then
    echo "Workflow state persisted to $target_branch"
    if [[ "$target_branch" == "main" && -n "${GITHUB_TOKEN:-}" && -n "${GITHUB_REPOSITORY:-}" ]]; then
      gh api --method POST "repos/${GITHUB_REPOSITORY}/dispatches" \
        -f event_type=meme_research_signal \
        -f client_payload[source]=launchpad_state_persisted \
        -f client_payload[reason]="New launchpad events persisted to main" \
        >/dev/null || echo "Immediate research dispatch failed; scheduled scan remains fallback" >&2
    fi
    exit 0
  fi
  echo "Push failed on persistence attempt $attempt; retrying" >&2
done

echo "Failed to persist workflow state after three attempts" >&2
exit 1
