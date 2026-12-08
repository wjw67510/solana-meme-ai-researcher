from pathlib import Path
import os
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/ci.yml"


class ResearchStatePersistenceWorkflowTests(unittest.TestCase):
    def _run_actual_save_step(self, status):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        lines = workflow.splitlines()
        start = next(i for i, line in enumerate(lines) if line.strip() == "- name: Save long-term history")
        run_line = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
        block = []
        for line in lines[run_line + 1:]:
            if line.startswith("      - name:"):
                break
            if line.startswith("          "):
                block.append(line[10:])
            elif line.strip():
                self.fail(f"Unexpected indentation in workflow save block: {line!r}")
        script = "\n".join(block).replace("${{ job.status }}", status)
        self.assertIn('git add data/no_recommendation_digest_state.json', script)
        self.assertIn('git restore --source=HEAD --staged --worktree -- data/recommendation_tracker.json', script)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            remote = root / "origin.git"
            work = root / "work"
            work.mkdir()
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
            subprocess.run(["git", "init", "-b", "main", "-q"], cwd=work, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=work, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=work, check=True)
            (work / "data").mkdir()
            (work / "data/recommendation_tracker.json").write_text('{"baseline":"old"}', encoding="utf-8")
            (work / "data/snapshots.jsonl").write_text("old snapshot\n", encoding="utf-8")
            (work / "data/no_recommendation_digest_state.json").write_text('{"last_sent_at":"old"}', encoding="utf-8")
            subprocess.run(["git", "add", "data"], cwd=work, check=True)
            subprocess.run(["git", "commit", "-qm", "baseline"], cwd=work, check=True)
            subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=work, check=True)
            subprocess.run(["git", "push", "-qu", "origin", "main"], cwd=work, check=True)

            (work / "data/recommendation_tracker.json").write_text('{"baseline":"new-unconfirmed"}', encoding="utf-8")
            (work / "data/snapshots.jsonl").write_text("new snapshot\n", encoding="utf-8")
            (work / "data/no_recommendation_digest_state.json").write_text('{"last_sent_at":"new"}', encoding="utf-8")
            env = os.environ.copy()
            env["GITHUB_REF"] = "refs/heads/main"
            result = subprocess.run(["bash", "-e", "-c", script], cwd=work, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

            def remote_file(path):
                return subprocess.run(
                    ["git", "--git-dir", str(remote), "show", f"refs/heads/main:{path}"],
                    check=True, capture_output=True, text=True,
                ).stdout

            expected_tracker = '{"baseline":"new-unconfirmed"}' if status == "success" else '{"baseline":"old"}'
            self.assertEqual(remote_file("data/recommendation_tracker.json"), expected_tracker)
            self.assertEqual(remote_file("data/snapshots.jsonl"), "new snapshot\n")
            self.assertEqual(remote_file("data/no_recommendation_digest_state.json"), '{"last_sent_at":"new"}')

    def test_failed_scan_persists_cooldown_and_snapshot_but_not_tracker(self):
        self._run_actual_save_step("failure")

    def test_successful_scan_persists_new_tracker_and_cooldown(self):
        self._run_actual_save_step("success")


if __name__ == "__main__":
    unittest.main()
