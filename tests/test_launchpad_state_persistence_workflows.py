from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {
    ".github/workflows/zora-launch-stream.yml": "data/zora_launch_events.json",
    ".github/workflows/fourmeme-launch-stream.yml": "data/fourmeme_launch_events.json",
    ".github/workflows/solana-launch-stream.yml": "data/solana_launch_events.json",
    ".github/workflows/genius-launch-stream.yml": "data/genius_launch_events.json",
}


class LaunchpadStatePersistenceWorkflowTests(unittest.TestCase):
    def test_state_is_staged_before_any_fetch_or_rebase(self):
        for relative_path, state_file in WORKFLOWS.items():
            with self.subTest(workflow=relative_path):
                content = (ROOT / relative_path).read_text(encoding="utf-8")
                start = content.index("git config user.name")
                block = content[start:]
                stage = block.index(f"git add {state_file}")
                fetch = block.index("git fetch origin main")
                rebase = block.index("git rebase origin/main")
                commit = block.index("git commit -m")
                self.assertLess(stage, commit)
                self.assertLess(commit, fetch)
                self.assertLess(fetch, rebase)

    def test_persistence_retries_fetch_rebase_and_push_and_aborts_conflicts(self):
        for relative_path in WORKFLOWS:
            with self.subTest(workflow=relative_path):
                content = (ROOT / relative_path).read_text(encoding="utf-8")
                start = content.index("git config user.name")
                block = content[start:]
                self.assertIn("for attempt in 1 2 3", block)
                self.assertIn("if ! git fetch origin main", block)
                self.assertIn("if ! git rebase origin/main", block)
                self.assertIn("git rebase --abort || true", block)
                self.assertIn('git push origin HEAD:main', block)
                self.assertIn('Failed to persist workflow state after three attempts', block)
                self.assertEqual(block.count("git fetch origin main"), 1)
                self.assertEqual(block.count("git rebase origin/main"), 1)
                self.assertNotIn("git rebase origin/main\\n          if [ -f", block)


if __name__ == "__main__":
    unittest.main()
