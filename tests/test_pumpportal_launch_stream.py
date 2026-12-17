import tempfile
import unittest
from pathlib import Path

from meme_researcher.pumpportal_launch_stream import normalize_event, record_events, summarize_events, _load, _save


class PumpPortalLaunchStreamTests(unittest.TestCase):
    def test_normalizes_free_new_token_event_without_promoting_it(self):
        row = normalize_event({
            "mint": "MintABC", "signature": "SigABC", "name": "Example",
            "symbol": "EX", "traderPublicKey": "Creator", "timestamp": 1790000000,
        }, now=1790000010)
        self.assertEqual(row["chain"], "solana")
        self.assertEqual(row["token_address"], "MintABC")
        self.assertEqual(row["launchpad"], "Pump.fun (PumpPortal free launch feed)")
        self.assertEqual(row["timestamp"], 1790000000)
        self.assertEqual(row["verification_status"], "awaiting_market_and_security_checks")
        self.assertIsNone(row.get("buy_signal"))

    def test_normalizes_migration_without_guessing_creator(self):
        row = normalize_event({
            "mint": "MintABC", "signature": "MigrationSig", "pool": "PoolABC",
            "timestamp": 1790000000,
        }, now=1790000010)
        self.assertEqual(row["launchpad"], "Pump.fun migration")
        self.assertIsNone(row["creator_address"])

    def test_rejects_unidentified_or_unrecognized_messages(self):
        self.assertIsNone(normalize_event({"mint": "MintOnly", "signature": "Sig"}))
        self.assertIsNone(normalize_event({"name": "NoMint", "signature": "Sig"}))
        self.assertIsNone(normalize_event("not-json-object"))

    def test_rejects_future_and_millisecond_timestamps_without_inventing_time(self):
        future = normalize_event({
            "mint": "Mint", "signature": "Sig", "name": "N", "timestamp": 1999999999,
        }, now=1790000000)
        millis = normalize_event({
            "mint": "Mint", "signature": "Sig", "name": "N", "timestamp": 1790000000000,
        }, now=1790000000)
        self.assertIsNone(future["timestamp"])
        self.assertIsNone(millis["timestamp"])

    def test_summarizes_new_token_and_migration_feed_coverage(self):
        events = [
            normalize_event({
                "mint": "MintA", "signature": "SigA", "name": "New",
                "symbol": "NEW", "traderPublicKey": "Creator",
                "timestamp": 1790000000,
            }, now=1790000010),
            normalize_event({
                "mint": "MintB", "signature": "SigB", "pool": "PoolB",
            }, now=1790000010),
        ]
        self.assertEqual(summarize_events(events), {
            "new_token_events": 1,
            "migration_events": 1,
            "events_with_provider_timestamp": 1,
            "events_without_creator": 1,
        })

    def test_event_ledger_deduplicates_and_round_trips(self):
        event = normalize_event({
            "mint": "MintABC", "signature": "SigABC", "name": "Example",
            "symbol": "EX", "traderPublicKey": "Creator",
        }, now=1790000000)
        state = {}
        self.assertEqual(record_events(state, [event, event]), 1)
        self.assertEqual(record_events(state, [event]), 0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pumpportal.json"
            _save(path, state)
            loaded = _load(path)
        self.assertEqual(len(loaded["events"]), 1)
        self.assertEqual(next(iter(loaded["events"].values()))["token_address"], "MintABC")


if __name__ == "__main__":
    unittest.main()
