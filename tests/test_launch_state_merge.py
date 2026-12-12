from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "merge-json-state.py"
SPEC = importlib.util.spec_from_file_location("merge_json_state", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class LaunchStateMergeTests(unittest.TestCase):
    def test_merges_concurrent_events_and_signature_queues(self):
        base = {
            "program_cursors": {"pump": "base-cursor"},
            "events": {"old": {"token_address": "old"}},
            "gap_backfill": {"pump": {"before_signature": "base-before", "signatures": [{"signature": "base"}]}},
        }
        remote = {
            "program_cursors": {"pump": "remote-cursor"},
            "events": {"old": {"token_address": "old"}, "remote": {"token_address": "remote"}},
            "gap_backfill": {"pump": {"before_signature": "remote-before", "signatures": [{"signature": "remote"}]}},
        }
        local = {
            "program_cursors": {"pump": "local-cursor"},
            "events": {"old": {"token_address": "old"}, "local": {"token_address": "local"}},
            "gap_backfill": {"pump": {"before_signature": "local-before", "signatures": [{"signature": "local"}]}},
        }
        merged = MODULE.merge_state(base, remote, local)
        self.assertEqual(merged["program_cursors"]["pump"], "base-cursor")
        self.assertEqual(merged["gap_backfill"]["pump"]["before_signature"], "base-before")
        self.assertEqual(
            {row["signature"] for row in merged["gap_backfill"]["pump"]["signatures"]},
            {"base", "remote", "local"},
        )
        self.assertEqual(set(merged["events"]), {"old", "remote", "local"})

    def test_keeps_one_sided_cursor_advance(self):
        base = {"program_cursors": {"pump": "base"}}
        remote = base
        local = {"program_cursors": {"pump": "new"}}
        self.assertEqual(MODULE.merge_state(base, remote, local), local)

    def test_deduplicates_repeated_rows(self):
        base = {"pending_launch_signatures": {"pump": ["a"]}}
        remote = {"pending_launch_signatures": {"pump": ["a", "b"]}}
        local = {"pending_launch_signatures": {"pump": ["a", "c"]}}
        merged = MODULE.merge_state(base, remote, local)
        self.assertEqual(merged["pending_launch_signatures"]["pump"], ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
