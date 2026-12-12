import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {
    ".github/workflows/fourmeme-launch-stream.yml": "data/fourmeme_launch_events.json",
    ".github/workflows/genius-launch-stream.yml": "data/genius_launch_events.json",
    ".github/workflows/solana-launch-stream.yml": "data/solana_launch_events.json",
    ".github/workflows/zora-launch-stream.yml": "data/zora_launch_events.json",
}


class LaunchStreamWorkflowQueueTests(unittest.TestCase):
    def test_launch_ledgers_have_independent_bounded_queues(self):
        groups = []
        for workflow in WORKFLOWS:
            with self.subTest(workflow=workflow):
                content = (ROOT / workflow).read_text(encoding="utf-8")
                match = re.search(r"(?m)^  group: (.+)$", content)
                self.assertIsNotNone(match)
                groups.append(match.group(1).strip())
                self.assertIn("  cancel-in-progress: false", content)
                self.assertIn("  queue: max", content)
        self.assertEqual(len(groups), len(set(group.lower() for group in groups)))

    def test_all_launch_ledgers_persist_state_even_after_scan_failure(self):
        for workflow, state_file in WORKFLOWS.items():
            with self.subTest(workflow=workflow):
                content = (ROOT / workflow).read_text(encoding="utf-8")
                self.assertRegex(content, r"(?m)^      - name: Persist .+\n        if: always\(\)")
                self.assertIn(".github/scripts/persist-launchpad-state.sh", content)
                self.assertIn(state_file, content)

    def test_shared_persistence_script_retries_safely_and_rejects_stale_writes(self):
        script = (ROOT / ".github/scripts/persist-launchpad-state.sh").read_text(encoding="utf-8")
        self.assertIn("for attempt in 1 2 3; do", script)
        self.assertIn("git fetch origin", script)
        self.assertIn("git merge-base --is-ancestor", script)
        self.assertIn("git rebase", script)
        self.assertIn("--force-with-lease=", script)
        self.assertIn("Target branch does not exist", script)
        self.assertIn("refusing stale state write", script)

    def test_solana_listener_self_continues_only_after_durable_persist(self):
        workflow = (ROOT / ".github/workflows/solana-launch-stream.yml").read_text(encoding="utf-8")
        script = (ROOT / ".github/scripts/persist-launchpad-state.sh").read_text(encoding="utf-8")
        self.assertIn("repository_dispatch:", workflow)
        self.assertIn("types: [solana_launch_continue]", workflow)
        self.assertIn("event_type=solana_launch_continue", script)
        self.assertIn('[[ "$target_branch" == "main" && "$state_file" == "data/solana_launch_events.json"', script)
        push_index = script.index('if git push "--force-with-lease=')
        self.assertLess(push_index, script.index("dispatch_solana_continuation", push_index))
        self.assertIn('SOLANA_LAUNCH_STREAM_SECONDS: "270"', workflow)
        self.assertIn('cron: "17 * * * *"', workflow)

    def test_main_push_bootstraps_the_solana_listener_independently_of_research(self):
        workflow = (ROOT / ".github/workflows/solana-listener-bootstrap.yml").read_text(encoding="utf-8")
        self.assertIn("branches: [\"main\"]", workflow)
        self.assertIn("paths-ignore:", workflow)
        self.assertIn("data/**", workflow)
        self.assertIn("reports/**", workflow)
        self.assertIn("event_type=solana_launch_continue", workflow)
        self.assertIn("main_branch_bootstrap", workflow)
        ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertNotIn("Bootstrap Solana listener after main code push", ci)

    def test_event_dispatch_waits_until_launch_ledger_is_persisted(self):
        script = (ROOT / ".github/scripts/persist-launchpad-state.sh").read_text(encoding="utf-8")
        self.assertIn('if [[ "$target_branch" == "main"', script)
        push_index = script.index('if git push "--force-with-lease=')
        dispatch_index = script.index("dispatch_solana_continuation", script.index("Workflow state persisted"))
        self.assertGreater(dispatch_index, push_index)
        for module in (
            "flap_stream.py", "solana_launch_stream.py", "fourmeme_launch_stream.py",
            "genius_launch_stream.py", "zora_launch_stream.py",
        ):
            source = (ROOT / "src/meme_researcher" / module).read_text(encoding="utf-8")
            self.assertNotIn("dispatch_research_signal", source)


if __name__ == "__main__":
    unittest.main()
