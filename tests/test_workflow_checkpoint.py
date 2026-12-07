from pathlib import Path
import unittest


class WorkflowCheckpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")

    def test_main_snapshot_step_has_writable_checkpoint_token(self):
        start = self.workflow.index("- name: Collect public multi-chain market snapshot")
        end = self.workflow.find("\n      - name:", start + 1)
        step = self.workflow[start:end if end >= 0 else None]
        self.assertIn(
            "GITHUB_TOKEN: ${{ github.ref == 'refs/heads/main' && github.token || '' }}",
            step,
        )

    def test_checkpoint_restore_is_version_aware_and_fails_closed(self):
        start = self.workflow.index("- name: Restore latest recommendation state checkpoint")
        end = self.workflow.index("- name: Live smoke-test Genius.fun", start)
        step = self.workflow[start:end]
        self.assertIn("gh run download", step)
        self.assertIn("git merge-base --is-ancestor", step)
        self.assertIn("git diff --quiet", step)
        self.assertIn("exit 1", step)
        self.assertIn("checkpoint_ready=true", step)

    def test_checkpoint_upload_requires_successful_restore(self):
        self.assertIn(
            "steps.restore_recommendation_state.outputs.checkpoint_ready == 'true'",
            self.workflow,
        )


if __name__ == "__main__":
    unittest.main()
