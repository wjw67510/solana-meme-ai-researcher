import unittest
from unittest.mock import patch

from meme_researcher.decision import _short_window_signal
from meme_researcher.gecko import discover_gecko_new_pools, fetch_gecko_pool_trades


class GeckoNewPoolTests(unittest.TestCase):
    def test_maps_new_pool_to_chain_isolated_candidate_with_short_windows(self):
        payload = {
            "data": [{
                "type": "pool",
                "attributes": {
                    "address": "pool123",
                    "base_token_price_usd": "0.002",
                    "reserve_in_usd": "12000",
                    "volume_usd": {"m5": "600", "m15": "1000", "h24": "9000"},
                    "transactions": {
                        "m5": {"buys": 8, "sells": 2, "buyers": 7, "sellers": 2},
                        "m15": {"buys": 20, "sells": 5, "buyers": 17, "sellers": 4},
                        "h1": {"buys": 55, "sells": 20},
                        "h24": {"buys": 150, "sells": 80, "buyers": 120, "sellers": 60}
                    },
                    "price_change_percentage": {"m5": "18", "m15": "25", "m30": "30", "h1": "40", "h6": "60", "h24": "90"},
                    "fdv_usd": "50000",
                    "market_cap_usd": "40000",
                    "pool_created_at": "2026-12-06T09:00:00Z"
                },
                "relationships": {"base_token": {"data": {"id": "solana_TOKEN123"}}}
            }],
            "included": [{"type": "token", "id": "solana_TOKEN123", "attributes": {"address": "TOKEN123", "name": "Test Token", "symbol": "TEST"}}]
        }
        seen = []
        def fake_get(url):
            seen.append(url)
            return payload
        rows = discover_gecko_new_pools(fake_get, "solana")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["token_address"], "TOKEN123")
        self.assertEqual(row["chain"], "solana")
        self.assertEqual(row["buyers_5m"], 7)
        self.assertEqual(row["price_change_5m_pct"], 18.0)
        self.assertEqual(row["volume_24h_usd"], 9000.0)
        self.assertEqual(row["volume_5m_usd"], 600.0)
        self.assertEqual(row["volume_15m_usd"], 1000.0)
        self.assertTrue(row["gecko_new_pool"])
        self.assertIsNotNone(row["pool_created_at_unix"])
        self.assertIn("/networks/solana/new_pools", seen[0])

    def test_same_token_multiple_new_pools_are_kept_independently(self):
        payload = {
            "data": [
                {"type": "pool", "attributes": {
                    "address": "PoolAlpha", "reserve_in_usd": "12000",
                    "pool_created_at": "2026-12-10T06:00:00Z",
                }, "relationships": {"base_token": {"data": {"id": "solana_SHARED"}}}},
                {"type": "pool", "attributes": {
                    "address": "PoolBeta", "reserve_in_usd": "8000",
                    "pool_created_at": "2026-12-10T06:01:00Z",
                }, "relationships": {"base_token": {"data": {"id": "solana_SHARED"}}}},
            ],
            "included": [{"type": "token", "id": "solana_SHARED",
                          "attributes": {"address": "SharedMint", "name": "Shared", "symbol": "SHR"}}],
        }
        rows = discover_gecko_new_pools(lambda _: payload, "solana")
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["token_address"] for row in rows}, {"SharedMint"})
        self.assertEqual({row["pair_address"] for row in rows}, {"PoolAlpha", "PoolBeta"})

    def test_missing_gecko_metrics_remain_unknown_not_zero(self):
        payload = {
            "data": [{
                "type": "pool",
                "attributes": {
                    "address": "pool-missing",
                    "transactions": {"m5": {"buys": 3}},
                },
                "relationships": {"base_token": {"data": {"id": "solana_MINT"}}},
            }],
            "included": [{
                "type": "token", "id": "solana_MINT",
                "attributes": {"address": "MintMissing"},
            }],
        }
        row = discover_gecko_new_pools(lambda _: payload, "solana")[0]
        self.assertEqual(row["buys_5m"], 3)
        self.assertIsNone(row["sells_5m"])
        self.assertIsNone(row["buyers_5m"])
        self.assertIsNone(row["liquidity_usd"])
        self.assertIsNone(row["volume_5m_usd"])
        self.assertIsNone(row["price_change_5m_pct"])
        self.assertFalse(_short_window_signal(row)["available"])

    def test_recent_trade_feed_extracts_explicit_buys_and_sells(self):
        payload = {
            "data": [
                {"id": "tx1", "attributes": {
                    "kind": "buy", "tx_from_address": "BuyerA",
                    "block_timestamp": "2026-12-06T10:00:01Z",
                    "block_number": 100, "to_token_amount": "125.5",
                    "from_token_amount": "0.4", "volume_in_usd": "42.1", "tx_hash": "tx1"
                }},
                {"id": "tx2", "attributes": {
                    "kind": "sell", "tx_from_address": "SellerB",
                    "block_timestamp": "2026-12-06T10:00:02Z",
                    "block_number": 101, "to_token_amount": "0.1",
                    "from_token_amount": "99", "volume_in_usd": "30"
                }},
                {"id": "tx3", "attributes": {
                    "kind": "transfer", "tx_from_address": "WalletC",
                    "block_timestamp": "2026-12-06T10:00:03Z",
                    "block_number": 102, "to_token_amount": "10"
                }},
                {"id": "tx4", "attributes": {
                    "kind": "buy", "tx_from_address": "",
                    "block_timestamp": "2026-12-06T10:00:04Z",
                    "block_number": 103, "to_token_amount": "10"
                }}
            ]
        }
        seen = []
        rows = fetch_gecko_pool_trades(lambda url: (seen.append(url) or payload), "solana", "PoolA")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[2], {"_invalid_trade_rows": 1, "source": "GeckoTerminal"})
        self.assertEqual(rows[0]["buyer_wallet"], "BuyerA")
        self.assertEqual(rows[0]["side"], "buy")
        self.assertEqual(rows[0]["token_delta"], 125.5)
        self.assertEqual(rows[0]["slot"], 100)
        self.assertEqual(rows[1]["seller_wallet"], "SellerB")
        self.assertEqual(rows[1]["side"], "sell")
        self.assertEqual(rows[1]["token_delta"], 99.0)
        self.assertIn("/networks/solana/pools/PoolA/trades", seen[0])

    def test_unsupported_chain_is_empty_without_request(self):
        called = []
        rows = discover_gecko_new_pools(lambda url: called.append(url), "unknown")
        self.assertEqual(rows, [])
        self.assertEqual(called, [])

    def test_empty_or_malformed_payload_is_safe(self):
        self.assertEqual(discover_gecko_new_pools(lambda url: [], "bsc"), [])


    def test_solana_base58_case_variants_are_not_deduplicated(self):
        payload = {
            "data": [
                {"type": "pool", "attributes": {"address": "pool-upper", "reserve_in_usd": "1000"},
                 "relationships": {"base_token": {"data": {"id": "solana_UPPER"}}}},
                {"type": "pool", "attributes": {"address": "pool-lower", "reserve_in_usd": "2000"},
                 "relationships": {"base_token": {"data": {"id": "solana_LOWER"}}}},
            ],
            "included": [
                {"type": "token", "id": "solana_UPPER", "attributes": {"address": "A" * 32, "name": "Upper", "symbol": "UP"}},
                {"type": "token", "id": "solana_LOWER", "attributes": {"address": "a" * 32, "name": "Lower", "symbol": "LO"}},
            ],
        }
        rows = discover_gecko_new_pools(lambda _: payload, "solana")
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["token_address"] for row in rows}, {"A" * 32, "a" * 32})



    @patch("meme_researcher.solana_swap_events.attach_raydium_clmm_event_ids")
    def test_solana_trade_fetch_attaches_bounded_rpc_verified_event_ids(self, attach):
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        payload = {"data": [{
            "id": "sig-rpc-verified",
            "attributes": {
                "kind": "buy",
                "tx_from_address": "BuyerWallet",
                "block_timestamp": now,
                "to_token_amount": "12.5",
                "tx_hash": "sig-rpc-verified",
            },
        }]}
        attach.side_effect = lambda rows, *_args, **_kwargs: [
            {**rows[0], "signature": "sig-rpc-verified",
             "event_id": "sig-rpc-verified:raydium-clmm:0", "event_index": 0}
        ]
        post_json = lambda *_args, **_kwargs: {}
        budget = {"remaining": 8, "used": 0, "signatures_attempted": 0}
        rows = fetch_gecko_pool_trades(
            lambda _url: payload,
            "solana",
            "PoolA",
            post_json=post_json,
            rpc_urls=["https://rpc.example"],
            max_rpc_signatures=7,
            rpc_request_budget=budget,
        )
        self.assertEqual(rows[0]["event_id"], "sig-rpc-verified:raydium-clmm:0")
        attach.assert_called_once()
        args, kwargs = attach.call_args
        self.assertEqual(len(args[0]), 1)
        self.assertEqual(args[0][0]["tx_hash"], "sig-rpc-verified")
        self.assertEqual(args[1], "PoolA")
        self.assertIs(args[2], post_json)
        self.assertEqual(kwargs["rpc_urls"], ["https://rpc.example"])
        self.assertEqual(kwargs["max_signatures"], 7)
        self.assertIs(kwargs["request_budget"], budget)

    @patch("meme_researcher.solana_swap_events.attach_raydium_clmm_event_ids")
    def test_non_solana_trade_fetch_does_not_use_solana_rpc_enrichment(self, attach):
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        payload = {"data": [{
            "id": "evm-tx",
            "attributes": {
                "kind": "buy", "tx_from_address": "0xBuyer",
                "block_timestamp": now, "to_token_amount": "2",
            },
        }]}
        rows = fetch_gecko_pool_trades(
            lambda _url: payload, "base", "PoolB",
            post_json=lambda *_args, **_kwargs: {},
        )
        self.assertEqual(len(rows), 1)
        attach.assert_not_called()

