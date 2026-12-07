import re
import unittest
from pathlib import Path


WORKFLOWS = (
    ".github/workflows/fourmeme-launch-stream.yml",
    ".github/workflows/genius-launch-stream.yml",
    ".github/workflows/solana-launch-stream.yml",
    ".github/workflows/zora-launch-stream.yml",
)


class LaunchStreamWorkflowPersistenceTests(unittest.TestCase):
    def test_all_launch_ledgers_attempt_persistence_after_scan_failure(self):
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow):
                content = (Path(__file__).resolve().parents[1] / workflow).read_text(encoding="utf-8")
                self.assertIn("id: scan", content)
                self.assertRegex(content, r"(?m)^\s+if: always\(\)\s*$")
                self.assertNotIn("steps.scan.outcome == 'success'", content)

    def test_launch_scan_queues_are_bounded_and_independent(self):
        groups = []
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow):
                content = (Path(__file__).resolve().parents[1] / workflow).read_text(encoding="utf-8")
                match = re.search(r"(?m)^  group: ([^\\n]+)$", content)
                self.assertIsNotNone(match)
                groups.append(match.group(1))
                self.assertIn("  cancel-in-progress: false", content)
                self.assertIn("  queue: max", content)
        self.assertEqual(len(groups), len(set(groups)))

    def test_all_launch_ledgers_retry_fetch_rebase_and_push(self):
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow):
                content = (Path(__file__).resolve().parents[1] / workflow).read_text(encoding="utf-8")
                self.assertIn("for attempt in 1 2 3; do", content)
                self.assertIn("if ! git fetch origin main; then", content)
                self.assertIn("if ! git rebase origin/main; then", content)
                self.assertIn("git rebase --abort || true", content)
                self.assertIn("if git push origin HEAD:main; then", content)
                self.assertIn("Failed to push workflow state after three rebase attempts", content)


if __name__ == "__main__":
    unittest.main()
