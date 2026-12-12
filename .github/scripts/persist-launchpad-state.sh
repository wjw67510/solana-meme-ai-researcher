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

dispatch_solana_continuation() {
  if [[ "$target_branch" == "main" && "$state_file" == "data/solana_launch_events.json" \
      && -n "${GITHUB_TOKEN:-}" && -n "${GITHUB_REPOSITORY:-}" ]]; then
    # The listener must continue even during quiet periods when its state file
    # is unchanged; otherwise it silently falls back to the hourly schedule.
    gh api --method POST "repos/${GITHUB_REPOSITORY}/dispatches" \
      -f event_type=solana_launch_continue \
      -f client_payload[source]=solana_listener_continuation \
      -f client_payload[reason]="Continue Solana launch monitoring after state checkpoint" \
      >/dev/null || echo "Solana continuation dispatch failed; scheduled scan remains fallback" >&2
  fi
}

if [[ -f "$state_file" ]]; then
  git add -- "$state_file"
fi
if git diff --cached --quiet; then
  echo "No workflow state changes to persist"
  dispatch_solana_continuation
  exit 0
fi

git commit -m "$commit_message"
run_base_sha="$(git rev-parse HEAD^)"
local_state="$(mktemp)"
base_state="$(mktemp)"
remote_state="$(mktemp)"
merged_state="$(mktemp)"
cleanup() { rm -f "$local_state" "$base_state" "$remote_state" "$merged_state"; }
trap cleanup EXIT
cp -- "$state_file" "$local_state"

for attempt in 1 2 3; do
  remote_ref="refs/heads/$target_branch"
  tracking_ref="refs/remotes/origin/$target_branch"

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
  if git rebase "$tracking_ref"; then
    :
  else
    echo "State-file rebase conflict on persistence attempt $attempt; merging JSON state safely" >&2
    git rebase --abort || true
    if ! git show "$run_base_sha:$state_file" > "$base_state" 2>/dev/null; then
      printf '{}\n' > "$base_state"
    fi
    if ! git show "$tracking_ref:$state_file" > "$remote_state" 2>/dev/null; then
      printf '{}\n' > "$remote_state"
    fi
    if ! python .github/scripts/merge-json-state.py "$base_state" "$remote_state" "$local_state" "$merged_state"; then
      echo "Unable to merge concurrent JSON workflow state" >&2
      exit 1
    fi
    # Rebuild directly on the fetched remote head. The merge helper unions event
    # and retry records and rolls conflicting cursors back to the common ancestor,
    # so the next bounded replay is safe rather than silently skipping events.
    git reset --hard "$tracking_ref"
    mkdir -p "$(dirname "$state_file")"
    cp -- "$merged_state" "$state_file"
    git add -- "$state_file"
    if git diff --cached --quiet; then
      echo "Remote already contains all merged workflow state"
      dispatch_solana_continuation
      exit 0
    fi
    git commit -m "$commit_message (merge concurrent state)"
    run_base_sha="$expected_remote_sha"
    cp -- "$state_file" "$local_state"
  fi

  if git push "--force-with-lease=$remote_ref:$expected_remote_sha" origin "HEAD:$remote_ref"; then
    echo "Workflow state persisted to $target_branch"
    if [[ "$target_branch" == "main" && -n "${GITHUB_TOKEN:-}" && -n "${GITHUB_REPOSITORY:-}" ]]; then
      gh api --method POST "repos/${GITHUB_REPOSITORY}/dispatches" \
        -f event_type=meme_research_signal \
        -f client_payload[source]=launchpad_state_persisted \
        -f client_payload[reason]="New launchpad events persisted to main" \
        >/dev/null || echo "Immediate research dispatch failed; scheduled scan remains fallback" >&2
      dispatch_solana_continuation
    fi
    exit 0
  fi
  echo "Push failed on persistence attempt $attempt; retrying" >&2
done

echo "Failed to persist workflow state after three attempts" >&2
exit 1
