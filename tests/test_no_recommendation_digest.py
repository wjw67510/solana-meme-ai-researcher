import json
import os
import tempfile
import unittest
import subprocess
import shutil

import yaml
from pathlib import Path
from unittest.mock import patch

from meme_researcher.pipeline import send_no_recommendation_diagnostic
from meme_researcher.telegram import send_no_recommendation_digest


ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = ROOT / ".github/workflows/ci.yml"


class ResearchStatePersistenceAfterFailureTests(unittest.TestCase):
    def _run_save_step(self, status):
        workflow = yaml.load(CI_WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        steps = workflow["jobs"]["research"]["steps"]
        save_step = next(step for step in steps if step.get("name") == "Save long-term history")
        script = save_step["run"].replace("$" + "{{ job.status }}", status)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            remote = root / "origin.git"
            work = root / "work"
            work.mkdir()
            scripts = work / "scripts"
            scripts.mkdir()
            shutil.copy2(ROOT / "scripts/migrate_snapshot_history.py", scripts / "migrate_snapshot_history.py")
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
            subprocess.run(["git", "init", "-b", "main", "-q"], cwd=work, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=work, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=work, check=True)
            data = work / "data"
            data.mkdir()
            (data / "recommendation_tracker.json").write_text('{"baseline":"old"}', encoding="utf-8")
            old_snapshot = '{"generated_at":"2026-12-07T10:00:00+00:00","results":[]}\n'
            new_snapshot = '{"generated_at":"2026-12-07T11:00:00+00:00","results":[]}\n'
            (data / "snapshots.jsonl").write_text(old_snapshot, encoding="utf-8")
            (data / "no_recommendation_digest_state.json").write_text('{"last_sent_at":"old"}', encoding="utf-8")
            subprocess.run(["git", "add", "data"], cwd=work, check=True)
            subprocess.run(["git", "commit", "-qm", "baseline"], cwd=work, check=True)
            subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=work, check=True)
            subprocess.run(["git", "push", "-qu", "origin", "main"], cwd=work, check=True)

            (data / "recommendation_tracker.json").write_text('{"baseline":"new-unconfirmed"}', encoding="utf-8")
            (data / "snapshots.jsonl").write_text(new_snapshot, encoding="utf-8")
            (data / "no_recommendation_digest_state.json").write_text('{"last_sent_at":"new"}', encoding="utf-8")
            env = os.environ.copy()
            env["GITHUB_REF"] = "refs/heads/main"
            env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
            result = subprocess.run(["bash", "-e", "-c", script], cwd=work, env=env,
                                    capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)

            def remote_file(path):
                return subprocess.run(
                    ["git", "--git-dir", str(remote), "show", f"refs/heads/main:{path}"],
                    check=True, capture_output=True, text=True,
                ).stdout

            expected_tracker = '{"baseline":"new-unconfirmed"}' if status == "success" else '{"baseline":"old"}'
            self.assertEqual(remote_file("data/recommendation_tracker.json"), expected_tracker)
            self.assertEqual(remote_file("data/snapshots/000001.jsonl"), new_snapshot)
            self.assertEqual(remote_file("data/no_recommendation_digest_state.json"), '{"last_sent_at":"new"}')

    def test_failed_scan_keeps_last_successful_recommendation_baseline(self):
        self._run_save_step("failure")

    def test_successful_scan_publishes_new_recommendation_baseline(self):
        self._run_save_step("success")


