from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/ci.yml"


class ResearchStatePersistenceWorkflowTests(unittest.TestCase):
    def test_failed_scan_restores_unpublished_recommendation_tracker(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        failed_branch = content.index('elif [ -f data/recommendation_tracker.json ]; then')
        restore = content.index(
            'git restore --source=HEAD --staged --worktree -- data/recommendation_tracker.json',
            failed_branch,
        )
        commit = content.index('git commit -m "data: save automated research snapshot"', failed_branch)
        self.assertLess(restore, commit)

    def test_failed_scan_can_commit_other_state_without_advancing_tracker(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            (repo / "data").mkdir()
            tracker = repo / "data/recommendation_tracker.json"
            snapshot = repo / "data/snapshots.jsonl"
            tracker.write_text('{"baseline": "old"}', encoding="utf-8")
            snapshot.write_text('old snapshot\\n', encoding="utf-8")
            subprocess.run(["git", "add", "data"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "initial"], cwd=repo, check=True)

            tracker.write_text('{"baseline": "unconfirmed"}', encoding="utf-8")
            snapshot.write_text('new snapshot\\n', encoding="utf-8")
            (repo / "data/no_recommendation_digest_state.json").write_text(
                '{"last_sent_at": "2026-12-08T00:00:00+00:00"}', encoding="utf-8"
            )
            subprocess.run(
                ["git", "restore", "--source=HEAD", "--staged", "--worktree", "--",
                 "data/recommendation_tracker.json"],
                cwd=repo, check=True,
            )
            subprocess.run(["git", "add", "data/snapshots.jsonl",
                            "data/no_recommendation_digest_state.json"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "persist allowed state"], cwd=repo, check=True)

            self.assertEqual(tracker.read_text(encoding="utf-8"), '{"baseline": "old"}')
            self.assertEqual(snapshot.read_text(encoding="utf-8"), "new snapshot\\n")
            self.assertTrue((repo / "data/no_recommendation_digest_state.json").exists())
            changed = subprocess.run(
                ["git", "show", "HEAD:data/recommendation_tracker.json"],
                cwd=repo, check=True, capture_output=True, text=True,
            ).stdout
            self.assertEqual(changed, '{"baseline": "old"}')


if __name__ == "__main__":
    unittest.main()
