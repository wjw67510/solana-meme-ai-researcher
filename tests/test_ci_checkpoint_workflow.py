from pathlib import Path
import unittest


class DurableCheckpointWorkflowTests(unittest.TestCase):
    def test_main_snapshot_has_scoped_write_token(self):
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        collect = workflow.split("- name: Collect public multi-chain market snapshot", 1)[1]
        collect = collect.split("- name: Upload durable recommendation state checkpoint", 1)[0]
        self.assertIn("GITHUB_TOKEN: ${{ github.ref == 'refs/heads/main' && github.token || '' }}", collect)

    def test_checkpoint_restore_failure_cannot_be_silently_uploaded(self):
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        restore = workflow.split("- name: Restore latest recommendation state checkpoint", 1)[1]
        restore = restore.split("- name: Live smoke-test Genius.fun", 1)[0]
        self.assertIn("id: restore_recommendation_state", restore)
        self.assertIn("gh run download", restore)
        self.assertNotIn("|| true", restore)
        self.assertIn('echo "checkpoint_ready=true" >> "$GITHUB_OUTPUT"', restore)
        self.assertIn("git diff --quiet", restore)
        self.assertIn("git merge-base --is-ancestor", restore)
        self.assertIn("exit 1", restore)
        self.assertIn("gh run download", restore)
        self.assertNotIn("|| true", restore)

    def test_artifact_upload_and_state_commit_require_successful_restore(self):
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertGreaterEqual(
            workflow.count("steps.restore_recommendation_state.outputs.checkpoint_ready == 'true'"),
            2,
        )


if __name__ == "__main__":
    unittest.main()
