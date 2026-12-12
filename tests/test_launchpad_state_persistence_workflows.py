import json
import os
from pathlib import Path
import subprocess
import tempfile
import shutil
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / ".github/scripts/persist-launchpad-state.sh"
WORKFLOWS = {
    ".github/workflows/zora-launch-stream.yml": ("data/zora_launch_events.json", "data: persist Zora Base launch events"),
    ".github/workflows/fourmeme-launch-stream.yml": ("data/fourmeme_launch_events.json", "data: persist Four.Meme launch events"),
    ".github/workflows/solana-launch-stream.yml": ("data/solana_launch_events.json", "data: persist Solana launchpad creation events"),
    ".github/workflows/genius-launch-stream.yml": ("data/genius_launch_events.json", "data: persist Genius.fun launch events"),
}

FAKE_GH = r"""#!/usr/bin/env python3
import json
import os
import sys
path = os.environ["FAKE_GIT_STATE"]
with open(path, encoding="utf-8") as stream:
    state = json.load(stream)
state.setdefault("gh_calls", []).append(sys.argv[1:])
with open(path, "w", encoding="utf-8") as stream:
    json.dump(state, stream)
"""

FAKE_GIT = r"""#!/usr/bin/env python3
import json
import os
import sys

path = os.environ["FAKE_GIT_STATE"]
with open(path, encoding="utf-8") as stream:
    state = json.load(stream)
args = sys.argv[1:]
state.setdefault("calls", []).append(args)
command = args[0] if args else ""
code = 0
if command == "ls-remote":
    if state.get("ls_remote_failures", 0) > 0:
        state["ls_remote_failures"] -= 1
        code = 128
    elif state.get("branch_missing"):
        code = 2
elif command == "rev-parse":
    print(state.get("run_base_sha", "base123") if args[-1:] == ["HEAD^"] else state.get("remote_sha", "abc123"))
elif command == "merge-base":
    expected = [
        "merge-base", "--is-ancestor",
        state.get("run_base_sha", "base123"),
        "refs/remotes/origin/feature/dispatch-check",
    ]
    if args != expected:
        code = 64
    elif state.get("remote_not_descendant"):
        code = 1
elif command == "diff":
    code = 0 if state.get("no_changes") else 1
elif command == "show":
    ref = args[1] if len(args) > 1 else ""
    payload = state.get("base_json", {}) if ref.startswith("base123:") else state.get("remote_json", {})
    print(json.dumps(payload))
elif command == "fetch":
    if state.get("fetch_failures", 0) > 0:
        state["fetch_failures"] -= 1
        code = 1
elif command == "show":
    ref = args[1] if len(args) > 1 else ""
    payload = state.get("base_json", {}) if ref.startswith("base123:") else state.get("remote_json", {})
    print(json.dumps(payload))
elif command == "rebase" and len(args) > 1 and args[1].startswith("refs/remotes/origin/"):
    if state.get("rebase_failures", 0) > 0:
        state["rebase_failures"] -= 1
        code = 1
elif command == "push":
    if state.get("push_failures", 0) > 0:
        state["push_failures"] -= 1
        code = 1
with open(path, "w", encoding="utf-8") as stream:
    json.dump(state, stream)
raise SystemExit(code)
"""


class UniqueKeyLoader(yaml.BaseLoader):
    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in mapping:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found duplicate key {key!r}",
                    key_node.start_mark,
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


