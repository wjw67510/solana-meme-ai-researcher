import json
import unittest

from meme_researcher.state_merge import merge_state_contents


class ResearchStateMergeTests(unittest.TestCase):
    def test_jsonl_snapshots_merge_append_only_history_and_deduplicate_exact_lines(self):
        upstream = (
            '{"generated_at":"2026-12-08T09:00:00Z","run":"upstream"}\n'
            '{"generated_at":"2026-12-08T09:05:00Z","run":"same"}\n'
        ).encode()
        incoming = (
            '{"generated_at":"2026-12-08T09:05:00Z","run":"same"}\n'
            '{"generated_at":"2026-12-08T09:07:00Z","run":"incoming"}\n'
        ).encode()
        merged = merge_state_contents("data/snapshots.jsonl", upstream, incoming).decode()
        rows = [json.loads(line) for line in merged.splitlines()]
        self.assertEqual([row["run"] for row in rows], ["upstream", "same", "incoming"])
        self.assertEqual(len(rows), 3)

    def test_launch_event_ledgers_union_events_keep_verified_launch_time_and_max_cursor(self):
        upstream = {
            "events": {
                "event-1": {"token_address": "0xabc", "launch_time": 0,
                            "block_number": 120, "discovered_at": 1000},
                "event-old": {"token_address": "0xold", "launch_time": 900},
            },
            "next_block": 1000,
            "last_scan_at": 1000,
        }
        incoming = {
            "events": {
                "event-1": {"token_address": "0xabc", "launch_time": 950,
                            "launch_time_source": "bsc_block_timestamp",
                            "block_number": 120, "discovered_at": 1000},
                "event-new": {"token_address": "0xnew", "launch_time": 980},
            },
            "next_block": 1250,
            "last_scan_at": 1200,
        }
        merged = json.loads(merge_state_contents(
            "data/fourmeme_launch_events.json",
            json.dumps(upstream).encode(),
            json.dumps(incoming).encode(),
        ))
        self.assertEqual(set(merged["events"]), {"event-1", "event-old", "event-new"})
        self.assertEqual(merged["events"]["event-1"]["launch_time"], 950)
        self.assertEqual(merged["events"]["event-1"]["launch_time_source"], "bsc_block_timestamp")
        self.assertEqual(merged["next_block"], 1250)
        self.assertEqual(merged["last_scan_at"], 1200)

    def test_solana_launch_ledger_unions_events_and_uses_newer_program_cursors(self):
        upstream = {
            "updated_at": 1000,
            "program_cursors": {"pump": "signature-old", "dbc": "dbc-old"},
            "events": {
                "Pump.fun:old": {"token_address": "MintOld", "discovered_at": 900}
            },
        }
        incoming = {
            "updated_at": 1200,
            "program_cursors": {"pump": "signature-new", "launchlab": "launchlab-new"},
            "events": {
                "Pump.fun:new": {"token_address": "MintNew", "discovered_at": 1100}
            },
        }
        merged = json.loads(merge_state_contents(
            "data/solana_launch_events.json",
            json.dumps(upstream).encode(),
            json.dumps(incoming).encode(),
        ))
        self.assertEqual(
            merged["program_cursors"],
            {
                "pump": "signature-new",
                "dbc": "dbc-old",
                "launchlab": "launchlab-new",
            },
        )
        self.assertEqual(set(merged["events"]), {"Pump.fun:old", "Pump.fun:new"})
        self.assertEqual(merged["updated_at"], 1200)

    def test_older_solana_snapshot_cannot_rewind_program_cursor(self):
        upstream = {
            "updated_at": 1200,
            "program_cursors": {"pump": "signature-new"},
            "events": {"Pump.fun:new": {"token_address": "MintNew", "discovered_at": 1100}},
        }
        incoming = {
            "updated_at": 1000,
            "program_cursors": {"pump": "signature-old", "dbc": "dbc-old"},
            "events": {"Pump.fun:old": {"token_address": "MintOld", "discovered_at": 900}},
        }
        merged = json.loads(merge_state_contents(
            "data/solana_launch_events.json",
            json.dumps(upstream).encode(),
            json.dumps(incoming).encode(),
        ))
        self.assertEqual(merged["program_cursors"]["pump"], "signature-new")
        self.assertEqual(merged["program_cursors"]["dbc"], "dbc-old")
        self.assertEqual(set(merged["events"]), {"Pump.fun:old", "Pump.fun:new"})

    def test_golden_tracker_preserves_earliest_baseline_latest_values_and_peak(self):
        upstream = {
            "updated_at": "2026-12-08T09:00:00+00:00",
            "tokens": {
                "bsc:0xabc": {
                    "chain": "bsc", "address": "0xabc",
                    "first_seen_at": "2026-12-08T08:00:00+00:00",
                    "last_seen_at": "2026-12-08T09:00:00+00:00",
                    "initial_market_cap_usd": 100, "current_market_cap_usd": 200,
                    "peak_market_cap_usd": 500, "observations": 4,
                    "forward_checkpoints": {
                        "1h": {"observed_at": "2026-12-08T09:00:00+00:00", "return_pct": 100}
                    },
                }
            },
        }
        incoming = {
            "updated_at": "2026-12-08T09:05:00+00:00",
            "tokens": {
                "bsc:0xabc": {
                    "chain": "bsc", "address": "0xabc",
                    "first_seen_at": "2026-12-08T08:01:00+00:00",
                    "last_seen_at": "2026-12-08T09:05:00+00:00",
                    "initial_market_cap_usd": 120, "current_market_cap_usd": 250,
                    "peak_market_cap_usd": 450, "observations": 5,
                    "forward_checkpoints": {
                        "6h": {"observed_at": "2026-12-08T09:05:00+00:00", "return_pct": 150}
                    },
                },
                "solana:mint": {"chain": "solana", "address": "Mint"},
            },
        }
        merged = json.loads(merge_state_contents(
            "data/golden_tracker.json",
            json.dumps(upstream).encode(),
            json.dumps(incoming).encode(),
        ))
        token = merged["tokens"]["bsc:0xabc"]
        self.assertEqual(token["first_seen_at"], upstream["tokens"]["bsc:0xabc"]["first_seen_at"])
        self.assertEqual(token["initial_market_cap_usd"], 100)
        self.assertEqual(token["current_market_cap_usd"], 250)
        self.assertEqual(token["peak_market_cap_usd"], 500)
        self.assertEqual(token["observations"], 5)
        self.assertEqual(set(token["forward_checkpoints"]), {"1h", "6h"})
        self.assertIn("solana:mint", merged["tokens"])
        self.assertEqual(merged["updated_at"], incoming["updated_at"])

    def test_recommendation_tracker_merges_by_identity_and_preserves_revocation(self):
        upstream = {
            "updated_at": "2026-12-08T09:00:00+00:00",
            "recommendations": [
                {"chain": "bsc", "token_address": "0xabc",
                 "last_seen_at": "2026-12-08T09:00:00+00:00", "recommendation_revoked": True}
            ],
            "revoked_identities": [{"chain": "solana", "token_address": "MintA"}],
        }
        incoming = {
            "updated_at": "2026-12-08T09:05:00+00:00",
            "recommendations": [
                {"chain": "bsc", "token_address": "0xabc",
                 "last_seen_at": "2026-12-08T09:05:00+00:00", "recommendation_revoked": False},
                {"chain": "base", "token_address": "0xdef"},
            ],
            "revoked_identities": [{"chain": "bsc", "token_address": "0xabc"}],
        }
        merged = json.loads(merge_state_contents(
            "data/recommendation_tracker.json",
            json.dumps(upstream).encode(),
            json.dumps(incoming).encode(),
        ))
        self.assertEqual(len(merged["recommendations"]), 2)
        same = next(x for x in merged["recommendations"] if x["token_address"] == "0xabc")
        self.assertTrue(same["recommendation_revoked"])
        self.assertEqual(len(merged["revoked_identities"]), 2)
        self.assertEqual(merged["updated_at"], incoming["updated_at"])


    def test_social_launch_lead_state_merges_posts_and_keeps_latest_post_time(self):
        upstream = {
            "schema_version": 1,
            "leads": {
                "solana:MintA": {
                    "chain": "solana", "token_address": "MintA",
                    "first_seen_post_at": "2026-12-08T09:00:00+00:00",
                    "last_seen_post_at": "2026-12-08T09:00:00+00:00",
                    "posts": [{"handle": "founder", "post_url": "https://x.com/founder/1",
                               "published_at": "2026-12-08T09:00:00+00:00"}],
                }
            },
        }
        incoming = {
            "schema_version": 1,
            "leads": {
                "solana:MintA": {
                    "chain": "solana", "token_address": "MintA",
                    "first_seen_post_at": "2026-12-08T09:02:00+00:00",
                    "last_seen_post_at": "2026-12-08T09:05:00+00:00",
                    "posts": [{"handle": "observer", "post_url": "https://x.com/observer/2",
                               "published_at": "2026-12-08T09:05:00+00:00"}],
                },
                "base:0xabc": {"chain": "base", "token_address": "0xabc",
                               "last_seen_post_at": "2026-12-08T09:04:00+00:00", "posts": []},
            },
        }
        merged = json.loads(merge_state_contents(
            "data/x_public_launch_leads.json",
            json.dumps(upstream).encode(),
            json.dumps(incoming).encode(),
        ))
        lead = merged["leads"]["solana:MintA"]
        self.assertEqual(lead["last_seen_post_at"], "2026-12-08T09:05:00+00:00")
        self.assertEqual({row["handle"] for row in lead["posts"]}, {"founder", "observer"})
        self.assertEqual(lead["first_seen_post_at"], "2026-12-08T09:00:00+00:00")
        self.assertIn("base:0xabc", merged["leads"])


if __name__ == "__main__":
    unittest.main()