if __name__ == "__main__":
    unittest.main()


    def test_future_pool_creation_time_is_not_used_as_zero_age(self):
        from datetime import datetime, timedelta, timezone
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        payload = {
            "data": [{
                "type": "pool",
                "attributes": {"address": "future-pool", "pool_created_at": future},
                "relationships": {"base_token": {"data": {"id": "solana_FUTURE"}}},
            }],
            "included": [{
                "type": "token", "id": "solana_FUTURE",
                "attributes": {"address": "FutureMint"},
            }],
        }
        row = discover_gecko_new_pools(lambda _: payload, "solana")[0]
        self.assertIsNone(row["pool_age_hours"])
        self.assertIsNone(row["pool_created_at_unix"])
        self.assertTrue(any("位于未来" in flag for flag in row["risk_flags"]))

    def test_future_pool_trade_is_rejected(self):
        from datetime import datetime, timedelta, timezone
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        payload = {"data": [{
            "id": "future-tx",
            "attributes": {
                "kind": "buy", "tx_from_address": "Buyer",
                "block_timestamp": future, "to_token_amount": "100",
                "volume_in_usd": "50",
            },
        }]}
        self.assertEqual(fetch_gecko_pool_trades(lambda _: payload, "solana", "PoolA"), [
            {"_invalid_trade_rows": 1, "source": "GeckoTerminal"}
        ])

    def test_gecko_new_pool_limit_must_be_bounded_integer(self):
        for limit in (True, 0, -1, 201, 1.5, "10"):
            with self.subTest(limit=limit):
                with self.assertRaises(ValueError):
                    discover_gecko_new_pools(lambda _: {}, "solana", limit=limit)

    def test_trending_pool_feed_uses_public_endpoint_and_marks_trending_not_new(self):
        payload = {
            "data": [{
                "type": "pool",
                "attributes": {
                    "address": "trendpool123",
                    "base_token_price_usd": "0.01",
                    "reserve_in_usd": "25000",
                    "volume_usd": {"m5": "900", "m15": "1800", "h24": "15000"},
                    "transactions": {"m5": {"buys": 12, "sells": 3}, "m15": {}, "h1": {}, "h24": {}},
                    "price_change_percentage": {"m5": "8"},
                    "pool_created_at": "2026-12-10T09:00:00Z"
                },
                "relationships": {"base_token": {"data": {"id": "solana_TREND123"}}}
            }],
            "included": [{"type": "token", "id": "solana_TREND123", "attributes": {"address": "TREND123", "name": "Trending Token", "symbol": "TREND"}}]
        }
        seen = []
        rows = discover_gecko_new_pools(lambda url: (seen.append(url) or payload), "solana", feed="trending_pools")
        self.assertEqual(len(rows), 1)
        self.assertIn("/networks/solana/trending_pools", seen[0])
        self.assertTrue(rows[0]["gecko_trending_pool"])
        self.assertFalse(rows[0]["gecko_new_pool"])
        self.assertEqual(rows[0]["token_address"], "TREND123")

    def test_gecko_trade_feed_ignores_non_object_attributes_and_data(self):
        self.assertEqual(fetch_gecko_pool_trades(lambda _: {"data": [{"attributes": []}, None]}, "solana", "PoolA"), [
            {"_invalid_trade_rows": 2, "source": "GeckoTerminal"}
        ])
        self.assertEqual(fetch_gecko_pool_trades(lambda _: {"data": {}}, "solana", "PoolA"), [
            {"_invalid_trade_rows": 1, "source": "GeckoTerminal"}
        ])


    def test_malformed_sell_row_is_preserved_as_incomplete_evidence(self):
        payload = {"data": [
            {"id": "valid-buy", "attributes": {
                "kind": "buy", "tx_from_address": "BuyerA",
                "block_timestamp": "2026-12-06T10:00:01Z",
                "to_token_amount": "10",
            }},
            {"id": "malformed-sell", "attributes": {
                "kind": "sell", "tx_from_address": "SellerA",
                "block_timestamp": "invalid-time", "from_token_amount": "9",
            }},
        ]}
        rows = fetch_gecko_pool_trades(lambda _: payload, "solana", "PoolA")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["side"], "buy")
        self.assertEqual(rows[1]["_invalid_trade_rows"], 1)

    def test_recent_trade_feed_rejects_non_positive_or_invalid_usd_volume(self):
        payload = {"data": [
            {"id": "zero", "attributes": {"kind": "buy", "tx_from_address": "A",
             "block_timestamp": "2026-12-06T10:00:01Z", "to_token_amount": "10",
             "volume_in_usd": "0"}},
            {"id": "bad", "attributes": {"kind": "sell", "tx_from_address": "B",
             "block_timestamp": "2026-12-06T10:00:02Z", "from_token_amount": "10",
             "volume_in_usd": "not-a-number"}},
            {"id": "good", "attributes": {"kind": "buy", "tx_from_address": "C",
             "block_timestamp": "2026-12-06T10:00:03Z", "to_token_amount": "10",
             "volume_in_usd": "12.5"}},
        ]}
        rows = fetch_gecko_pool_trades(lambda _: payload, "solana", "PoolA")
        self.assertEqual(len(rows), 3)
        self.assertIsNone(rows[0]["volume_usd"])
        self.assertIsNone(rows[1]["volume_usd"])
        self.assertEqual(rows[2]["volume_usd"], 12.5)


    def test_boolean_usd_volume_is_not_treated_as_one_dollar(self):
        payload = {"data": [{"id": "bool", "attributes": {
            "kind": "buy", "tx_from_address": "A",
            "block_timestamp": "2026-12-06T10:00:01Z",
            "to_token_amount": "10", "volume_in_usd": True
        }}]}
        rows = fetch_gecko_pool_trades(lambda _: payload, "solana", "PoolA")
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["volume_usd"])