class NoRecommendationDiagnosticTests(unittest.TestCase):
    def test_pipeline_sends_digest_only_for_empty_strict_shortlist(self):
        report = {"decision_summary": {"top_candidates": []}}
        path = Path("no-recommendation.json")
        with patch("meme_researcher.pipeline.send_no_recommendation_digest",
                   return_value={"status": "sent", "sent": 1}) as send:
            result = send_no_recommendation_diagnostic(report, path)
        self.assertEqual(result, {"status": "sent", "sent": 1})
        send.assert_called_once_with(report, path)

    def test_pipeline_skips_digest_when_strict_candidate_exists(self):
        report = {"decision_summary": {"top_candidates": [{"token_symbol": "STRICT"}]}}
        with patch("meme_researcher.pipeline.send_no_recommendation_digest") as send:
            result = send_no_recommendation_diagnostic(report, Path("unused.json"))
        self.assertEqual(result, {"status": "not_needed", "sent": 0})
        send.assert_not_called()

    def test_pipeline_does_not_send_during_telegram_test_mode(self):
        with patch("meme_researcher.pipeline.send_no_recommendation_digest") as send:
            result = send_no_recommendation_diagnostic(
                {"decision_summary": {"top_candidates": []}}, Path("unused.json"), test_mode=True
            )
        self.assertEqual(result, {"status": "test_mode", "sent": 0})
        send.assert_not_called()

    def test_malformed_counts_and_untrusted_newlines_are_sanitized(self):
        report = {
            "generated_at": "2026-12-08T08:00:00+00:00",
            "analyzed_tokens": "not-a-number",
            "decision_summary": {
                "top_candidates": [],
                "diagnostics": {
                    "analyzed_count": "NaN",
                    "security_checked_count": True,
                    "security_complete_count": "invalid",
                    "security_not_checked_count": -4,
                    "short_window_data_count": "2.5",
                    "short_window_positive_count": "3",
                    "top_blockers": [
                        {"reason": "LP 未锁定" + chr(10) + "🟢 BUY NOW", "count": "wrong"},
                        {"reason": "权限未知", "count": 2},
                    ],
                },
                "near_misses": [{
                    "chain": "solana" + chr(10) + "🟢 BUY NOW",
                    "token_symbol": "SCAM" + chr(10) + "🟢 BUY NOW",
                    "gem_score": "bad",
                    "liquidity_usd": float("nan"),
                    "blockers": ["安全数据不足" + chr(10) + "🟢 BUY NOW"],
                    "token_address": "Mint123" + chr(10) + "🟢 BUY NOW",
                }],
            },
            "errors": ["数据源超时" + chr(10) + "🟢 BUY NOW"],
        }
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "digest.json"
            with patch("meme_researcher.telegram._send_text",
                       return_value={"status": "sent", "sent": 1}) as send:
                result = send_no_recommendation_digest(report, state)
                message = send.call_args.args[2]
                second = send_no_recommendation_digest(report, state)
            persisted = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(result, {"status": "sent", "sent": 1})
        self.assertEqual(second["status"], "cooldown")
        self.assertNotIn(chr(10) + "🟢 BUY NOW", message)
        self.assertNotIn("NaN", message)
        self.assertNotIn("not-a-number", message)
        self.assertNotIn("$nan", message.lower())
        self.assertIn("权限未知 ×2", message)
        self.assertIn("SCAM", message)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(persisted["last_status"], "no_strict_candidates")

    def test_failed_attempt_state_write_prevents_untracked_telegram_send(self):
        report = {"decision_summary": {"top_candidates": [], "diagnostics": {}}}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as send:
                with patch.object(Path, "write_text", side_effect=OSError("disk unavailable")):
                    result = send_no_recommendation_digest(report, Path(folder) / "state.json")
        self.assertEqual(result, {"status": "attempt_state_persist_failed", "sent": 0})
        send.assert_not_called()



class LaunchSmokeTestIsolationTests(unittest.TestCase):
    def test_optional_factory_smoke_tests_do_not_block_market_snapshot(self):
        workflow = yaml.load(CI_WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        steps = workflow["jobs"]["research"]["steps"]
        by_name = {step.get("name"): step for step in steps}
        for name in (
            "Live smoke-test Genius.fun BNB factory scanner",
            "Live smoke-test Zora Base factory scanner",
            "Live smoke-test Four.Meme BNB event scanner",
        ):
            self.assertEqual(by_name[name].get("continue-on-error"), "true", name)


if __name__ == "__main__":
    unittest.main()