class LaunchpadStatePersistenceWorkflowTests(unittest.TestCase):
    def _run_helper(self, config, target_branch="feature/dispatch-check", state_path="data/events.json"):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            (root / ".github" / "scripts").mkdir(parents=True)
            shutil.copy2(HELPER, root / ".github/scripts/persist-launchpad-state.sh")
            shutil.copy2(ROOT / ".github/scripts/merge-json-state.py", root / ".github/scripts/merge-json-state.py")
            fake_git = fake_bin / "git"
            fake_git.write_text(FAKE_GIT, encoding="utf-8")
            fake_git.chmod(0o755)
            fake_gh = fake_bin / "gh"
            fake_gh.write_text(FAKE_GH, encoding="utf-8")
            fake_gh.chmod(0o755)
            state_file = root / "fake-git-state.json"
            state_file.write_text(json.dumps(config), encoding="utf-8")
            data_file = root / state_path
            data_file.parent.mkdir(parents=True, exist_ok=True)
            data_file.write_text("{}", encoding="utf-8")
            env = os.environ.copy()
            env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
            env["FAKE_GIT_STATE"] = str(state_file)
            env["GITHUB_TOKEN"] = "test-token"
            env["GITHUB_REPOSITORY"] = "owner/repo"
            result = subprocess.run(
                ["bash", str(HELPER), state_path, "test persist", target_branch],
                cwd=root, env=env, capture_output=True, text=True, check=False,
            )
            final_state = json.loads(state_file.read_text(encoding="utf-8"))
            return result, final_state["calls"], final_state.get("gh_calls", [])

    def test_all_four_scheduled_workflows_use_shared_helper(self):
        for relative_path, (state_file, message) in WORKFLOWS.items():
            with self.subTest(workflow=relative_path):
                content = (ROOT / relative_path).read_text(encoding="utf-8")
                workflow = yaml.load(content, Loader=UniqueKeyLoader)
                job_name = "listen" if relative_path.endswith("solana-launch-stream.yml") else "scan"
                job = workflow["jobs"][job_name]
                self.assertEqual(job["if"], "github.ref_type == 'branch'")
                persistence_steps = [step for step in job["steps"] if "Persist" in step.get("name", "")]
                self.assertEqual(len(persistence_steps), 1)
                self.assertIn(".github/scripts/persist-launchpad-state.sh", persistence_steps[0]["run"])
                self.assertIn("if: github.ref_type == 'branch'", content)
                self.assertIn("if: always()", content)
                self.assertIn('"${GITHUB_REF_NAME}"', content)
                self.assertIn(
                    f'bash .github/scripts/persist-launchpad-state.sh "{state_file}" "{message}"',
                    content,
                )

    def test_main_research_cycle_refreshes_bnb_launch_ledgers_before_token_analysis(self):
        path = ROOT / ".github/workflows/ci.yml"
        workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
        steps = workflow["jobs"]["research"]["steps"]
        names = [step.get("name", "") for step in steps]
        four_index = names.index("Refresh Four.Meme BNB launch events before market analysis")
        genius_index = names.index("Refresh Genius.fun BNB factory events before market analysis")
        self.assertNotIn("Live smoke-test Solana launchpad stream", names)
        market_index = names.index("Collect public multi-chain market snapshot")
        self.assertLess(four_index, market_index)
        self.assertLess(genius_index, market_index)
        for index, module, state_path in (
            (four_index, "meme_researcher.fourmeme_launch_stream", "data/fourmeme_launch_events.json"),
            (genius_index, "meme_researcher.genius_launch_stream", "data/genius_launch_events.json"),
        ):
            step = steps[index]
            self.assertTrue(step.get("continue-on-error"))
            self.assertEqual(step["timeout-minutes"], "2")
            self.assertEqual(step["env"]["BSC_RPC_HTTP"], "https://bsc-rpc.publicnode.com")
            self.assertEqual(step["env"]["FOUR_MEME_STATE_PATH"] if index == four_index else step["env"]["GENIUS_STATE_PATH"], state_path)
            self.assertEqual(step["run"], f"python -m {module}")
        save_step = next(step for step in steps if step.get("name") == "Save long-term history")
        self.assertIn("git add data/fourmeme_launch_events.json", save_step["run"])
        self.assertIn("git add data/genius_launch_events.json", save_step["run"])

    def test_bnb_launch_scanners_have_offset_five_minute_schedules(self):
        expected_crons = {
            ".github/workflows/fourmeme-launch-stream.yml": "1-59/5 * * * *",
            ".github/workflows/genius-launch-stream.yml": "3-58/5 * * * *",
        }
        for relative_path, expected_cron in expected_crons.items():
            workflow = yaml.load((ROOT / relative_path).read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
            self.assertEqual(
                [item["cron"] for item in workflow.get("on", {}).get("schedule", [])],
                [expected_cron],
            )
            self.assertIn("workflow_dispatch", workflow.get("on", {}))

    def test_main_state_save_merges_known_concurrent_data_conflicts(self):
        workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
        steps = workflow["jobs"]["research"]["steps"]
        save_step = next(step for step in steps if step.get("name") == "Save long-term history")
        script = save_step["run"]
        self.assertIn("if ! git rebase origin/main; then", script)
        self.assertIn("python .github/scripts/merge_research_state_conflicts.py", script)
        self.assertIn("GIT_EDITOR=true git rebase --continue", script)
        self.assertIn("git rebase --abort", script)

    def test_yaml_parser_rejects_duplicate_run_and_with_keys(self):
        duplicate_run = "jobs:\n  scan:\n    steps:\n      - run: first\n        run: second\n"
        duplicate_with = "jobs:\n  scan:\n    steps:\n      - uses: actions/example@v1\n        with:\n          token: first\n          token: second\n"
        for invalid in (duplicate_run, duplicate_with):
            with self.subTest(invalid=invalid):
                with self.assertRaises(yaml.constructor.ConstructorError):
                    yaml.load(invalid, Loader=UniqueKeyLoader)

    def test_yaml_parser_accepts_literal_run_block(self):
        valid = "jobs:\n  scan:\n    steps:\n      - run: |\n          echo first\n          echo second\n"
        parsed = yaml.load(valid, Loader=UniqueKeyLoader)
        self.assertIn("echo first", parsed["jobs"]["scan"]["steps"][0]["run"])

    def test_merge_base_checks_workflow_base_as_ancestor_of_remote_branch(self):
        result, calls, _ = self._run_helper({"run_base_sha": "base123", "remote_sha": "advanced456"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            ["merge-base", "--is-ancestor", "base123", "refs/remotes/origin/feature/dispatch-check"],
            calls,
        )

    def test_no_changes_exits_success_without_fetch_or_push(self):
        result, calls, gh_calls = self._run_helper({"no_changes": True})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["diff", "--cached", "--quiet"], calls)
        self.assertFalse(any(call[0] in {"fetch", "rebase", "push"} for call in calls))
        self.assertEqual(gh_calls, [])

    def test_idle_solana_listener_dispatches_next_run_without_state_changes(self):
        result, calls, gh_calls = self._run_helper(
            {"no_changes": True},
            target_branch="main",
            state_path="data/solana_launch_events.json",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(call[0] in {"fetch", "rebase", "push"} for call in calls))
        self.assertEqual(len(gh_calls), 1)
        self.assertIn("event_type=solana_launch_continue", gh_calls[0])

    def test_transient_push_failure_retries_and_then_succeeds(self):
        result, calls, _ = self._run_helper({"push_failures": 1})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sum(call[0] == "push" for call in calls), 2)
        self.assertEqual([call[0] for call in calls if call[0] in {"add", "diff", "commit", "ls-remote", "fetch", "rev-parse", "rebase", "push"}], ["add", "diff", "commit", "rev-parse", "ls-remote", "fetch", "rev-parse", "rebase", "push", "ls-remote", "fetch", "rev-parse", "rebase", "push"])
        self.assertIn(["push", "--force-with-lease=refs/heads/feature/dispatch-check:abc123", "origin", "HEAD:refs/heads/feature/dispatch-check"], calls)
        self.assertEqual(sum(call[:3] == ["fetch", "origin", "refs/heads/feature/dispatch-check:refs/remotes/origin/feature/dispatch-check"] for call in calls), 2)
        self.assertEqual(sum(call[:2] == ["rebase", "refs/remotes/origin/feature/dispatch-check"] for call in calls), 2)

    def test_rebase_failure_is_aborted_before_next_attempt(self):
        result, calls, _ = self._run_helper({"rebase_failures": 1})
        self.assertEqual(result.returncode, 0, result.stderr)
        abort_index = calls.index(["rebase", "--abort"])
        after_abort = [call[0] for call in calls[abort_index + 1:]]
        self.assertIn("show", after_abort)
        self.assertIn("reset", after_abort)
        self.assertIn("push", after_abort)
        self.assertEqual([call[0] for call in calls if call[0] in {"add", "diff", "commit", "ls-remote", "fetch", "rev-parse", "rebase", "push"}], ["add", "diff", "commit", "rev-parse", "ls-remote", "fetch", "rev-parse", "rebase", "rebase", "add", "diff", "commit", "push"])
        self.assertEqual(sum(call[0] == "push" for call in calls), 1)
        self.assertIn(["push", "--force-with-lease=refs/heads/feature/dispatch-check:abc123", "origin", "HEAD:refs/heads/feature/dispatch-check"], calls)

    def test_missing_remote_branch_fails_without_recreating_it(self):
        result, calls, _ = self._run_helper({"branch_missing": True})
        self.assertEqual(result.returncode, 1)
        self.assertFalse(any(call[0] in {"fetch", "push"} for call in calls))

    def test_transient_remote_branch_lookup_failure_retries(self):
        result, calls, _ = self._run_helper({"ls_remote_failures": 1})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sum(call[0] == "ls-remote" for call in calls), 2)
        self.assertEqual(sum(call[0] == "fetch" for call in calls), 1)

    def test_rewound_or_recreated_branch_refuses_stale_state_write(self):
        result, calls, _ = self._run_helper({"remote_not_descendant": True})
        self.assertEqual(result.returncode, 1)
        self.assertIn("no longer descends", result.stderr)
        self.assertTrue(any(call[0] == "merge-base" for call in calls))
        self.assertFalse(any(call[0] in {"rebase", "push"} for call in calls))

    def test_exact_branch_refs_and_lease_are_used(self):
        result, calls, _ = self._run_helper({})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["ls-remote", "--exit-code", "--heads", "origin", "refs/heads/feature/dispatch-check"], calls)
        self.assertIn(["fetch", "origin", "refs/heads/feature/dispatch-check:refs/remotes/origin/feature/dispatch-check"], calls)
        self.assertIn(["push", "--force-with-lease=refs/heads/feature/dispatch-check:abc123", "origin", "HEAD:refs/heads/feature/dispatch-check"], calls)

    def test_three_push_failures_return_nonzero(self):
        result, calls, _ = self._run_helper({"push_failures": 3})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(sum(call[0] == "push" for call in calls), 3)
        self.assertIn(["push", "--force-with-lease=refs/heads/feature/dispatch-check:abc123", "origin", "HEAD:refs/heads/feature/dispatch-check"], calls)
        self.assertIn("Failed to persist workflow state after three attempts", result.stderr)


if __name__ == "__main__":
    unittest.main()
