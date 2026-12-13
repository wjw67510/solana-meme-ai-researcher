from pathlib import Path
import unittest


class DurableCheckpointWorkflowTests(unittest.TestCase):
    def test_main_research_queue_preserves_pending_runs_and_has_scan_deadlines(self):
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        concurrency = workflow.split("concurrency:", 1)[1].split("\\njobs:", 1)[0]
        self.assertIn("group: multi-chain-research-${{ github.ref }}", concurrency)
        self.assertIn("cancel-in-progress: false", concurrency)
        self.assertIn("queue: max", concurrency)
        research = workflow.split("  research:", 1)[1]
        self.assertIn("timeout-minutes: 25", research)
        collect = research.split("- name: Collect public multi-chain market snapshot", 1)[1]
        self.assertIn("timeout-minutes: 15", collect.split("env:", 1)[0])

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

    def test_research_checkout_fetches_history_for_checkpoint_ancestry(self):
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        research = workflow.split("  research:", 1)[1]
        checkout = research.split("- uses: actions/checkout@v4", 1)[1].split("- uses: actions/setup-python@v5", 1)[0]
        self.assertIn("fetch-depth: 0", checkout)

    def test_checkpoint_publish_steps_are_individually_gated(self):
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        upload = workflow.split("- name: Upload durable recommendation state checkpoint", 1)[1].split("      - name:", 1)[0]
        save = workflow.split("- name: Save long-term history", 1)[1].split("\n      - name:", 1)[0]
        gate = "steps.restore_recommendation_state.outputs.checkpoint_ready == 'true'"
        self.assertIn(gate, upload)
        self.assertIn(gate, save)
        self.assertIn("if: always()", upload)
        self.assertIn("if: always()", save)

    def test_cross_token_wallet_history_is_restored_checkpointed_and_committed(self):
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("cross_token_early_buyers.jsonl", workflow)
        restore = workflow.split("- name: Restore latest recommendation state checkpoint", 1)[1]
        restore = restore.split("- name: Live smoke-test Genius.fun", 1)[0]
        self.assertIn("cross_token_early_buyers.jsonl", restore)
        upload = workflow.split("- name: Upload durable recommendation state checkpoint", 1)[1].split("      - name:", 1)[0]
        self.assertIn("data/cross_token_early_buyers.jsonl", upload)
        save = workflow.split("- name: Save long-term history", 1)[1].split("\n      - name:", 1)[0]
        self.assertIn("git add data/cross_token_early_buyers.jsonl", save)

    def test_artifact_upload_and_state_commit_require_successful_restore(self):
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertGreaterEqual(
            workflow.count("steps.restore_recommendation_state.outputs.checkpoint_ready == 'true'"),
            2,
        )


if __name__ == "__main__":
    unittest.main()
